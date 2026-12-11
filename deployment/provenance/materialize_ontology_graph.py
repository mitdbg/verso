#!/usr/bin/env python3
"""Materialize Verso's data-grounded ontology (Person, Organization, Collection,
SaleEvent, ArchivalUnit, AuthorityEntity, LegalFramework, EventClaim, and typed
relationships) into Akmon's Chronos-versioned PostgreSQL graph.

Every entity and edge is 100% deterministic and source-attributed, strictly
enforcing Verso's Tier-0 epistemic invariants:
- Never auto-merges fuzzy/visual leads into ProvenanceWork.
- Never assigns flat perpetrator/victim accusation labels; roles live on edges.
- Never bridges undocumented 1933-1945 ownership gaps.
- Only attaches LegalFramework citations to actual legal rulings/reports.

Usage (on OpenStack inside /srv/verso/provenance-venv)::

    PYTHONPATH=/srv/verso/akmon/src:/srv/verso/current/deployment/provenance \
      /srv/verso/provenance-venv/bin/python \
      /srv/verso/current/deployment/provenance/materialize_ontology_graph.py \
      --dsn "$VERSO_PG_DSN" --publish
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import re
import sys
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

import psycopg

from okg.substrate.attributes import materialize_effective_attributes_for_generation
from okg.substrate.graph_store import ChronosGraphStore
from okg.substrate.library.sources.base import EdgeFact, NodeFact

DEFAULT_BATCH_SIZE = 25_000

# ---------------------------------------------------------------------------
# Normalization & Hygiene Helpers
# ---------------------------------------------------------------------------

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_PAREN_TAIL_RE = re.compile(r"\s*\([^)]{2,120}\)\s*$")
_YEARS_TAIL_RE = re.compile(r",?\s*(?:ca?\.?\s*)?\d{3,4}\s*[-–]\s*(?:\d{2,4}|present)?\s*$", re.IGNORECASE)
_WS_RE = re.compile(r"\s+")

_QUALIFIER_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("attributed", re.compile(r"^(?:attributed\s+to|attr\.?\s+to|zugeschrieben\s+an|attribu[eé]\s+[àa])\s+", re.I)),
    ("after", re.compile(r"^(?:after|nach|d'apr[èe]s|copy\s+after)\s+", re.I)),
    ("workshop", re.compile(r"^(?:workshop\s+of|studio\s+of|werkstatt\s+(?:des|von)|atelier\s+(?:de|d'))\s+", re.I)),
    ("circle", re.compile(r"^(?:circle\s+of|umkreis\s+(?:des|von)|entourage\s+(?:de|d'))\s+", re.I)),
    ("school", re.compile(r"^(?:school\s+of|schule\s+(?:des|von)|[eé]cole\s+(?:de|d'))\s+", re.I)),
    ("follower", re.compile(r"^(?:follower\s+of|nachfolger\s+(?:des|von)|suiveur\s+(?:de|d'))\s+", re.I)),
    ("manner", re.compile(r"^(?:manner\s+of|style\s+of|art\s+des|dans\s+le\s+go[uû]t\s+(?:de|d'))\s+", re.I)),
]

_PLACEHOLDER_ARTISTS = frozenset({
    "", "unknown", "unknown artist", "unidentified", "unidentified artist",
    "anonymous", "anonymous artist", "unattributed", "artist unknown",
    "unbekannt", "unbekannter künstler", "anonyme", "inconnu", "various",
    "various artists", "none", "n/a", "?", "—", "-", "not recorded",
    "unknown maker", "unidentified maker", "french", "german", "italian",
    "dutch", "flemish", "english", "british", "american", "spanish",
    "japanese", "chinese", "roman", "greek", "egyptian", "ancient roman",
    "ancient greek", "european", "unknown german", "unknown french",
    "unknown italian", "unknown dutch",
})

_STREET_OR_PLACE_RE = re.compile(
    r"^(?:rue|avenue|av\.|boulevard|bd\.|place|quai|square|impasse|villa|château|chateau|"
    r"abbaye|bastide|hotel|hôtel|schloss|strasse|straße)\b"
    r"|,\s*(?:paris|france|netherlands|germany|austria|belgium|switzerland|italy|london|new york|berlin|munich|vienna|amsterdam)\s*$",
    re.I,
)

_PERSON_TITLE_RE = re.compile(
    r"^(?:baron(?:in|ne|ess)?|graf|gr[äa]fin|comte|comtesse|duc|duchesse|marquis|prinz|prince|princesse|"
    r"admiral|general|oberst|major|hauptmann|dr\.?|prof\.?|mme\.?|monsieur|madame|m\.|mr\.|mrs\.|ms\.|"
    r"herr|frau|fräulein|sir|lady|lord)\s+",
    re.I,
)

_ORG_KEYWORDS_RE = re.compile(
    r"\b(?:museum|mus[eé]e|galerie|gallery|galleries|kunsthalle|kunsthaus|pinakothek|staatsgem[äa]lde|"
    r"stiftung|foundation|institute|institut|institution|academy|acad[eé]mie|university|universit[äa]t|"
    r"library|biblioth[eè]que|archive|archives|archiv|collection|sammlung|bank|banque|bnci|"
    r"company|co\.|cie\.?|inc\.|ltd\.?|gmbh|ag\b|kg\b|s\.a\.|auction|auktion|auktionshaus|dorotheum|"
    r"sotheby|christie|drouot|lempertz|graupe|knoedler|goupil|wildenstein|bernheim|durand-ruel|"
    r"commission|kommission|committee|board|tribunal|ministry|minist[eè]re|administration|office|"
    r"agency|dienststelle|einsatzstab|sonderauftrag|central collecting point|mccp|err\b|nara\b|"
    r"smithsonian|tate\b|louvre|rijksmuseum|metropolitan|cleveland|walters|belvedere|albertina|"
    r"bedel|pottier|chenue|bayerische|staatliche|national gallery|art institute)\b",
    re.I,
)

_BANK_CANONICAL_PATTERNS: list[tuple[re.Pattern[str], str, str, str, str]] = [
    (re.compile(r"\bbanque\s+de\s+france\b", re.I), "banque-de-france", "Banque de France", "bank", "paris"),
    (re.compile(r"\bbedel\b", re.I), "bedel-et-cie", "Bedel et Cie", "shipper", "paris"),
    (re.compile(r"\bbnci\b", re.I), "bnci", "Banque Nationale pour le Commerce et l'Industrie (BNCI)", "bank", "paris"),
    (re.compile(r"\bbanque\s+morgan\b", re.I), "banque-morgan-paris", "Banque Morgan, Paris", "bank", "paris"),
    (re.compile(r"\bbanque\s+louis[- ]dreyfus\b", re.I), "banque-louis-dreyfus", "Banque Louis Dreyfus", "bank", "paris"),
    (re.compile(r"\beinsatzstab\s+reichsleiter\s+rosenberg\b|\berr\b", re.I), "err", "Einsatzstab Reichsleiter Rosenberg (ERR)", "wartime_agency", "paris"),
    (re.compile(r"\bsonderauftrag\s+linz\b", re.I), "sonderauftrag-linz", "Sonderauftrag Linz", "wartime_agency", "linz"),
    (re.compile(r"\bm[- ]aktion\b", re.I), "m-aktion", "Möbel-Aktion (M-Aktion)", "wartime_agency", "paris"),
    (re.compile(r"\bdienststelle\s+m[üu]hlmann\b", re.I), "dienststelle-muehlmann", "Dienststelle Mühlmann", "wartime_agency", "the-hague"),
    (re.compile(r"\bmunich\s+central\s+collecting\s+point\b|\bmccp\b", re.I), "munich-ccp", "Munich Central Collecting Point", "restitution_body", "munich"),
    (re.compile(r"\bcommission\s+de\s+r[eé]cup[eé]ration\s+artistique\b|\bcra\b", re.I), "cra-france", "Commission de récupération artistique (CRA)", "restitution_body", "paris"),
    (re.compile(r"\baustrian\s+art\s+restitution\s+advisory\s+board\b|kunstr[üu]ckgabebeirat", re.I), "austrian-restitution-board", "Austrian Art Restitution Advisory Board", "restitution_body", "vienna"),
]

# Canonical Getty AAT core object types (~28 concepts)
AAT_CONCEPTS: list[tuple[str, str, tuple[str, ...]]] = [
    ("300033618", "paintings (visual works)", ("painting", "paintings", "peinture", "gemälde", "oil on canvas", "oil on panel", "panel", "canvas", "tableaux", "tableau", "schilderij")),
    ("300033973", "drawings (visual works)", ("drawing", "drawings", "dessin", "zeichnung", "tekening", "sketch", "chalk", "graphite", "pen and ink")),
    ("300041273", "prints (visual works)", ("print", "prints", "engraving", "etching", "lithograph", "woodcut", "estampe", "gravure", "druckgrafik", "prent", "mezzotint", "aquatint", "drypoint")),
    ("300047090", "sculpture (visual works)", ("sculpture", "sculptures", "statue", "bust", "relief", "skulptur", "plastik", "beeldhouwkunst", "figurine", "bronze")),
    ("300046300", "photographs", ("photograph", "photographs", "photography", "photo", "fotografie", "photographie", "daguerreotype", "albumen", "gelatin silver")),
    ("300205002", "tapestries", ("tapestry", "tapestries", "tapisserie", "wandteppich", "wandtapijt")),
    ("300014063", "textiles (visual works)", ("textile", "textiles", "embroidery", "lace", "silk", "velvet", "textilien", "tissu")),
    ("300037680", "furniture", ("furniture", "mobilier", "meuble", "möbel", "meubel", "chair", "table", "cabinet", "chest", "commode", "armchair", "desk")),
    ("300151343", "ceramics (objects)", ("ceramic", "ceramics", "porcelain", "pottery", "earthenware", "stoneware", "faience", "majolica", "céramique", "porcelaine", "porzellan", "keramik", "aardewerk")),
    ("300010797", "glass (material)", ("glass", "glassware", "verre", "glas", "stained glass")),
    ("300015336", "metalwork (visual works)", ("metalwork", "silver", "gold", "pewter", "brass", "copper", "orfèvrerie", "argenterie", "silber", "edelmetall", "metaal")),
    ("300037222", "coins (money)", ("coin", "coins", "medal", "medals", "numismatic", "monnaie", "münze", "munt", "medaille", "denarius")),
    ("300036926", "arms and armor", ("arms and armor", "armor", "armour", "sword", "dagger", "helmet", "firearm", "weapon", "waffen", "armes")),
    ("300028569", "manuscripts (documents)", ("manuscript", "manuscripts", "book", "books", "codex", "folio", "livre", "manuscrit", "handschrift", "buch", "rare book")),
    ("300209286", "jewelry", ("jewelry", "jewellery", "bijou", "schmuck", "sieraad", "ring", "necklace", "brooch", "pendant", "gem")),
    ("300054168", "decorative arts", ("decorative arts", "decorative art", "objet d'art", "objets d'art", "kunstgewerbe", "kunsthandwerk", "applied arts")),
    ("300041575", "clocks", ("clock", "clocks", "watch", "watches", "timepiece", "horloge", "pendule", "uhr")),
    ("300185614", "carpets", ("carpet", "carpets", "rug", "rugs", "tapis", "teppich", "tapijt")),
    ("300033936", "miniatures (paintings)", ("miniature", "miniatures", "miniatur")),
    ("300076922", "pastels (visual works)", ("pastel", "pastels")),
    ("300078925", "watercolors (paintings)", ("watercolor", "watercolors", "watercolour", "aquarelle", "aquarell", "gouache")),
    ("300263552", "architecture (object genre)", ("architecture", "architectural", "building", "architectuur")),
    ("300266810", "costume (mode of fashion)", ("costume", "dress", "garment", "clothing", "fashion", "kleidung", "mode")),
    ("300041620", "musical instruments", ("musical instrument", "musical instruments", "violin", "piano", "instrument de musique", "musikinstrument")),
    ("300253145", "Judaica", ("judaica", "torah", "menorah", "kiddush", "hanukkah", "chanukah", "spice box", "mezuzah")),
    ("300193015", "vessels (containers)", ("vessel", "vessels", "vase", "bowl", "pitcher", "jug", "ewer", "cup", "dish", "plate", "chalice", "urn")),
    ("300163347", "mixed media", ("mixed media", "collage", "assemblage", "installation")),
    ("300026031", "archival materials", ("archival", "papers", "correspondence", "letter", "document", "dossier", "album", "photograph album", "fonds", "records")),
]

# Canonical holding museum / archive organizations (unifies duplicate museum + *_open silos)
CANONICAL_ORGS: dict[str, tuple[str, str, str, str]] = {
    # key -> (org_id, canonical_name, org_kind, place_id)
    "aic": ("org:art-institute-of-chicago", "Art Institute of Chicago", "museum", "chicago"),
    "cleveland": ("org:cleveland-museum-of-art", "Cleveland Museum of Art", "museum", "cleveland"),
    "smk": ("org:smk-copenhagen", "Statens Museum for Kunst, Copenhagen", "museum", "copenhagen"),
    "met": ("org:metropolitan-museum-of-art", "Metropolitan Museum of Art, New York", "museum", "new-york"),
    "rijksmuseum": ("org:rijksmuseum-amsterdam", "Rijksmuseum Amsterdam", "museum", "amsterdam"),
    "nga": ("org:national-gallery-of-art", "National Gallery of Art, Washington", "museum", "washington"),
    "moma": ("org:museum-of-modern-art", "Museum of Modern Art, New York", "museum", "new-york"),
    "mia": ("org:minneapolis-institute-of-art", "Minneapolis Institute of Art", "museum", "minneapolis"),
    "tate": ("org:tate", "Tate", "museum", "london"),
    "walters": ("org:walters-art-museum", "Walters Art Museum", "museum", "baltimore"),
    "saam": ("org:smithsonian-american-art-museum", "Smithsonian American Art Museum", "museum", "washington"),
    "npg": ("org:national-portrait-gallery-smithsonian", "National Portrait Gallery (Smithsonian)", "museum", "washington"),
    "nmaa": ("org:national-museum-of-asian-art", "National Museum of Asian Art (Smithsonian)", "museum", "washington"),
    "aaa": ("org:archives-of-american-art", "Archives of American Art (Smithsonian)", "archive", "washington"),
    "yale": ("org:yale-university-art-gallery", "Yale University (LUX)", "museum", "new-haven"),
    "louvre": ("org:musee-du-louvre", "Musée du Louvre, Paris", "museum", "paris"),
    "orsay": ("org:musee-d-orsay", "Musée d'Orsay, Paris", "museum", "paris"),
    "versailles": ("org:chateau-de-versailles", "Musée national des châteaux de Versailles et de Trianon", "museum", "versailles"),
    "pinakothek": ("org:bayerische-staatsgemaeldesammlungen", "Bayerische Staatsgemäldesammlungen (Pinakothek, Munich)", "museum", "munich"),
    "mkg": ("org:mkg-hamburg", "Museum für Kunst und Gewerbe Hamburg", "museum", "hamburg"),
    "arco": ("org:iccd-arco-italy", "ICCD — Istituto Centrale per il Catalogo e la Documentazione (ArCo)", "archive", "rome"),
    "knoedler": ("org:m-knoedler-co", "M. Knoedler & Co.", "gallery", "new-york"),
    "goupil": ("org:goupil-et-cie", "Goupil & Cie / Boussod, Valadon & Cie", "gallery", "paris"),
    "nara": ("org:nara-usa", "National Archives and Records Administration (NARA)", "archive", "washington"),
    "mae": ("org:archives-diplomatiques-france", "Archives diplomatiques — Ministère de l'Europe et des Affaires étrangères", "archive", "paris"),
    "inha": ("org:inha-agorha", "Institut national d'histoire de l'art (INHA / AGORHA)", "archive", "paris"),
    "dhm": ("org:deutsches-historisches-museum", "Deutsches Historisches Museum (DHM), Berlin", "museum", "berlin"),
    "getty": ("org:getty-research-institute", "Getty Research Institute (Provenance Index)", "archive", "los-angeles"),
    "belgium_cell": ("org:belgian-looted-art-cell", "Belgian Economic Recovery Office / Looted Art Registry", "restitution_body", "brussels"),
    "rce_nl": ("org:rce-netherlands", "Cultural Heritage Agency of the Netherlands (RCE / NK-Collectie)", "restitution_body", "amsterdam"),
    "dzk": ("org:dzk-lostart", "German Lost Art Foundation (LostArt.de)", "restitution_body", "magdeburg"),
    "at_board": ("org:austrian-restitution-board", "Austrian Art Restitution Advisory Board (Kunstrückgabebeirat)", "restitution_body", "vienna"),
    "russian_lost": ("org:russian-ministry-of-culture-lost", "Russian Federation Catalogue of Lost Cultural Valuables", "archive", "moscow"),
    "pop_mnr": ("org:musees-nationaux-recuperation", "Base Rose-Valland (MNR — Musées Nationaux Récupération)", "restitution_body", "paris"),
}

COUNTRY_NAMES: dict[str, str] = {
    "AT": "Austria", "BE": "Belgium", "CA": "Canada", "CH": "Switzerland", "CN": "China",
    "CZ": "Czech Republic", "DE": "Germany", "DK": "Denmark", "ES": "Spain", "FR": "France",
    "GB": "United Kingdom", "GR": "Greece", "HU": "Hungary", "IE": "Ireland", "IL": "Israel",
    "IT": "Italy", "JP": "Japan", "LU": "Luxembourg", "NL": "Netherlands", "NO": "Norway",
    "PL": "Poland", "PT": "Portugal", "RO": "Romania", "RU": "Russia", "SE": "Sweden",
    "TH": "Thailand", "UA": "Ukraine", "US": "United States",
}


def _sha16(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _slug(text: str, max_len: int = 72) -> str:
    norm = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii").lower()
    s = _NON_ALNUM_RE.sub("-", norm).strip("-")
    if not s:
        return _sha16(text or "empty")[:12]
    if len(s) > max_len:
        return f"{s[:max_len - 9]}-{_sha16(text)[:8]}"
    return s


def _norm_key(text: str) -> str:
    norm = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii").lower()
    return _WS_RE.sub(" ", re.sub(r"[^\w\s]", " ", norm)).strip()


def _clean_artist_name(raw: str) -> tuple[str, str]:
    """Return ``(cleaned_canonical_name, qualifier)``. Empty name means skip."""
    if not raw:
        return "", "by"
    # Take first line / primary artist before semicolon or newline
    s = raw.replace("\r", "\n").splitlines()[0].split(";")[0].strip()
    if not s or len(s) < 2:
        return "", "by"
    qualifier = "by"
    for qname, pat in _QUALIFIER_PATTERNS:
        m = pat.match(s)
        if m:
            qualifier = qname
            s = s[m.end():].strip()
            break
    # Strip trailing parenthetical nationality/lifespan, e.g. "(French, 1830-1903)"
    for _ in range(2):
        s2 = _PAREN_TAIL_RE.sub("", s).strip()
        if s2 == s:
            break
        s = s2
    # Strip trailing ", 1830-1903" dates
    s = _YEARS_TAIL_RE.sub("", s).strip(" ,;:-")
    # Flip unambiguous "Last, First" -> "First Last" (single comma, no org keywords)
    if s.count(",") == 1 and not _ORG_KEYWORDS_RE.search(s):
        last, first = [p.strip() for p in s.split(",", 1)]
        if last and first and len(first) <= 40 and not re.search(r"\d", first):
            s = f"{first} {last}"
    s = _WS_RE.sub(" ", s).strip(" ,;:-")
    low = s.lower()
    if (
        len(s) < 3
        or low in _PLACEHOLDER_ARTISTS
        or low.startswith(("unknown ", "unidentified ", "anonymous ", "unattributed "))
        or not re.search(r"[A-Za-zÀ-ÿ]", s)
    ):
        return "", qualifier
    return s[:180], qualifier


def _classify_aat(text: str, explicit_aat: str = "") -> str | None:
    if explicit_aat:
        clean = explicit_aat.strip().removeprefix("aat:")
        if clean.isdigit():
            for code, _lbl, _kws in AAT_CONCEPTS:
                if code == clean:
                    return code
            return clean
    if not text:
        return None
    low = text.lower()
    for code, _lbl, kws in AAT_CONCEPTS:
        for kw in kws:
            if kw in low:
                return code
    return None


def _canonical_holding_org(kind: str, source_name: str, inst_field: str = "") -> tuple[str, str, str, str] | None:
    """Resolve a record's holding museum/archive to ``(org_id, name, org_kind, place_id)``."""
    low = f"{inst_field} {source_name}".lower()
    if kind == "aic_open" or "art institute of chicago" in low:
        return CANONICAL_ORGS["aic"]
    if kind == "cleveland_open" or "cleveland museum of art" in low:
        return CANONICAL_ORGS["cleveland"]
    if kind == "smk_open" or "statens museum for kunst" in low or "smk" in low:
        return CANONICAL_ORGS["smk"]
    if kind == "met_open" or "metropolitan museum of art" in low:
        return CANONICAL_ORGS["met"]
    if kind == "rijksmuseum_lido" or "rijksmuseum" in low:
        return CANONICAL_ORGS["rijksmuseum"]
    if "national gallery of art" in low:
        return CANONICAL_ORGS["nga"]
    if "museum of modern art" in low:
        return CANONICAL_ORGS["moma"]
    if "minneapolis institute of art" in low:
        return CANONICAL_ORGS["mia"]
    if source_name.strip().lower() == "tate" or "tate " in low:
        return CANONICAL_ORGS["tate"]
    if "walters art museum" in low:
        return CANONICAL_ORGS["walters"]
    if "smithsonian american art" in low:
        return CANONICAL_ORGS["saam"]
    if "national portrait gallery" in low and "smithsonian" in low:
        return CANONICAL_ORGS["npg"]
    if "national museum of asian art" in low:
        return CANONICAL_ORGS["nmaa"]
    if kind == "smithsonian_archive" or "archives of american art" in low:
        return CANONICAL_ORGS["aaa"]
    if "yale university" in low:
        return CANONICAL_ORGS["yale"]
    if "louvre" in low:
        return CANONICAL_ORGS["louvre"]
    if "d'orsay" in low or "d’orsay" in low:
        return CANONICAL_ORGS["orsay"]
    if "versailles" in low:
        return CANONICAL_ORGS["versailles"]
    if kind == "pinakothek_bstgs" or "pinakothek" in low or "staatsgemäldesammlungen" in low:
        return CANONICAL_ORGS["pinakothek"]
    if kind == "mkg_hamburg" or "kunst und gewerbe hamburg" in low:
        return CANONICAL_ORGS["mkg"]
    if kind == "arco_iccd":
        return CANONICAL_ORGS["arco"]
    if kind == "knoedler":
        return CANONICAL_ORGS["knoedler"]
    if kind == "goupil":
        return CANONICAL_ORGS["goupil"]
    if kind in ("card", "photo", "err_album"):
        return CANONICAL_ORGS["nara"]
    if kind == "diplomatie_209sup":
        return CANONICAL_ORGS["mae"]
    if kind in ("agorha_rothschild", "agorha_asian_art", "agorha_rama"):
        return CANONICAL_ORGS["inha"]
    if kind == "goering_record":
        return CANONICAL_ORGS["dhm"]
    if kind in ("sale_catalogue", "sale", "sale_lot", "sale_lot_early"):
        return CANONICAL_ORGS["getty"]
    if kind == "belgium_looted":
        return CANONICAL_ORGS["belgium_cell"]
    if kind in ("nk_record", "portal_record"):
        return CANONICAL_ORGS["rce_nl"]
    if kind == "lostart_report":
        return CANONICAL_ORGS["dzk"]
    if kind == "ruling":
        return CANONICAL_ORGS["at_board"]
    if kind == "lost_object":
        return CANONICAL_ORGS["russian_lost"]
    if kind == "notice":
        return CANONICAL_ORGS["pop_mnr"]
    # Generic named museum (e.g. French Joconde museums in kind='museum')
    label = (inst_field or source_name).strip()
    if label and kind in ("museum", "museum_open") and len(label) >= 3:
        return (f"org:{_slug(label)}", label[:200], "museum", "")
    return None


def _active_catalog_version_id(dsn: str) -> int:
    with psycopg.connect(dsn) as conn:
        row = conn.execute(
            """
            SELECT catalog_version_id FROM okg.catalog_versions
            WHERE deployment_name = 'provenance' AND status = 'applied'
            ORDER BY catalog_version_id DESC LIMIT 1
            """
        ).fetchone()
        if not row:
            raise RuntimeError("No applied provenance catalog version found in okg.catalog_versions")
        return int(row[0])


def _batched(stream: Iterable[NodeFact | EdgeFact], size: int) -> Iterator[list[NodeFact | EdgeFact]]:
    buf: list[NodeFact | EdgeFact] = []
    for item in stream:
        buf.append(item)
        if len(buf) >= size:
            yield buf
            buf = []
    if buf:
        yield buf


def _apply_facts(
    store: ChronosGraphStore,
    facts: Iterable[NodeFact | EdgeFact],
    *,
    source: str,
    label: str,
    branch: str = "default",
    batch_size: int = DEFAULT_BATCH_SIZE,
    dry_run: bool = False,
) -> dict[str, int]:
    t0 = time.monotonic()
    total = 0
    nodes_n = 0
    edges_n = 0
    if dry_run:
        for f in facts:
            total += 1
            if isinstance(f, NodeFact):
                nodes_n += 1
            else:
                edges_n += 1
        print(f"  [dry-run:{label}] {nodes_n:,} nodes, {edges_n:,} edges ({time.monotonic()-t0:.1f}s)", flush=True)
        return {"facts": total, "nodes": nodes_n, "edges": edges_n}

    run_id = f"run:{source}:{int(t0)}"
    obs = datetime.now(timezone.utc)
    for bidx, batch in enumerate(_batched(facts, batch_size), 1):
        res = store.apply_facts(
            batch,
            source=source,
            run_id=run_id,
            observed_at=obs,
            branch=branch,
            strict_endpoints=False,
        )
        total += len(batch)
        nodes_n += int(getattr(res, "nodes_written", 0) or 0)
        edges_n += int(getattr(res, "edges_written", 0) or 0)
        if bidx == 1 or bidx % 4 == 0:
            rate = total / max(time.monotonic() - t0, 0.01)
            print(f"  [akmon:{label}] batch {bidx}: {total:,} facts ({rate:,.0f}/s)", flush=True)
    dt = time.monotonic() - t0
    print(f"  [akmon:{label}] DONE: {total:,} facts in {dt:.1f}s ({total/max(dt,0.01):,.0f}/s)", flush=True)
    return {"facts": total, "nodes": nodes_n, "edges": edges_n}


def _chronos_tables(conn: psycopg.Connection) -> tuple[str, str]:
    ntbl = conn.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema='public' AND table_name LIKE '_chronos_b_interval_okg_graph_nodes_%' LIMIT 1"
    ).fetchone()[0]
    etbl = conn.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema='public' AND table_name LIKE '_chronos_b_interval_okg_graph_edges_%' LIMIT 1"
    ).fetchone()[0]
    return str(ntbl), str(etbl)


# ---------------------------------------------------------------------------
# Pass 0: Subtype drift cleanup (provenance_event_claim -> event_claim)
# ---------------------------------------------------------------------------

def fix_event_claim_subtype_drift(dsn: str, *, dry_run: bool = False) -> int:
    with psycopg.connect(dsn) as conn:
        ntbl, _ = _chronos_tables(conn)
        cnt = int(conn.execute(
            f"SELECT count(*) FROM public.{ntbl} WHERE NOT deleted AND subtype = 'provenance_event_claim'"
        ).fetchone()[0])
        print(f"[pass0:drift] Found {cnt:,} misnamed provenance_event_claim nodes.", flush=True)
        if cnt and not dry_run:
            conn.execute(
                f"UPDATE public.{ntbl} SET subtype = 'event_claim' WHERE NOT deleted AND subtype = 'provenance_event_claim'"
            )
            conn.commit()
            print(f"[pass0:drift] Unified {cnt:,} nodes into canonical 'event_claim' subtype.", flush=True)
        return cnt


# ---------------------------------------------------------------------------
# Pass 1: Places hierarchy, LegalFrameworks, and Getty AAT AuthorityEntity seed
# ---------------------------------------------------------------------------

def build_pass1_facts(dsn: str) -> tuple[list[NodeFact], list[EdgeFact], dict[str, str]]:
    """Return ``(nodes, edges, place_name_to_id)``."""
    nodes: list[NodeFact] = []
    edges: list[EdgeFact] = []
    place_by_norm: dict[str, str] = {}
    existing_places: set[str] = set()

    with psycopg.connect(dsn) as conn:
        # 1. Existing places -> country hierarchy + name index
        country_seen: set[str] = set()
        for pid, name, pkind, country, qid in conn.execute(
            "SELECT id, name, kind, country, qid FROM verso_serve.places"
        ).fetchall():
            pid_s = str(pid)
            existing_places.add(pid_s)
            if name:
                place_by_norm.setdefault(_norm_key(str(name)), pid_s)
            place_by_norm.setdefault(_norm_key(pid_s), pid_s)
            cc = str(country or "").strip().upper()
            if cc in COUNTRY_NAMES and not pid_s.startswith("country:"):
                cnid = f"provplace:country:{cc.lower()}"
                if cc not in country_seen:
                    country_seen.add(cc)
                    nodes.append(
                        NodeFact(
                            node_id=cnid,
                            subtype="provenance_place",
                            attrs={
                                "place_id": f"country:{cc.lower()}",
                                "name": COUNTRY_NAMES[cc],
                                "place_kind": "country",
                                "country": cc,
                                "lat": "",
                                "lon": "",
                                "qid": "",
                                "note": "Canonical country node for geographic hierarchy",
                            },
                            source_record_id={"place_id": f"country:{cc.lower()}"},
                            source_revision={"v": "1"},
                        )
                    )
                    place_by_norm.setdefault(_norm_key(COUNTRY_NAMES[cc]), f"country:{cc.lower()}")
                edges.append(
                    EdgeFact(
                        src=f"provplace:{pid_s}",
                        dst=cnid,
                        edge_type="part_of_place",
                        attrs={"relation": "in_country"},
                        source_record_id={"part_of_place": f"{pid_s}->{cc}"},
                        source_revision={"v": "1"},
                    )
                )

        # Ensure major museum/archive cities exist as ProvenancePlace nodes
        extra_cities = [
            ("chicago", "Chicago", "US"), ("cleveland", "Cleveland", "US"),
            ("copenhagen", "Copenhagen", "DK"), ("new-york", "New York", "US"),
            ("washington", "Washington, D.C.", "US"), ("minneapolis", "Minneapolis", "US"),
            ("london", "London", "GB"), ("baltimore", "Baltimore", "US"),
            ("new-haven", "New Haven", "US"), ("versailles", "Versailles", "FR"),
            ("hamburg", "Hamburg", "DE"), ("rome", "Rome", "IT"),
            ("los-angeles", "Los Angeles", "US"), ("brussels", "Brussels", "BE"),
            ("magdeburg", "Magdeburg", "DE"), ("moscow", "Moscow", "RU"),
            ("the-hague", "The Hague", "NL"), ("linz", "Linz", "AT"),
            ("vienna", "Vienna", "AT"), ("paris", "Paris", "FR"),
            ("munich", "Munich", "DE"), ("berlin", "Berlin", "DE"),
            ("amsterdam", "Amsterdam", "NL"),
        ]
        for cid, cname, cc in extra_cities:
            if cid not in existing_places:
                existing_places.add(cid)
                nodes.append(
                    NodeFact(
                        node_id=f"provplace:{cid}",
                        subtype="provenance_place",
                        attrs={
                            "place_id": cid, "name": cname, "place_kind": "town",
                            "country": cc, "lat": "", "lon": "", "qid": "", "note": "",
                        },
                        source_record_id={"place_id": cid},
                        source_revision={"v": "1"},
                    )
                )
                if cc in COUNTRY_NAMES:
                    edges.append(
                        EdgeFact(
                            src=f"provplace:{cid}",
                            dst=f"provplace:country:{cc.lower()}",
                            edge_type="part_of_place",
                            attrs={"relation": "in_country"},
                            source_record_id={"part_of_place": f"{cid}->{cc}"},
                            source_revision={"v": "1"},
                        )
                    )
            place_by_norm.setdefault(_norm_key(cname), cid)
            place_by_norm.setdefault(_norm_key(cid), cid)

        # 2. Seed Austrian Art Restitution Act + connect LegalFrameworks -> Places
        nodes.append(
            NodeFact(
                node_id="legal_framework:at-kunstrueckgabegesetz:1998:en",
                subtype="legal_framework",
                attrs={
                    "doc_id": "at-kunstrueckgabegesetz:1998:en",
                    "title": "Austrian Art Restitution Act (Kunstrückgabegesetz, BGBl. I Nr. 181/1998, as amended 2009)",
                    "jurisdiction": "Austria",
                    "effective_from": "1998-12-04",
                    "effective_to": "",
                    "citation": "BGBl. I Nr. 181/1998 (idF BGBl. I Nr. 117/2009)",
                    "summary": "Federal Act on the Restitution of Artworks from Austrian Federal Museums and Collections, advised by the Art Restitution Advisory Board (Kunstrückgabebeirat).",
                    "source_url": "https://provenienzforschung.gv.at/en/empfehlungen-des-beirats/",
                    "rights": "Austrian Federal Law / Public Domain",
                    "status": "in_force",
                },
                source_record_id={"doc_id": "at-kunstrueckgabegesetz:1998:en"},
                source_revision={"v": "1"},
            )
        )
        fw_jurisdictions = [
            ("legal_framework:at-kunstrueckgabegesetz:1998:en", "provplace:country:at"),
            ("legal_framework:de-advisory-commission:2016:en", "provplace:country:de"),
            ("legal_framework:de-arbitration:2025:en", "provplace:country:de"),
            ("legal_framework:nl-rc-procedure:2021:en", "provplace:country:nl"),
        ]
        for fw_nid, pl_nid in fw_jurisdictions:
            edges.append(
                EdgeFact(
                    src=fw_nid, dst=pl_nid, edge_type="applies_to_place",
                    attrs={"scope": "national_jurisdiction"},
                    source_record_id={"fw_place": f"{fw_nid}->{pl_nid}"},
                    source_revision={"v": "1"},
                )
            )

        # 3. Seed core Getty AAT AuthorityEntity nodes
        for code, label, _kws in AAT_CONCEPTS:
            nodes.append(
                NodeFact(
                    node_id=f"authority:aat:{code}",
                    subtype="authority_entity",
                    attrs={
                        "scheme": "aat",
                        "external_id": code,
                        "entity_class": "object_type",
                        "preferred_label": label,
                        "canonical_uri": f"http://vocab.getty.edu/aat/{code}",
                        "release_id": "getty-aat-core-v1",
                        "source_uri": f"http://vocab.getty.edu/aat/{code}",
                        "rights": "ODC-By 1.0 (Getty Art & Architecture Thesaurus)",
                        "alt_labels_json": json.dumps([{"language": "en", "label": label, "kind": "preferred"}]),
                    },
                    source_record_id={"authority": f"aat:{code}"},
                    source_revision={"v": "1"},
                )
            )

        # 4. Link TGN / GND place authorities to matching ProvenancePlace nodes
        for sc, eid, label in conn.execute(
            "SELECT scheme, external_id, preferred_label FROM verso_serve.authorities WHERE entity_class = 'place'"
        ).fetchall():
            pid = place_by_norm.get(_norm_key(str(label or "")))
            if pid:
                edges.append(
                    EdgeFact(
                        src=f"provplace:{pid}",
                        dst=f"authority:{sc}:{eid}",
                        edge_type="linked_to_authority",
                        attrs={"basis": "exact_place_label"},
                        source_record_id={"place_auth": f"{pid}->{sc}:{eid}"},
                        source_revision={"v": "1"},
                    )
                )

    print(f"[pass1:places_aat_law] {len(nodes):,} nodes, {len(edges):,} edges", flush=True)
    return nodes, edges, place_by_norm


# ---------------------------------------------------------------------------
# Pass 2: Clean Person & Organization layer + 100% AuthorityEntity wiring
# ---------------------------------------------------------------------------

def build_pass2_agents(
    dsn: str,
    place_by_norm: dict[str, str],
) -> tuple[
    list[NodeFact],
    list[EdgeFact],
    dict[str, str],  # norm_name -> person_node_id
    dict[str, str],  # ulan_id -> person_node_id
    dict[str, str],  # old_actor_id -> clean_node_id (person:* or org:*)
    dict[str, str],  # norm_org_name -> org_node_id
]:
    nodes_by_id: dict[str, NodeFact] = {}
    edges: list[EdgeFact] = []
    person_by_norm: dict[str, str] = {}
    person_by_ulan: dict[str, str] = {}
    org_by_norm: dict[str, str] = {}
    actor_to_clean: dict[str, str] = {}

    def _add_person(nid: str, name: str, *, source_actor_id: str = "", aliases: list[str] | None = None) -> None:
        if nid not in nodes_by_id:
            nodes_by_id[nid] = NodeFact(
                node_id=nid,
                subtype="person",
                attrs={
                    "person_id": nid.removeprefix("person:"),
                    "canonical_name": name[:200],
                    "birth_year": "",
                    "death_year": "",
                    "nationality": "",
                    "aliases_json": json.dumps(aliases or [], ensure_ascii=False),
                    "source_actor_id": source_actor_id,
                },
                source_record_id={"person_id": nid},
                source_revision={"v": "1"},
            )
        nk = _norm_key(name)
        if nk:
            person_by_norm.setdefault(nk, nid)

    def _add_org(nid: str, name: str, org_kind: str, *, place_id: str = "", source_actor_id: str = "") -> None:
        if nid not in nodes_by_id:
            nodes_by_id[nid] = NodeFact(
                node_id=nid,
                subtype="organization",
                attrs={
                    "org_id": nid.removeprefix("org:"),
                    "canonical_name": name[:200],
                    "org_kind": org_kind,
                    "founded_year": "",
                    "dissolved_year": "",
                    "aliases_json": "[]",
                    "source_actor_id": source_actor_id,
                },
                source_record_id={"org_id": nid},
                source_revision={"v": "1"},
            )
            if place_id:
                edges.append(
                    EdgeFact(
                        src=nid,
                        dst=f"provplace:{place_id}",
                        edge_type="located_at",
                        attrs={"basis": "canonical_institution_hq"},
                        source_record_id={"org_loc": f"{nid}->{place_id}"},
                        source_revision={"v": "1"},
                    )
                )
        nk = _norm_key(name)
        if nk:
            org_by_norm.setdefault(nk, nid)

    # 1. Seed canonical museum/archive/dealer/agency Organizations
    for _k, (oid, oname, okind, pid) in CANONICAL_ORGS.items():
        _add_org(oid, oname, okind, place_id=pid)
    for _pat, slug, oname, okind, pid in _BANK_CANONICAL_PATTERNS:
        _add_org(f"org:{slug}", oname, okind, place_id=pid)

    with psycopg.connect(dsn) as conn:
        # 2. Wire ALL 18,200+ AuthorityEntity nodes (ULAN, Austrian Lexikon, GND)
        auth_rows = conn.execute(
            "SELECT scheme, external_id, entity_class, preferred_label FROM verso_serve.authorities"
        ).fetchall()
        for sc, eid, eclass, label in auth_rows:
            sc_s, eid_s = str(sc), str(eid)
            lbl = str(label or "").strip()
            if not lbl or len(lbl) < 2:
                continue
            auth_nid = f"authority:{sc_s}:{eid_s}"
            if eclass == "person":
                clean_lbl, _ = _clean_artist_name(lbl)
                cname = clean_lbl or lbl
                nk = _norm_key(cname)
                pid = person_by_norm.get(nk) or f"person:{_slug(cname)}"
                _add_person(pid, cname, aliases=[lbl] if lbl != cname else [])
                if sc_s == "ulan":
                    person_by_ulan[eid_s] = pid
                edges.append(
                    EdgeFact(
                        src=pid, dst=auth_nid, edge_type="linked_to_authority",
                        attrs={"scheme": sc_s, "basis": "canonical_authority_seed"},
                        source_record_id={"auth_link": f"{pid}->{auth_nid}"},
                        source_revision={"v": "1"},
                    )
                )
            elif eclass == "organization":
                nk = _norm_key(lbl)
                oid = org_by_norm.get(nk) or f"org:{_slug(lbl)}"
                _add_org(oid, lbl, "other")
                edges.append(
                    EdgeFact(
                        src=oid, dst=auth_nid, edge_type="linked_to_authority",
                        attrs={"scheme": sc_s, "basis": "canonical_authority_seed"},
                        source_record_id={"auth_link": f"{oid}->{auth_nid}"},
                        source_revision={"v": "1"},
                    )
                )

        # 3. Clean all 32,264 verso_serve.actors -> Person / Organization / skip junk & addresses
        skipped_junk = 0
        rescued_places = 0
        reclassified_people = 0
        merged_banks = 0
        actor_place_map: dict[str, str] = {}

        for aid, label, ekind in conn.execute("SELECT id, label, entity_kind FROM verso_serve.actors").fetchall():
            aid_s = str(aid)
            lbl = _WS_RE.sub(" ", str(label or "").strip(" \t\r\n\\\"'"))
            if len(lbl) < 2 or not re.search(r"[A-Za-zÀ-ÿ]{2}", lbl):
                skipped_junk += 1
                continue
            nk = _norm_key(lbl)

            # Check canonical bank/storage/agency consolidation first
            matched_bank = False
            for pat, slug, cname, okind, pid in _BANK_CANONICAL_PATTERNS:
                if pat.search(lbl):
                    oid = f"org:{slug}"
                    _add_org(oid, cname, okind, place_id=pid, source_actor_id=aid_s)
                    actor_to_clean[aid_s] = oid
                    merged_banks += 1
                    matched_bank = True
                    break
            if matched_bank:
                continue

            # Detect pure geographic places / street addresses misclassified as actors
            if ekind != "person" and (nk in place_by_norm or (_STREET_OR_PLACE_RE.search(lbl) and not _ORG_KEYWORDS_RE.search(lbl))):
                rescued_places += 1
                if nk in place_by_norm:
                    actor_place_map[aid_s] = place_by_norm[nk]
                continue

            # Reclassify titled humans mistakenly marked organization
            is_org = (ekind == "organization" or bool(_ORG_KEYWORDS_RE.search(lbl))) and not bool(_PERSON_TITLE_RE.match(lbl))
            if ekind == "organization" and _PERSON_TITLE_RE.match(lbl) and not _ORG_KEYWORDS_RE.search(lbl):
                is_org = False
                reclassified_people += 1

            if is_org:
                oid = org_by_norm.get(nk) or f"org:{_slug(lbl)}"
                okind = (
                    "museum" if re.search(r"\b(?:museum|mus[eé]e|pinakothek|kunsthalle)\b", lbl, re.I)
                    else "auction_house" if re.search(r"\b(?:auktion|auction|dorotheum|sotheby|christie|drouot|lempertz|graupe)\b", lbl, re.I)
                    else "gallery" if re.search(r"\b(?:galerie|gallery|knoedler|goupil|wildenstein|bernheim)\b", lbl, re.I)
                    else "bank" if re.search(r"\b(?:bank|banque)\b", lbl, re.I)
                    else "archive" if re.search(r"\b(?:archiv|library|biblioth)\b", lbl, re.I)
                    else "other"
                )
                _add_org(oid, lbl, okind, source_actor_id=aid_s)
                actor_to_clean[aid_s] = oid
            else:
                clean_lbl, _ = _clean_artist_name(lbl)
                cname = clean_lbl or lbl
                cnk = _norm_key(cname)
                pid = person_by_norm.get(cnk) or f"person:{_slug(cname)}"
                _add_person(pid, cname, source_actor_id=aid_s)
                actor_to_clean[aid_s] = pid

        print(
            f"[pass2:hygiene] actors cleaned: mapped={len(actor_to_clean):,}, "
            f"skipped_junk={skipped_junk:,}, rescued_places={rescued_places:,}, "
            f"reclassified_people={reclassified_people:,}, merged_banks={merged_banks:,}",
            flush=True,
        )

        # 4. Mirror event_parties onto clean Person/Organization nodes (+ claim_occurred_at_place for rescued places!)
        valid_events = {str(r[0]) for r in conn.execute("SELECT id FROM verso_serve.event_claims").fetchall()}
        with conn.cursor(name="ont_parties_cur") as cur:
            cur.itersize = 20_000
            cur.execute("SELECT id, event_id, actor_id, role, written, stance FROM verso_serve.event_parties WHERE actor_id IS NOT NULL")
            for pid, ecid, aid, role, written, stance in cur:
                ecid_s, aid_s = str(ecid), str(aid)
                if ecid_s not in valid_events:
                    continue
                clean_nid = actor_to_clean.get(aid_s)
                if clean_nid:
                    edges.append(
                        EdgeFact(
                            src=clean_nid,
                            dst=f"evclaim:{ecid_s}",
                            edge_type="actor_participates_in",
                            attrs={
                                "party_id": str(pid),
                                "role": str(role or "mentioned"),
                                "written": str(written or "")[:200],
                                "stance": str(stance or "stated"),
                            },
                            source_record_id={"clean_party": f"{clean_nid}|{ecid_s}|{pid}"},
                            source_revision={"v": "1"},
                        )
                    )
                elif aid_s in actor_place_map:
                    pl_id = actor_place_map[aid_s]
                    edges.append(
                        EdgeFact(
                            src=f"evclaim:{ecid_s}",
                            dst=f"provplace:{pl_id}",
                            edge_type="occurred_at",
                            attrs={"basis": "rescued_place_from_actor", "written": str(written or "")[:160]},
                            source_record_id={"rescued_loc": f"{ecid_s}->{pl_id}"},
                            source_revision={"v": "1"},
                        )
                    )

    print(f"[pass2:agents] {len(nodes_by_id):,} Person/Org nodes, {len(edges):,} edges", flush=True)
    return list(nodes_by_id.values()), edges, person_by_norm, person_by_ulan, actor_to_clean, org_by_norm


# ---------------------------------------------------------------------------
# Pass 3: SaleEvent + ArchivalUnit + held_by + lot_in_sale + record_in_unit
# ---------------------------------------------------------------------------

def build_pass3_structure(
    dsn: str,
    place_by_norm: dict[str, str],
    org_by_norm: dict[str, str],
) -> tuple[list[NodeFact], list[EdgeFact], dict[str, str]]:
    """Return ``(nodes, edges, unit_to_sale_event_nid)``."""
    nodes_by_id: dict[str, NodeFact] = {}
    edges: list[EdgeFact] = []
    unit_to_sale_nid: dict[str, str] = {}

    def _ensure_org(name: str, org_kind: str = "other", place_id: str = "") -> str:
        nk = _norm_key(name)
        if nk in org_by_norm:
            return org_by_norm[nk]
        oid = f"org:{_slug(name)}"
        org_by_norm[nk] = oid
        if oid not in nodes_by_id:
            nodes_by_id[oid] = NodeFact(
                node_id=oid,
                subtype="organization",
                attrs={
                    "org_id": oid.removeprefix("org:"),
                    "canonical_name": name[:200],
                    "org_kind": org_kind,
                    "founded_year": "", "dissolved_year": "", "aliases_json": "[]", "source_actor_id": "",
                },
                source_record_id={"org_id": oid},
                source_revision={"v": "1"},
            )
            if place_id:
                edges.append(
                    EdgeFact(
                        src=oid, dst=f"provplace:{place_id}", edge_type="located_at",
                        attrs={"basis": "sale_city"},
                        source_record_id={"org_loc": f"{oid}->{place_id}"},
                        source_revision={"v": "1"},
                    )
                )
        return oid

    def _ensure_unit(uid: str, title: str, unit_kind: str, repo_org_id: str = "", level: str = "", parent_uid: str = "", date_words: str = "", handle: str = "") -> str:
        nid = f"archival_unit:{uid}"
        if nid not in nodes_by_id:
            nodes_by_id[nid] = NodeFact(
                node_id=nid,
                subtype="archival_unit",
                attrs={
                    "unit_id": uid[:180],
                    "title": title[:260],
                    "unit_kind": unit_kind,
                    "repository": repo_org_id,
                    "level": level[:80],
                    "date_words": date_words[:120],
                    "parent_unit_id": parent_uid[:180],
                    "handle": handle[:260],
                },
                source_record_id={"unit_id": uid},
                source_revision={"v": "1"},
            )
            if repo_org_id:
                edges.append(
                    EdgeFact(
                        src=nid, dst=repo_org_id, edge_type="held_by",
                        attrs={"basis": "repository"},
                        source_record_id={"unit_held": f"{uid}->{repo_org_id}"},
                        source_revision={"v": "1"},
                    )
                )
        return nid

    with psycopg.connect(dsn) as conn:
        # 1. Promote all sale_catalogue & sale records into SaleEvent nodes
        for rid, kind, title, src_raw, body_raw in conn.execute(
            "SELECT id, kind, title, source, body FROM verso_serve.records WHERE kind IN ('sale_catalogue', 'sale')"
        ).fetchall():
            body = body_raw if isinstance(body_raw, dict) else {}
            src = src_raw if isinstance(src_raw, dict) else {}
            fmap = {str(f.get("label") or ""): str(f.get("value") or "").strip() for f in (body.get("fields") or []) if isinstance(f, dict)}
            cat_no = str(body.get("unit") or fmap.get("Catalog number") or fmap.get("Catalogue number") or rid.split(":", 1)[-1]).strip()
            if not cat_no:
                continue
            snid = f"sale_event:{cat_no}"
            unit_to_sale_nid[cat_no] = snid
            ah = fmap.get("Auc house name 1") or fmap.get("Auction house") or ""
            city = fmap.get("City of sale") or fmap.get("City") or ""
            country = fmap.get("Country") or ""
            sale_code = fmap.get("Sale code") or ""
            year = fmap.get("Sale begin year") or (fmap.get("First day") or "")[:4]
            sale_date = "-".join(p for p in (fmap.get("Sale begin year"), fmap.get("Sale begin month"), fmap.get("Sale begin day")) if p) or fmap.get("First day") or ""
            if snid not in nodes_by_id:
                nodes_by_id[snid] = NodeFact(
                    node_id=snid,
                    subtype="sale_event",
                    attrs={
                        "sale_id": cat_no,
                        "title": str(title or f"Sale {cat_no}")[:260],
                        "catalog_number": cat_no,
                        "sale_code": sale_code[:80],
                        "sale_date": sale_date[:40],
                        "year": year[:10] if year.isdigit() else "",
                        "auction_house": ah[:200],
                        "city": city[:120],
                        "country": country[:80],
                        "source_name": str(src.get("name") or "")[:180],
                        "record_id": str(rid),
                    },
                    source_record_id={"sale_id": cat_no},
                    source_revision={"v": "1"},
                )
                pl_id = place_by_norm.get(_norm_key(city)) if city else None
                if pl_id:
                    edges.append(
                        EdgeFact(
                            src=snid, dst=f"provplace:{pl_id}", edge_type="occurred_at",
                            attrs={"city": city[:120]},
                            source_record_id={"sale_loc": f"{cat_no}->{pl_id}"},
                            source_revision={"v": "1"},
                        )
                    )
                if ah and len(ah) >= 2 and ah.lower() not in ("unknown", "none", "n/a"):
                    ah_oid = _ensure_org(ah, "auction_house", place_id=pl_id or "")
                    edges.append(
                        EdgeFact(
                            src=snid, dst=ah_oid, edge_type="conducted_by",
                            attrs={"auction_house": ah[:180]},
                            source_record_id={"sale_ah": f"{cat_no}->{ah_oid}"},
                            source_revision={"v": "1"},
                        )
                    )
            edges.append(
                EdgeFact(
                    src=f"provrec:{rid}", dst=snid, edge_type="lot_in_sale",
                    attrs={"role": "catalogue_record"},
                    source_record_id={"cat_sale": f"{rid}->{cat_no}"},
                    source_revision={"v": "1"},
                )
            )

        # 2. Promote archive_unit & err_album into ArchivalUnit hierarchy
        unit_parent_links: list[tuple[str, str]] = []
        for rid, kind, title, body_raw in conn.execute(
            "SELECT id, kind, title, body FROM verso_serve.records WHERE kind IN ('archive_unit', 'err_album')"
        ).fetchall():
            body = body_raw if isinstance(body_raw, dict) else {}
            fmap = {str(f.get("label") or ""): str(f.get("value") or "").strip() for f in (body.get("fields") or []) if isinstance(f, dict)}
            uid = str(body.get("unit") or fmap.get("Unit number") or rid.split(":", 1)[-1]).strip()
            parent = fmap.get("Part of") or ""
            ukind = "err_album" if kind == "err_album" else "archival_fonds"
            repo = CANONICAL_ORGS["nara"][0] if kind == "err_album" else ""
            unid = _ensure_unit(
                f"{kind}:{_slug(uid)}",
                str(title or uid),
                ukind,
                repo_org_id=repo,
                level=fmap.get("Level") or fmap.get("Level of description") or "",
                parent_uid=parent,
                date_words=fmap.get("Date as written") or "",
                handle=fmap.get("Handle") or "",
            )
            edges.append(
                EdgeFact(
                    src=f"provrec:{rid}", dst=unid, edge_type="record_in_unit",
                    attrs={"role": "unit_record"},
                    source_record_id={"rec_u": f"{rid}->{unid}"},
                    source_revision={"v": "1"},
                )
            )
            if parent:
                p_unid = _ensure_unit(f"parent:{_slug(parent)}", parent, "archival_fonds", repo_org_id=repo)
                unit_parent_links.append((unid, p_unid))

        for child_u, parent_u in unit_parent_links:
            if child_u != parent_u:
                edges.append(
                    EdgeFact(
                        src=child_u, dst=parent_u, edge_type="part_of_unit",
                        attrs={"basis": "archival_hierarchy"},
                        source_record_id={"u_hier": f"{child_u}->{parent_u}"},
                        source_revision={"v": "1"},
                    )
                )

        # 3. Stream ALL 2.26M records for lot_in_sale, held_by, and record_in_unit
        with conn.cursor(name="ont_struct_recs_cur") as cur:
            cur.itersize = 25_000
            cur.execute(
                """
                SELECT id, kind, source->>'name' AS src_name,
                       body->>'unit' AS unit_val,
                       body->'fields' AS flds
                FROM verso_serve.records
                """
            )
            for rid, kind, src_name, unit_val, flds in cur:
                rid_s = str(rid)
                kind_s = str(kind)
                rec_nid = f"provrec:{rid_s}"
                src_s = str(src_name or "")
                unit_s = str(unit_val or "").strip()

                # Auction lots -> SaleEvent (830k+ edges!)
                if kind_s in ("sale_lot", "sale_lot_early"):
                    snid = unit_to_sale_nid.get(unit_s)
                    if not snid and unit_s:
                        snid = f"sale_event:{unit_s}"
                        unit_to_sale_nid[unit_s] = snid
                        nodes_by_id[snid] = NodeFact(
                            node_id=snid, subtype="sale_event",
                            attrs={
                                "sale_id": unit_s, "title": f"Auction Sale {unit_s}",
                                "catalog_number": unit_s, "sale_code": "", "sale_date": "",
                                "year": "", "auction_house": "", "city": "", "country": "",
                                "source_name": src_s[:180], "record_id": "",
                            },
                            source_record_id={"sale_id": unit_s}, source_revision={"v": "1"},
                        )
                    if snid:
                        edges.append(
                            EdgeFact(
                                src=rec_nid, dst=snid, edge_type="lot_in_sale",
                                attrs={"kind": kind_s},
                                source_record_id={"lot_sale": f"{rid_s}->{snid}"},
                                source_revision={"v": "1"},
                            )
                        )
                    continue

                if kind_s == "heidelberg_sale":
                    # Group Heidelberg OCR lots by auction house + sale date
                    fmap = {str(f.get("label") or ""): str(f.get("value") or "").strip() for f in (flds or []) if isinstance(f, dict)}
                    ah = fmap.get("Auction house") or "Heidelberg German Sales"
                    sd = fmap.get("Sale date") or ""
                    cat_key = f"heidelberg:{_slug(f'{ah}-{sd}')}"
                    snid = f"sale_event:{cat_key}"
                    if snid not in nodes_by_id:
                        nodes_by_id[snid] = NodeFact(
                            node_id=snid, subtype="sale_event",
                            attrs={
                                "sale_id": cat_key, "title": f"{ah} ({sd})".strip(),
                                "catalog_number": cat_key, "sale_code": "", "sale_date": sd[:40],
                                "year": sd[:4] if sd[:4].isdigit() else "",
                                "auction_house": ah[:180], "city": "", "country": "Germany",
                                "source_name": "Heidelberg University Library — German Sales 1930–1945", "record_id": "",
                            },
                            source_record_id={"sale_id": cat_key}, source_revision={"v": "1"},
                        )
                        ah_oid = _ensure_org(ah, "auction_house")
                        edges.append(
                            EdgeFact(
                                src=snid, dst=ah_oid, edge_type="conducted_by",
                                attrs={"auction_house": ah[:180]},
                                source_record_id={"sale_ah": f"{cat_key}->{ah_oid}"},
                                source_revision={"v": "1"},
                            )
                        )
                    edges.append(
                        EdgeFact(
                            src=rec_nid, dst=snid, edge_type="lot_in_sale",
                            attrs={"kind": "heidelberg_sale"},
                            source_record_id={"lot_sale": f"{rid_s}->{snid}"},
                            source_revision={"v": "1"},
                        )
                    )
                    continue

                # Holding Organization (museums, archives, dealers, registries)
                inst_field = ""
                if kind_s in ("museum", "museum_open", "ledger") and flds:
                    for f in flds:
                        if isinstance(f, dict) and f.get("label") in ("Museum", "Institution", "Dealer", "Repository"):
                            inst_field = str(f.get("value") or "").strip()
                            break
                org_info = _canonical_holding_org(kind_s, src_s, inst_field)
                if org_info is not None:
                    oid, oname, okind, pid = org_info
                    if oid not in nodes_by_id and _norm_key(oname) not in org_by_norm:
                        oid = _ensure_org(oname, okind, place_id=pid)
                    else:
                        oid = org_by_norm.get(_norm_key(oname), oid)
                    edges.append(
                        EdgeFact(
                            src=rec_nid, dst=oid, edge_type="held_by",
                            attrs={"kind": kind_s},
                            source_record_id={"held": f"{rid_s}->{oid}"},
                            source_revision={"v": "1"},
                        )
                    )

                # ArchivalUnit membership for stock books, NARA series, 209SUP cotes, volumes, registries
                if kind_s == "goupil" and flds:
                    bk = next((str(f.get("value") or "").strip() for f in flds if isinstance(f, dict) and f.get("label") == "Stock book number (stock_book_no_1)"), "")
                    if bk:
                        unid = _ensure_unit(f"goupil-book-{_slug(bk)}", f"Goupil Stock Book {bk}", "stock_book", CANONICAL_ORGS["goupil"][0])
                        edges.append(EdgeFact(src=rec_nid, dst=unid, edge_type="record_in_unit", attrs={"kind": "goupil"}, source_record_id={"ru": f"{rid_s}->{unid}"}, source_revision={"v": "1"}))
                elif kind_s == "knoedler" and flds:
                    bk = next((str(f.get("value") or "").strip() for f in flds if isinstance(f, dict) and f.get("label") == "Stock book"), "")
                    if bk:
                        unid = _ensure_unit(f"knoedler-book-{_slug(bk)}", f"Knoedler Stock Book {bk}", "stock_book", CANONICAL_ORGS["knoedler"][0])
                        edges.append(EdgeFact(src=rec_nid, dst=unid, edge_type="record_in_unit", attrs={"kind": "knoedler"}, source_record_id={"ru": f"{rid_s}->{unid}"}, source_revision={"v": "1"}))
                elif kind_s == "diplomatie_209sup" and flds:
                    cote = next((str(f.get("value") or "").strip() for f in flds if isinstance(f, dict) and f.get("label") == "Archival cote"), "")
                    if cote:
                        unid = _ensure_unit(f"209sup-{_slug(cote)}", f"Archives diplomatiques {cote}", "archival_cote", CANONICAL_ORGS["mae"][0])
                        edges.append(EdgeFact(src=rec_nid, dst=unid, edge_type="record_in_unit", attrs={"kind": "diplomatie_209sup"}, source_record_id={"ru": f"{rid_s}->{unid}"}, source_revision={"v": "1"}))
                elif kind_s == "loss_claim" and flds:
                    vol = next((str(f.get("value") or "").strip() for f in flds if isinstance(f, dict) and f.get("label") == "Volume"), "")
                    if vol:
                        unid = _ensure_unit(f"loss-claim-{_slug(vol)}", f"Loss Claim Volume {vol}", "claim_volume")
                        edges.append(EdgeFact(src=rec_nid, dst=unid, edge_type="record_in_unit", attrs={"kind": "loss_claim"}, source_record_id={"ru": f"{rid_s}->{unid}"}, source_revision={"v": "1"}))
                elif kind_s in ("card", "photo") and flds:
                    ser = next((str(f.get("value") or "").strip() for f in flds if isinstance(f, dict) and f.get("label") == "Series"), "")
                    if ser:
                        unid = _ensure_unit(f"nara-series-{_slug(ser)}", ser, "microfilm_series", CANONICAL_ORGS["nara"][0])
                        edges.append(EdgeFact(src=rec_nid, dst=unid, edge_type="record_in_unit", attrs={"kind": kind_s}, source_record_id={"ru": f"{rid_s}->{unid}"}, source_revision={"v": "1"}))
                elif kind_s in ("lost_object", "portal_record", "wikidata_entry", "wikidata_registry", "wikidata"):
                    reg_map = {
                        "lost_object": ("reg-russian-lost", "Russian Catalogue of Lost Cultural Valuables", CANONICAL_ORGS["russian_lost"][0]),
                        "portal_record": ("reg-dutch-portal", "Dutch Looted Art Portal Registry", CANONICAL_ORGS["rce_nl"][0]),
                        "wikidata_entry": ("reg-wikidata-entries", "Wikidata Provenance & Museum Inventory Entries", ""),
                        "wikidata_registry": ("reg-wikidata-registries", "Wikidata Restitution Registry Cross-References", ""),
                        "wikidata": ("reg-wikidata-items", "Wikidata Provenance Artwork Items", ""),
                    }
                    ukey, utitle, urepo = reg_map[kind_s]
                    unid = _ensure_unit(ukey, utitle, "registry", urepo)
                    edges.append(EdgeFact(src=rec_nid, dst=unid, edge_type="record_in_unit", attrs={"kind": kind_s}, source_record_id={"ru": f"{rid_s}->{unid}"}, source_revision={"v": "1"}))

    print(f"[pass3:structure] {len(nodes_by_id):,} SaleEvent/ArchivalUnit/Org nodes, {len(edges):,} edges", flush=True)
    return list(nodes_by_id.values()), edges, unit_to_sale_nid


# ---------------------------------------------------------------------------
# Pass 4: Collections & LegalFramework Citations (rulings/reports only!)
# ---------------------------------------------------------------------------

def build_pass4_collections_and_law(dsn: str, person_by_norm: dict[str, str]) -> tuple[list[NodeFact], list[EdgeFact]]:
    nodes_by_id: dict[str, NodeFact] = {}
    edges: list[EdgeFact] = []

    def _ensure_collection(cid: str, name: str, ckind: str, err_code: str = "", owner_org: str = "") -> str:
        nid = f"collection:{cid}"
        if nid not in nodes_by_id:
            nodes_by_id[nid] = NodeFact(
                node_id=nid,
                subtype="collection",
                attrs={
                    "collection_id": cid[:120],
                    "name": name[:240],
                    "collection_kind": ckind,
                    "err_code": err_code[:40],
                    "note": "",
                },
                source_record_id={"collection_id": cid},
                source_revision={"v": "1"},
            )
            if owner_org:
                edges.append(
                    EdgeFact(
                        src=nid, dst=owner_org, edge_type="owned_by",
                        attrs={"basis": "institutional_pool"},
                        source_record_id={"col_own": f"{cid}->{owner_org}"},
                        source_revision={"v": "1"},
                    )
                )
            else:
                # Link named private collections to matching Person node when unambiguous
                p_nid = person_by_norm.get(_norm_key(name))
                if p_nid:
                    edges.append(
                        EdgeFact(
                            src=nid, dst=p_nid, edge_type="owned_by",
                            attrs={"basis": "exact_collector_name"},
                            source_record_id={"col_own": f"{cid}->{p_nid}"},
                            source_revision={"v": "1"},
                        )
                    )
        return nid

    with psycopg.connect(dsn) as conn:
        # 1. Named collections across ERR, Smithsonian, NK, LostArt, AGORHA Rothschild, Göring, MNR
        for rid, kind, body_raw in conn.execute(
            """
            SELECT id, kind, body FROM verso_serve.records
            WHERE kind IN ('err_card', 'smithsonian_archive', 'nk_record', 'lostart_report', 'agorha_rothschild', 'goering_record', 'notice')
            """
        ).fetchall():
            rid_s = str(rid)
            kind_s = str(kind)
            rec_nid = f"provrec:{rid_s}"
            body = body_raw if isinstance(body_raw, dict) else {}
            flds = body.get("fields") or []

            if kind_s == "agorha_rothschild":
                cnid = _ensure_collection("rothschild-collection", "Rothschild Collection", "private_collection")
                edges.append(EdgeFact(src=rec_nid, dst=cnid, edge_type="in_collection", attrs={"source": "agorha_rothschild"}, source_record_id={"rc": f"{rid_s}->{cnid}"}, source_revision={"v": "1"}))
            elif kind_s == "goering_record":
                cnid = _ensure_collection("hermann-goering-collection", "Hermann Göring Collection", "wartime_collection")
                edges.append(EdgeFact(src=rec_nid, dst=cnid, edge_type="in_collection", attrs={"source": "goering_record"}, source_record_id={"rc": f"{rid_s}->{cnid}"}, source_revision={"v": "1"}))
            elif kind_s == "notice" and rid_s.startswith("notice:MNR"):
                cnid = _ensure_collection("mnr-recuperation", "MNR — Musées Nationaux Récupération", "recuperation_pool", owner_org=CANONICAL_ORGS["pop_mnr"][0])
                edges.append(EdgeFact(src=rec_nid, dst=cnid, edge_type="in_collection", attrs={"source": "mnr"}, source_record_id={"rc": f"{rid_s}->{cnid}"}, source_revision={"v": "1"}))
            elif kind_s == "nk_record":
                cnid = _ensure_collection("nk-collectie", "NK-Collectie (Netherlands Art Property Collection)", "recuperation_pool", owner_org=CANONICAL_ORGS["rce_nl"][0])
                edges.append(EdgeFact(src=rec_nid, dst=cnid, edge_type="in_collection", attrs={"source": "nk_record"}, source_record_id={"rc": f"{rid_s}->{cnid}"}, source_revision={"v": "1"}))

            for f in flds:
                if not isinstance(f, dict):
                    continue
                lbl = str(f.get("label") or "")
                if lbl not in ("Collection", "Documented collections"):
                    continue
                raw_val = str(f.get("value") or "").strip()
                if not raw_val:
                    continue
                for part in re.split(r"\s*[;|]\s*", raw_val)[:4]:
                    part = part.strip(" .,-")
                    if len(part) < 3 or part.lower() in ("unknown", "none", "unidentified", "n/a", "other"):
                        continue
                    ckind = "archival_fonds" if kind_s == "smithsonian_archive" else "private_collection"
                    cnid = _ensure_collection(_slug(part), part, ckind)
                    edges.append(EdgeFact(src=rec_nid, dst=cnid, edge_type="in_collection", attrs={"field": lbl}, source_record_id={"rc": f"{rid_s}->{cnid}"}, source_revision={"v": "1"}))

        # 2. Austrian Art Restitution Advisory Board rulings -> Kunstrückgabegesetz
        for (rid,) in conn.execute("SELECT id FROM verso_serve.records WHERE kind = 'ruling'").fetchall():
            edges.append(
                EdgeFact(
                    src=f"provrec:{rid}",
                    dst="legal_framework:at-kunstrueckgabegesetz:1998:en",
                    edge_type="cites_framework",
                    attrs={"basis": "austrian_advisory_board_ruling"},
                    source_record_id={"rfw": f"{rid}->at-kunstrueckgabegesetz"},
                    source_revision={"v": "1"},
                )
            )

    print(f"[pass4:collections_law] {len(nodes_by_id):,} Collection nodes, {len(edges):,} edges", flush=True)
    return list(nodes_by_id.values()), edges


# ---------------------------------------------------------------------------
# Pass 5: Artist Attribution (attributed_to -> Person) + AAT classified_as
# ---------------------------------------------------------------------------

def stream_pass5_artists_and_aat(
    dsn: str,
    person_by_norm: dict[str, str],
    person_by_ulan: dict[str, str],
) -> tuple[list[NodeFact], list[EdgeFact]]:
    new_persons: dict[str, NodeFact] = {}
    edges: list[EdgeFact] = []
    # Count candidate artist frequencies first? Single streaming pass: create Person for every
    # clean artist matching ULAN/Lexikon/Actor OR appearing >=2 times (keeps single-typo noise out!)
    artist_counts: collections.Counter[str] = collections.Counter()
    artist_canonical: dict[str, str] = {}

    with psycopg.connect(dsn) as conn:
        with conn.cursor(name="ont_artist_cnt_cur") as cur:
            cur.itersize = 30_000
            cur.execute("SELECT artist FROM verso_serve.records WHERE coalesce(artist, '') <> ''")
            for (art,) in cur:
                cname, _ = _clean_artist_name(str(art))
                if cname:
                    nk = _norm_key(cname)
                    if nk:
                        artist_counts[nk] += 1
                        artist_canonical.setdefault(nk, cname)

        kept_new_artists = {nk for nk, cnt in artist_counts.items() if cnt >= 2 and nk not in person_by_norm}
        print(
            f"[pass5:artists] {len(artist_counts):,} distinct normalized artists -> "
            f"{len(kept_new_artists):,} multi-record new Person nodes + {len(person_by_norm):,} existing Person nodes",
            flush=True,
        )
        for nk in kept_new_artists:
            cname = artist_canonical[nk]
            pid = f"person:{_slug(cname)}"
            person_by_norm[nk] = pid
            if pid not in new_persons:
                new_persons[pid] = NodeFact(
                    node_id=pid,
                    subtype="person",
                    attrs={
                        "person_id": pid.removeprefix("person:"),
                        "canonical_name": cname[:200],
                        "birth_year": "", "death_year": "", "nationality": "",
                        "aliases_json": "[]", "source_actor_id": "",
                    },
                    source_record_id={"person_id": pid},
                    source_revision={"v": "1"},
                )

        # Single streaming pass over all 2.26M records for attributed_to + Goupil ULAN + AAT classified_as
        attr_edges = 0
        aat_edges = 0
        ulan_rec_edges = 0
        with conn.cursor(name="ont_art_aat_cur") as cur:
            cur.itersize = 25_000
            cur.execute(
                """
                SELECT id, kind, artist, body->>'aat_id' AS aat_id, body->'fields' AS flds
                FROM verso_serve.records
                """
            )
            for rid, kind, artist, aat_id, flds in cur:
                rid_s = str(rid)
                rec_nid = f"provrec:{rid_s}"

                # 1. Explicit Goupil Artist ULAN ID -> Person & AuthorityEntity
                pid_resolved = None
                qual = "by"
                if kind == "goupil" and flds:
                    for f in flds:
                        if isinstance(f, dict) and f.get("label") == "Artist ULAN ID":
                            uid = str(f.get("value") or "").strip()
                            if uid.isdigit():
                                pid_resolved = person_by_ulan.get(uid)
                                if pid_resolved:
                                    edges.append(
                                        EdgeFact(
                                            src=rec_nid, dst=f"authority:ulan:{uid}",
                                            edge_type="linked_to_authority",
                                            attrs={"basis": "goupil_explicit_ulan"},
                                            source_record_id={"ru_ulan": f"{rid_s}->ulan:{uid}"},
                                            source_revision={"v": "1"},
                                        )
                                    )
                                    ulan_rec_edges += 1
                                    break

                # 2. Artist string -> Person (attributed_to)
                if not pid_resolved and artist:
                    cname, qual = _clean_artist_name(str(artist))
                    if cname:
                        pid_resolved = person_by_norm.get(_norm_key(cname))
                if pid_resolved:
                    edges.append(
                        EdgeFact(
                            src=rec_nid, dst=pid_resolved, edge_type="attributed_to",
                            attrs={"qualifier": qual},
                            source_record_id={"attr": f"{rid_s}->{pid_resolved}"},
                            source_revision={"v": "1"},
                        )
                    )
                    attr_edges += 1

                # 3. Getty AAT object-type classification
                obj_txt = ""
                if not aat_id and flds:
                    for f in flds:
                        if isinstance(f, dict) and f.get("label") in (
                            "Object type", "Object Type", "Classification", "Kind of object",
                            "Object category", "Nature", "Domaine", "Kind of goods (from the volume and its section)",
                        ):
                            v = str(f.get("value") or "").strip()
                            if v:
                                obj_txt = v
                                break
                aat_code = _classify_aat(obj_txt, str(aat_id or ""))
                if aat_code and any(c[0] == aat_code for c in AAT_CONCEPTS):
                    edges.append(
                        EdgeFact(
                            src=rec_nid, dst=f"authority:aat:{aat_code}",
                            edge_type="classified_as",
                            attrs={"basis": "explicit_aat" if aat_id else "object_type_field"},
                            source_record_id={"aat": f"{rid_s}->aat:{aat_code}"},
                            source_revision={"v": "1"},
                        )
                    )
                    aat_edges += 1

    print(
        f"[pass5:artists_aat] {len(new_persons):,} new Persons, "
        f"{attr_edges:,} attributed_to, {aat_edges:,} classified_as, {ulan_rec_edges:,} explicit Goupil ULAN edges",
        flush=True,
    )
    return list(new_persons.values()), edges


# ---------------------------------------------------------------------------
# Pass 6: Cross-record exact links + Goupil / Getty Seller EventClaims + AGORHA Associates
# ---------------------------------------------------------------------------

def build_pass6_links_and_claims(
    dsn: str,
    person_by_norm: dict[str, str],
    org_by_norm: dict[str, str],
    place_by_norm: dict[str, str],
    unit_to_sale_nid: dict[str, str],
) -> tuple[list[NodeFact], list[EdgeFact]]:
    nodes: dict[str, NodeFact] = {}
    edges: list[EdgeFact] = []

    def _emit_group_links(groups: dict[str, list[str]], edge_type: str, id_kind: str, max_group: int = 12) -> int:
        cnt = 0
        for val, rids in groups.items():
            uniq = sorted(set(rids))
            if len(uniq) < 2 or len(uniq) > max_group:
                continue
            anchor = uniq[0]
            for other in uniq[1:]:
                edges.append(
                    EdgeFact(
                        src=f"provrec:{anchor}",
                        dst=f"provrec:{other}",
                        edge_type=edge_type,
                        attrs={"identifier_kind": id_kind, "identifier_value": val[:120]},
                        source_record_id={edge_type: f"{anchor}|{other}|{val[:40]}"},
                        source_revision={"v": "1"},
                    )
                )
                cnt += 1
        return cnt

    def _resolve_or_mint_person(raw: str) -> str | None:
        cname, _ = _clean_artist_name(raw)
        if not cname:
            return None
        nk = _norm_key(cname)
        if nk in person_by_norm:
            return person_by_norm[nk]
        pid = f"person:{_slug(cname)}"
        person_by_norm[nk] = pid
        if pid not in nodes:
            nodes[pid] = NodeFact(
                node_id=pid, subtype="person",
                attrs={
                    "person_id": pid.removeprefix("person:"), "canonical_name": cname[:200],
                    "birth_year": "", "death_year": "", "nationality": "",
                    "aliases_json": "[]", "source_actor_id": "",
                },
                source_record_id={"person_id": pid}, source_revision={"v": "1"},
            )
        return pid

    with psycopg.connect(dsn) as conn:
        # 1. Exact cross-record links: goupil_object_ID, LostArt ID, JdP, same_accession_number
        goupil_groups: dict[str, list[str]] = collections.defaultdict(list)
        lostart_groups: dict[str, list[str]] = collections.defaultdict(list)
        jdp_groups: dict[str, list[str]] = collections.defaultdict(list)
        acc_groups: dict[str, list[str]] = collections.defaultdict(list)

        # 1a. Goupil object links + structured Goupil Buyer/Seller EventClaims!
        goupil_claims = 0
        for rid, title, flds in conn.execute(
            "SELECT id, title, body->'fields' FROM verso_serve.records WHERE kind = 'goupil'"
        ).fetchall():
            rid_s = str(rid)
            fmap = {str(f.get("label") or ""): str(f.get("value") or "").strip() for f in (flds or []) if isinstance(f, dict)}
            goid = fmap.get("goupil_object_ID (groups the entries of one work)") or ""
            if goid and len(goid) >= 2:
                goupil_groups[goid].append(rid_s)

            buyer = fmap.get("Buy Auth Name") or fmap.get("Buyer Name") or ""
            seller = fmap.get("Sell Auth Name") or fmap.get("Seller Name") or ""
            sale_yr = fmap.get("Sale Date-Year") or fmap.get("Entry Date-Year") or ""
            sale_loc = fmap.get("Sale Location") or ""
            tx = fmap.get("Transaction") or "sale"
            if (buyer and len(buyer) >= 3) or (seller and len(seller) >= 3):
                ecid = f"goupil:{_sha16(f'{rid_s}|{buyer}|{seller}|{sale_yr}')}"
                cnid = f"evclaim:{ecid}"
                excerpt = f"Goupil stock book ({tx}): " + "; ".join(
                    p for p in (
                        f"Seller: {seller}" if seller else "",
                        f"Buyer: {buyer}" if buyer else "",
                        f"Date: {sale_yr}" if sale_yr else "",
                        f"Location: {sale_loc}" if sale_loc else "",
                    ) if p
                )
                nodes[cnid] = NodeFact(
                    node_id=cnid, subtype="event_claim",
                    attrs={
                        "event_id": ecid,
                        "evidence_id": f"ev:{ecid}",
                        "record_id": rid_s,
                        "source_family": "goupil",
                        "locator": fmap.get("PI Record No.") or rid_s,
                        "reading": excerpt[:500],
                        "reading_sha256": _sha16(excerpt),
                        "public_excerpt": excerpt[:300],
                        "graph_public": "true",
                        "event_kind": "sale" if buyer else "purchase",
                        "stance": "stated",
                        "duress": "unstated",
                        "attributed_to": "Getty Provenance Index — Goupil Stock Books",
                        "date_words": sale_yr[:20],
                        "y0": sale_yr[:4] if sale_yr[:4].isdigit() else "",
                        "y1": sale_yr[:4] if sale_yr[:4].isdigit() else "",
                        "source_order": "0",
                        "subject_key": "primary",
                        "subject_description": str(title or rid_s)[:300],
                        "unit": "object",
                    },
                    source_record_id={"event_id": ecid}, source_revision={"v": "1"},
                )
                edges.append(EdgeFact(src=cnid, dst=f"provrec:{rid_s}", edge_type="claim_documented_in", attrs={"source_family": "goupil"}, source_record_id={"cd": ecid}, source_revision={"v": "1"}))
                edges.append(EdgeFact(src=CANONICAL_ORGS["goupil"][0], dst=cnid, edge_type="actor_participates_in", attrs={"role": "dealer"}, source_record_id={"ap": f"goupil|{ecid}"}, source_revision={"v": "1"}))
                if buyer and buyer.lower() not in ("unknown", "none", "n/a", "anonymous"):
                    bnid = org_by_norm.get(_norm_key(buyer)) or _resolve_or_mint_person(buyer)
                    if bnid:
                        edges.append(EdgeFact(src=bnid, dst=cnid, edge_type="actor_participates_in", attrs={"role": "buyer", "written": buyer[:160]}, source_record_id={"ap": f"b|{ecid}"}, source_revision={"v": "1"}))
                if seller and seller.lower() not in ("unknown", "none", "n/a", "anonymous"):
                    snid = org_by_norm.get(_norm_key(seller)) or _resolve_or_mint_person(seller)
                    if snid:
                        edges.append(EdgeFact(src=snid, dst=cnid, edge_type="actor_participates_in", attrs={"role": "seller", "written": seller[:160]}, source_record_id={"ap": f"s|{ecid}"}, source_revision={"v": "1"}))
                if sale_loc:
                    pl_id = place_by_norm.get(_norm_key(sale_loc))
                    if pl_id:
                        edges.append(EdgeFact(src=cnid, dst=f"provplace:{pl_id}", edge_type="occurred_at", attrs={"written": sale_loc[:120]}, source_record_id={"loc": f"{ecid}->{pl_id}"}, source_revision={"v": "1"}))
                goupil_claims += 1

        # 1b. LostArt & JdP exact identifier links
        for rid, nums in conn.execute(
            """
            SELECT id, body->'numbers' FROM verso_serve.records
            WHERE kind IN ('lostart_report', 'wikidata_entry', 'wikidata_registry', 'nk_record', 'notice', 'wikidata', 'err_card')
              AND jsonb_array_length(coalesce(body->'numbers', '[]'::jsonb)) > 0
            """
        ).fetchall():
            rid_s = str(rid)
            for n in (nums or []):
                if not isinstance(n, dict):
                    continue
                nk = str(n.get("kind") or "").lower()
                nv = str(n.get("norm") or n.get("verbatim") or "").strip().lower()
                if len(nv) < 3:
                    continue
                if nk == "lostart":
                    lostart_groups[nv].append(rid_s)
                elif nk in ("jdp", "jdp_database"):
                    jdp_groups[nv].append(rid_s)

        # 1c. Same-institution normalized accession number links (unifies museum <-> *_open silos!)
        with conn.cursor(name="ont_acc_cur") as cur:
            cur.itersize = 25_000
            cur.execute(
                """
                SELECT id, kind, source->>'name', source->>'ref', body->'fields'
                FROM verso_serve.records
                WHERE kind IN ('museum', 'museum_open', 'aic_open', 'cleveland_open', 'smk_open', 'rijksmuseum_lido', 'met_open')
                """
            )
            for rid, kind, src_name, src_ref, flds in cur:
                org = _canonical_holding_org(str(kind), str(src_name or ""))
                if not org:
                    continue
                acc = str(src_ref or "").strip()
                if not acc and flds:
                    for f in flds:
                        if isinstance(f, dict) and f.get("label") in ("Accession number", "Inventory number"):
                            acc = str(f.get("value") or "").strip()
                            break
                acc_norm = re.sub(r"\s+", "", acc).lower()
                if len(acc_norm) >= 3 and acc_norm not in ("unknown", "none", "n/a", "000"):
                    acc_groups[f"{org[0]}|{acc_norm}"].append(str(rid))

        # 1d. AGORHA Documented associate -> Person <-> Person (associated_with)
        assoc_cnt = 0
        for rid, title, flds in conn.execute(
            "SELECT id, title, body->'fields' FROM verso_serve.records WHERE kind IN ('agorha_rama', 'agorha_asian_art')"
        ).fetchall():
            assocs = [str(f.get("value") or "").strip() for f in (flds or []) if isinstance(f, dict) and f.get("label") == "Documented associate"]
            p_nids = [p for p in (_resolve_or_mint_person(a) for a in assocs[:6]) if p]
            for i in range(len(p_nids)):
                for j in range(i + 1, len(p_nids)):
                    if p_nids[i] != p_nids[j]:
                        a_nid, b_nid = sorted((p_nids[i], p_nids[j]))
                        edges.append(
                            EdgeFact(
                                src=a_nid, dst=b_nid, edge_type="associated_with",
                                attrs={"source_record": str(rid)},
                                source_record_id={"assoc": f"{a_nid}|{b_nid}|{rid}"},
                                source_revision={"v": "1"},
                            )
                        )
                        assoc_cnt += 1

        # 1e. Sample high-signal named sellers from sale_lot_early (1900+ or matching known actors/dealers!)
        seller_claims = 0
        with conn.cursor(name="ont_seller_cur") as cur:
            cur.itersize = 25_000
            cur.execute(
                """
                SELECT id, title, body->>'unit', body->'fields'
                FROM verso_serve.records
                WHERE kind = 'sale_lot_early'
                """
            )
            for rid, title, unit_val, flds in cur:
                fmap = {str(f.get("label") or ""): str(f.get("value") or "").strip() for f in (flds or []) if isinstance(f, dict)}
                seller = fmap.get("Seller as stated") or ""
                if not seller or len(seller) < 3:
                    continue
                snk = _norm_key(seller)
                # Link sellers who match an existing canonical Person/Org (high-precision bridge across collections/dealers!)
                s_nid = person_by_norm.get(snk) or org_by_norm.get(snk)
                if not s_nid:
                    continue
                rid_s = str(rid)
                sale_date = fmap.get("Sale date") or ""
                yr = sale_date[:4] if sale_date[:4].isdigit() else ""
                ecid = f"gseller:{_sha16(f'{rid_s}|{seller}')}"
                cnid = f"evclaim:{ecid}"
                excerpt = f"Getty Sales lot {rid_s}: Seller stated as {seller}" + (f" ({sale_date})" if sale_date else "")
                nodes[cnid] = NodeFact(
                    node_id=cnid, subtype="event_claim",
                    attrs={
                        "event_id": ecid, "evidence_id": f"ev:{ecid}", "record_id": rid_s,
                        "source_family": "sale_lot_early", "locator": rid_s,
                        "reading": excerpt[:400], "reading_sha256": _sha16(excerpt),
                        "public_excerpt": excerpt[:300], "graph_public": "true",
                        "event_kind": "consignment", "stance": "stated", "duress": "unstated",
                        "attributed_to": "Getty Provenance Index, Sales Catalogs",
                        "date_words": sale_date[:30], "y0": yr, "y1": yr,
                        "source_order": "0", "subject_key": "primary",
                        "subject_description": str(title or rid_s)[:300], "unit": "object",
                    },
                    source_record_id={"event_id": ecid}, source_revision={"v": "1"},
                )
                edges.append(EdgeFact(src=cnid, dst=f"provrec:{rid_s}", edge_type="claim_documented_in", attrs={"source_family": "sale_lot_early"}, source_record_id={"cd": ecid}, source_revision={"v": "1"}))
                edges.append(EdgeFact(src=s_nid, dst=cnid, edge_type="actor_participates_in", attrs={"role": "seller", "written": seller[:160]}, source_record_id={"ap": ecid}, source_revision={"v": "1"}))
                sale_nid = unit_to_sale_nid.get(str(unit_val or "").strip())
                if sale_nid:
                    edges.append(EdgeFact(src=cnid, dst=sale_nid, edge_type="claim_in_sale", attrs={}, source_record_id={"cis": ecid}, source_revision={"v": "1"}))
                seller_claims += 1

        c_goupil = _emit_group_links(goupil_groups, "same_goupil_object", "goupil_object_id")
        c_lostart = _emit_group_links(lostart_groups, "same_lostart_id", "lostart_id")
        c_jdp = _emit_group_links(jdp_groups, "same_jdp_number", "jdp_number")
        c_acc = _emit_group_links(acc_groups, "same_accession_number", "accession_number")

    print(
        f"[pass6:links_claims] nodes={len(nodes):,}, same_goupil={c_goupil:,}, same_lostart={c_lostart:,}, "
        f"same_jdp={c_jdp:,}, same_accession={c_acc:,}, goupil_claims={goupil_claims:,}, "
        f"matched_seller_claims={seller_claims:,}, agorha_assoc={assoc_cnt:,}",
        flush=True,
    )
    return list(nodes.values()), edges


# ---------------------------------------------------------------------------
# Main Orchestrator
# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dsn", default=os.environ.get("VERSO_PG_DSN", ""))
    ap.add_argument("--branch", default="default")
    ap.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--publish", action="store_true")
    args = ap.parse_args()
    if not args.dsn:
        raise SystemExit("--dsn or VERSO_PG_DSN is required.")

    t0 = time.monotonic()
    cat_ver = _active_catalog_version_id(args.dsn)
    print(f"Active Akmon catalog_version_id={cat_ver}", flush=True)

    # Pass 0: Unify provenance_event_claim -> event_claim
    fix_event_claim_subtype_drift(args.dsn, dry_run=args.dry_run)

    store = ChronosGraphStore.connect(args.dsn, backend="interval", ensure_schema=True)
    store._catalog_version_id = cat_ver
    summary: dict[str, Any] = {}
    try:
        # Pass 1: Places hierarchy, AAT seed, LegalFramework jurisdictions
        p1_nodes, p1_edges, place_by_norm = build_pass1_facts(args.dsn)
        summary["pass1_nodes"] = _apply_facts(store, p1_nodes, source="system:verso_ontology_v2", label="p1_nodes", branch=args.branch, batch_size=args.batch_size, dry_run=args.dry_run)
        summary["pass1_edges"] = _apply_facts(store, p1_edges, source="system:verso_ontology_v2", label="p1_edges", branch=args.branch, batch_size=args.batch_size, dry_run=args.dry_run)

        # Pass 2: Clean Person & Organization + 100% AuthorityEntity wiring + clean EventClaim participation
        p2_nodes, p2_edges, person_by_norm, person_by_ulan, _actor_to_clean, org_by_norm = build_pass2_agents(args.dsn, place_by_norm)
        summary["pass2_nodes"] = _apply_facts(store, p2_nodes, source="system:verso_ontology_v2", label="p2_agents", branch=args.branch, batch_size=args.batch_size, dry_run=args.dry_run)
        summary["pass2_edges"] = _apply_facts(store, p2_edges, source="system:verso_ontology_v2", label="p2_agent_edges", branch=args.branch, batch_size=args.batch_size, dry_run=args.dry_run)
        del p2_nodes, p2_edges

        # Pass 3: SaleEvent, ArchivalUnit, held_by, lot_in_sale, record_in_unit
        p3_nodes, p3_edges, unit_to_sale_nid = build_pass3_structure(args.dsn, place_by_norm, org_by_norm)
        summary["pass3_nodes"] = _apply_facts(store, p3_nodes, source="system:verso_ontology_v2", label="p3_structure_nodes", branch=args.branch, batch_size=args.batch_size, dry_run=args.dry_run)
        summary["pass3_edges"] = _apply_facts(store, p3_edges, source="system:verso_ontology_v2", label="p3_structure_edges", branch=args.branch, batch_size=args.batch_size, dry_run=args.dry_run)
        del p3_nodes, p3_edges

        # Pass 4: Collections & LegalFramework citations
        p4_nodes, p4_edges = build_pass4_collections_and_law(args.dsn, person_by_norm)
        summary["pass4_nodes"] = _apply_facts(store, p4_nodes, source="system:verso_ontology_v2", label="p4_collections", branch=args.branch, batch_size=args.batch_size, dry_run=args.dry_run)
        summary["pass4_edges"] = _apply_facts(store, p4_edges, source="system:verso_ontology_v2", label="p4_coll_law_edges", branch=args.branch, batch_size=args.batch_size, dry_run=args.dry_run)
        del p4_nodes, p4_edges

        # Pass 5: Artist attribution (attributed_to -> Person) + AAT classified_as
        p5_nodes, p5_edges = stream_pass5_artists_and_aat(args.dsn, person_by_norm, person_by_ulan)
        summary["pass5_nodes"] = _apply_facts(store, p5_nodes, source="system:verso_ontology_v2", label="p5_artist_persons", branch=args.branch, batch_size=args.batch_size, dry_run=args.dry_run)
        summary["pass5_edges"] = _apply_facts(store, p5_edges, source="system:verso_ontology_v2", label="p5_artist_aat_edges", branch=args.branch, batch_size=args.batch_size, dry_run=args.dry_run)
        del p5_nodes, p5_edges

        # Pass 6: Cross-record exact links + Goupil & Getty Seller EventClaims + AGORHA associates
        p6_nodes, p6_edges = build_pass6_links_and_claims(args.dsn, person_by_norm, org_by_norm, place_by_norm, unit_to_sale_nid)
        summary["pass6_nodes"] = _apply_facts(store, p6_nodes, source="system:verso_ontology_v2", label="p6_claim_nodes", branch=args.branch, batch_size=args.batch_size, dry_run=args.dry_run)
        summary["pass6_edges"] = _apply_facts(store, p6_edges, source="system:verso_ontology_v2", label="p6_links_claim_edges", branch=args.branch, batch_size=args.batch_size, dry_run=args.dry_run)
        del p6_nodes, p6_edges

        if args.publish and not args.dry_run:
            gen_id = store.checkpoint_generation(
                deployment_name="provenance",
                branch=args.branch,
                catalog_version_id=cat_ver,
                status="published",
                metadata={"source": "materialize_ontology_graph", "summary": summary},
            )
            with psycopg.connect(args.dsn) as mconn:
                ov = materialize_effective_attributes_for_generation(mconn, generation_id=gen_id)
                summary["overlay_materialization"] = ov
                ntbl, etbl = _chronos_tables(mconn)
                node_cnt = int(mconn.execute(f"SELECT count(*) FROM public.{ntbl} WHERE NOT deleted").fetchone()[0])
                edge_cnt = int(mconn.execute(f"SELECT count(*) FROM public.{etbl} WHERE NOT deleted").fetchone()[0])
                for mk, mv in (
                    ("akmon_store", "chronos"),
                    ("akmon_generation_id", str(gen_id)),
                    ("akmon_nodes", str(node_cnt)),
                    ("akmon_edges", str(edge_cnt)),
                ):
                    mconn.execute(
                        """
                        INSERT INTO verso_serve.meta (key, value) VALUES (%s, %s)
                        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
                        """,
                        (mk, mv),
                    )
                mconn.commit()
            summary["published_generation_id"] = gen_id
            summary["live_nodes"] = node_cnt
            summary["live_edges"] = edge_cnt
            print(
                f"PUBLISHED Akmon generation {gen_id}: "
                f"{node_cnt:,} nodes, {edge_cnt:,} edges (ratio={edge_cnt/max(node_cnt,1):.2f} edges/node) "
                f"in {time.monotonic()-t0:.1f}s",
                flush=True,
            )
    finally:
        store.close()
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
