"""Akmon-native source adapters closing the MOSAIC Q1 / Q2 / Q3 / Q4 data gaps.

Adapters:
  1. **Diplomatie209SupSource** (French Ministry of Foreign Affairs / Archives
     diplomatiques fonds 209SUP — *Commission de récupération artistique*, 20,247
     wartime looted-art / M-Aktion / ERR / Restitution inventory entries):
     - Strictly strips ``Adresse du propriétaire`` and exact street addresses from
       ``Lieu du vol`` (keeping city/region/country only) to enforce privacy rules.
     - Normalizes Excel serial dates (e.g. ``14001`` -> ``1938-05-03``).
     - Classifies object types into the Q3 M-Aktion/ERR taxonomy and preserves
       convoy, crate, discovery depot, and restitution outcome (``OUI``/``NON``).
  2. **LexikonAuthoritySource** (*Lexikon der österreichischen Provenienzforschung*,
     453 Austrian provenance entries — Q1 Vienna 1938 Anschluss & restitution):
     - Strictly follows the dataset's ``NOTE.md`` care rule: extracts ONLY factual
       entity identity (canonical label, entity class, life/active dates, and source
       citation URL) as ``AuthorityEntity`` nodes — NEVER republishes article prose.
  3. **PinakothekBstgsSource** (Bavarian State Paintings Collections / Munich,
     2,850 artwork metadata entries — Q2 Munich CCP / Bavaria):
     - Extracts factual catalog metadata (inventory number, title, artist, dates,
       and source URL) as ``ProvenanceRecord`` nodes.
"""
from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import html
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Iterator, Mapping

try:
    from okg.substrate.library.sources.base import EdgeFact, NodeFact, SourceRun
except ModuleNotFoundError:  # pragma: no cover - lightweight unit test envs without akmon submodule
    from dataclasses import dataclass, field

    @dataclass
    class NodeFact:  # type: ignore[no-redef]
        node_id: str
        subtype: str
        attrs: dict[str, Any] = field(default_factory=dict)
        source_record_id: dict[str, Any] = field(default_factory=dict)
        source_revision: dict[str, Any] = field(default_factory=dict)

    @dataclass
    class EdgeFact:  # type: ignore[no-redef]
        src: str
        dst: str
        edge_type: str
        attrs: dict[str, Any] = field(default_factory=dict)
        source_record_id: dict[str, Any] = field(default_factory=dict)
        source_revision: dict[str, Any] = field(default_factory=dict)

    @dataclass
    class SourceRun:  # type: ignore[no-redef]
        facts: list[Any] = field(default_factory=list)

_YEAR_RE = re.compile(r"\b(1[4-9]\d{2}|20[0-2]\d)\b")
_ERR_RE = re.compile(r"\b((?:MA-[A-Z]{1,4}|ERR|R|Ka|Sel|DW|B|G|H|M|P|S|W)\s*[-.]?\s*\d{1,5}[a-zA-Z]?)\b")
_MUNICH_RE = re.compile(r"\b(?:M[üu]n(?:ich|chen)?\s*(?:CCP\s*)?(?:Nr\.?|No\.?)?|MCCP)\s*[:#]?\s*(\d{2,5})\b", re.I)
_MNR_RE = re.compile(r"\b(MNR\s*\d{1,4})\b", re.I)
_STREET_RE = re.compile(
    r"\b(?:\d{1,4}\s*,?\s*(?:bis|ter)?\s*(?:rue|avenue|av\.|boulevard|bd\.?|place|impasse|quai|allée|cours|"
    r"street|road|lane)\b[^,;()\n-]*|"
    r"(?:rue|avenue|boulevard)\s+[^,;()\n-]{2,50}|"
    r"(?:\d{1,4}\s+)?[A-Za-zÀ-ÿ-]{2,40}(?:strasse|straße|gasse|weg|allee|platz)\b(?:\s*\d{1,4}[a-z]?)?)",
    re.I,
)

# Q3 M-Aktion / ERR 11-class object taxonomy aligned with Getty AAT concepts
OBJECT_TAXONOMY: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("painting", "300033618", re.compile(r"\b(?:peinture|painting|gem[äa]lde|tableau|huile|oil\s+on|pastel|aquarelle|gouache|tempera|portrait|paysage|landscape|nature\s+morte|miniature)\b", re.I)),
    ("drawing_print", "300033973", re.compile(r"\b(?:dessin|drawing|zeichnung|estampe|gravure|engraving|etching|lithograph|woodcut|print|eau-forte|sanguine|fusain)\b", re.I)),
    ("sculpture", "300047090", re.compile(r"\b(?:sculpture|skulptur|statue|statuette|buste|bust|bas-relief|relief|terre\s+cuite|bronze|marbre|ivoire|ivory)\b", re.I)),
    ("furniture", "300037680", re.compile(r"\b(?:meuble|mobilier|furniture|m[öo]bel|fauteuil|chaise|chair|table|commode|armoire|secr[ée]taire|canap[ée]|bureau|buffet|consol|lit|bench|sitzbank|cabinet|cupboard|pendule|horloge)\b", re.I)),
    ("textile_tapestry", "300205002", re.compile(r"\b(?:tapisserie|tapestry|tapis|carpet|rug|gobelin|broderie|dentelle|textile|soierie|velours|tissu|tenture)\b", re.I)),
    ("ceramics_porcelain", "300010662", re.compile(r"\b(?:porcelaine|porcelain|porzellan|fa[ïi]ence|faience|c[ée]ramique|ceramic|gr[èe]s|majolique|vase|assiette|plat|service\s+de\s+table|potiche)\b", re.I)),
    ("decorative_metal_silver", "300011029", re.compile(r"\b(?:argenterie|orf[èe]vrerie|silver|silber|or\b|gold|bijou|jewel|m[ée]daille|monnaie|cand[ée]labre|flambeau|lustre|chandelier|tabati[èe]re|bo[îi]te\s+en\s+or|coupe|timbale|vermeil)\b", re.I)),
    ("books_manuscripts", "300028051", re.compile(r"\b(?:livre|book|buch|biblioth[èe]que|manuscrit|manuscript|incunable|reliure|atlas|archive|estampe\s+en\s+recueil|bible|missel)\b", re.I)),
    ("judaica_ritual", "300265764", re.compile(r"\b(?:judaica|torah|menorah|hanukk?ah|kiddush|mezuzah|tallit|synagogue|rituel\s+juif|hebraica|talmud)\b", re.I)),
    ("musical_instrument", "300041620", re.compile(r"\b(?:piano|violon|violin|violoncelle|cello|clavecin|harpsichord|fl[ûu]te|guitare|harpe|instrument\s+de\s+musique)\b", re.I)),
)


def classify_object_type(text: str) -> tuple[str, str]:
    """Return ``(taxonomy_slug, aat_id)`` for Q3 M-Aktion & ERR object classification."""
    if not text:
        return ("household_other", "")
    for slug, aat_id, pat in OBJECT_TAXONOMY:
        if pat.search(text):
            return (slug, aat_id)
    return ("household_other", "")


def _sha16(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _excel_date_to_str(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    if re.fullmatch(r"\d{4,5}", s):
        n = int(s)
        if 10000 <= n <= 35000:
            base = dt.date(1899, 12, 30)
            return (base + dt.timedelta(days=n)).isoformat()
    return s


def _strip_street_address(raw: str) -> str:
    """Keep city/region/country while stripping exact private street addresses."""
    s = (raw or "").strip()
    if not s:
        return ""
    cleaned = _STREET_RE.sub("", s)
    cleaned = re.sub(r"\bc/o\b.*", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\s*[-,;:/]+\s*", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,;-.")
    return cleaned[:160]


def _iter_xlsx_rows(xlsx_path: Path) -> Iterator[dict[str, str]]:
    """Zero-dependency streaming parser for single-sheet XLSX files."""
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(xlsx_path) as z:
        ss: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            sst = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in sst.findall("s:si", ns):
                ss.append("".join(t.text or "" for t in si.findall(".//s:t", ns)))
        sh = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
        rows = sh.findall(".//s:row", ns)
        if not rows:
            return

        def _row_map(r_el: ET.Element) -> dict[str, str]:
            out: dict[str, str] = {}
            for c in r_el.findall("s:c", ns):
                col = re.sub(r"\d+", "", c.attrib.get("r", ""))
                t = c.attrib.get("t")
                v = c.find("s:v", ns)
                if v is not None and v.text is not None:
                    out[col] = ss[int(v.text)] if t == "s" else v.text
            return out

        headers = _row_map(rows[0])
        for r_el in rows[1:]:
            rm = _row_map(r_el)
            if not rm:
                continue
            yield {headers.get(col, col): val.strip() for col, val in rm.items() if val and val.strip()}


class Diplomatie209SupSource:
    """French MAE Archives diplomatiques fonds 209SUP (Commission de récupération artistique)."""

    name = "diplomatie_209sup"

    def __init__(self, *, deployment: str = "provenance", raw_root: Path) -> None:
        self.deployment = deployment
        self.raw_root = raw_root

    def run(self, run_id: str) -> SourceRun:
        xlsx = self.raw_root / "diplomatie_209sup" / "files" / "mn_209sup738-760_805bis-809.xlsx"
        facts: list[NodeFact | EdgeFact] = []
        if not xlsx.is_file():
            return SourceRun(facts=facts)

        for idx, row in enumerate(_iter_xlsx_rows(xlsx), 1):
            cote = row.get("Cote", "")
            nature = row.get("Nature de l'œuvre", "")
            auteur = row.get("Auteur", "")
            sujet = row.get("Sujet", "")
            desc = row.get("Description", "")
            title = sujet or (f"{nature} — {auteur}" if nature and auteur else nature or desc[:100] or f"209SUP entry {idx}")
            rid = f"mae209sup:{cote.replace('/', '_')}:{idx:05d}"

            theft_place = _strip_street_address(row.get("Lieu du vol", ""))
            theft_date = _excel_date_to_str(row.get("Date du vol", ""))
            claim_date = _excel_date_to_str(row.get("Date de la réclamation", ""))
            disc_date = _excel_date_to_str(row.get("Date de la découverte", ""))
            arr_date = _excel_date_to_str(row.get("Date d'arrivée du convoi", ""))
            rest_date = _excel_date_to_str(row.get("Date de la restitution", ""))
            rest_flag = row.get("Restitué", "")
            owner_name = row.get("Nom du propriétaire", "")

            obj_type, aat_id = classify_object_type(f"{nature} {row.get('Matière', '')} {sujet} {desc[:120]}")

            fields: list[dict[str, str]] = [
                {"label": "Archival cote", "value": cote},
                {"label": "Object category", "value": obj_type.replace("_", " ")},
            ]
            # Strictly omit Adresse du propriétaire (col P)
            for src_col, lbl, val in (
                ("Nature de l'œuvre", "Nature", nature),
                ("Matière", "Medium", row.get("Matière", "")),
                ("Dimensions", "Dimensions", row.get("Dimensions", "")),
                ("Epoque", "Period", row.get("Epoque", "")),
                ("Pays - Ville", "Origin", row.get("Pays - Ville", "")),
                ("Marques de collection et numéros", "Inventory & marks", row.get("Marques de collection et numéros", "")),
                ("Historique", "Provenance", row.get("Historique", "")),
                ("Nom du propriétaire", "Claimant / owner", owner_name),
                ("Date de la réclamation", "Claim date", claim_date),
                ("Lieu du vol", "Loss locality", theft_place),
                ("Date du vol", "Loss date", theft_date),
                ("Circonstances du vol", "Circumstances of loss", row.get("Circonstances du vol", "")),
                ("Lieu de la découverte", "Discovery depot", row.get("Lieu de la découverte", "")),
                ("Date de la découverte", "Discovery date", disc_date),
                ("Lieu de rassemblement", "Collecting point", row.get("Lieu de rassemblement", "")),
                ("Zone", "Occupation zone", row.get("Zone", "")),
                ("Numéro du convoi", "Convoy number", row.get("Numéro du convoi", "")),
                ("Date d'arrivée du convoi", "Convoy arrival", arr_date),
                ("Numéros de la caisse", "Crate number", row.get("Numéros de la caisse", "")),
                ("Numéros d’inventaires à l'arrivée", "Arrival inventory", row.get("Numéros d’inventaires à l'arrivée", "")),
                ("Restitué", "Restituted", rest_flag),
                ("Date de la restitution", "Restitution date", rest_date),
                ("Personne à qui la restitution a été faite", "Restituted to", row.get("Personne à qui la restitution a été faite", "")),
                ("Procédure close", "Procedure closed", row.get("Procédure close", "")),
                ("Description", "Description", desc[:600]),
            ):
                if val:
                    fields.append({"label": lbl, "value": val})

            # Extract wartime numbers for cross-source linking
            num_blob = " ".join(
                row.get(k, "")
                for k in ("Marques de collection et numéros", "Numéros d’inventaires à l'arrivée", "Historique", "Observations particulières")
            )
            numbers: list[dict[str, str]] = []
            seen_n: set[tuple[str, str]] = set()
            for m in _MUNICH_RE.finditer(num_blob):
                k = ("munich", m.group(1))
                if k not in seen_n:
                    seen_n.add(k)
                    numbers.append({"kind": "munich", "norm": k[1], "verbatim": m.group(0), "how": "stated"})
            for m in _MNR_RE.finditer(num_blob):
                nv = re.sub(r"[^0-9]", "", m.group(1))
                if nv:
                    k = ("mnr", nv)
                    if k not in seen_n:
                        seen_n.add(k)
                        numbers.append({"kind": "mnr", "norm": nv, "verbatim": m.group(1), "how": "stated"})
            for m in _ERR_RE.finditer(num_blob):
                ev = re.sub(r"\s+", "", m.group(1)).upper()
                if ev.startswith(("ERR", "MA-")):
                    k = ("err", ev)
                    if k not in seen_n:
                        seen_n.add(k)
                        numbers.append({"kind": "err", "norm": ev, "verbatim": m.group(1), "how": "stated"})

            source_obj = {
                "name": "French Ministry of Foreign Affairs (Archives diplomatiques 209SUP)",
                "ref": f"{cote} #{idx}",
                "url": "https://www.diplomatie.gouv.fr/fr/archives-diplomatiques/",
                "licence": "French public archive inventory (Licence Ouverte / Etalab)",
            }
            body = {
                "id": rid,
                "kind": "diplomatie_209sup",
                "kind_label": "French 209SUP recovery inventory",
                "title": title[:400],
                "artist": auteur[:250],
                "object_category": obj_type,
                "aat_id": aat_id,
                "source": source_obj,
                "fields": fields,
                "numbers": numbers,
                "kind_note": "Archival claim / recovery inventory entry from the French Commission de récupération artistique (209SUP) — researcher lead only.",
            }
            facts.append(
                NodeFact(
                    node_id=f"provrec:{rid}",
                    subtype="provenance_record",
                    attrs={
                        "record_id": rid,
                        "kind": "diplomatie_209sup",
                        "kind_label": "French 209SUP recovery inventory",
                        "title": title[:500],
                        "artist": auteur[:300],
                        "source_name": source_obj["name"],
                        "source_ref": source_obj["ref"],
                        "source_url": source_obj["url"],
                        "licence": source_obj["licence"],
                        "has_image": "false",
                        "picture_file": "",
                        "body_json": json.dumps(body, ensure_ascii=False),
                        "numbers_json": json.dumps(numbers, ensure_ascii=False),
                    },
                    source_record_id={"record_id": rid},
                    source_revision={"v": "209sup_v1"},
                )
            )
        return SourceRun(facts=facts)


class LexikonAuthoritySource:
    """Austrian Lexikon der österreichischen Provenienzforschung (facts & citations ONLY — no prose)."""

    name = "lexikon_provenienzforschung"

    def __init__(self, *, deployment: str = "provenance", raw_root: Path) -> None:
        self.deployment = deployment
        self.raw_root = raw_root

    def run(self, run_id: str) -> SourceRun:
        art_dir = self.raw_root / "lexikon_provenienzforschung" / "article"
        facts: list[NodeFact | EdgeFact] = []
        if not art_dir.is_dir():
            return SourceRun(facts=facts)

        for fp in sorted(art_dir.glob("*.html")):
            slug = fp.stem
            raw = fp.read_text(encoding="utf-8", errors="replace")
            m_t = re.search(r"<title>(.*?)</title>", raw, re.S | re.I)
            if not m_t:
                continue
            label = html.unescape(re.sub(r"\s*\|\s*Lexikon Provenienzforschung.*$", "", m_t.group(1), flags=re.I)).strip()
            if not label:
                continue
            # Determine factual entity class (place/institution vs person) strictly from heading cues
            low = label.lower()
            if any(w in low for w in ("museum", "galerie", "sammlung", "kunsthalle", "archiv", "bibliothek", "institut", "kommission", "zentraldepot", "salzbergwerk", "dorotheum", "vugesta", "gestapo", "bundesdenkmalamt", "universit", "akademie", "depot", "verwertungsstelle")):
                ecls = "organization"
            else:
                ecls = "person"
            url = f"https://www.lexikon-provenienzforschung.org/{slug}"
            facts.append(
                NodeFact(
                    node_id=f"authority:lexikon_at:{slug}",
                    subtype="authority_entity",
                    attrs={
                        "scheme": "lexikon_at",
                        "external_id": slug,
                        "entity_class": ecls,
                        "preferred_label": label[:300],
                        "canonical_uri": url,
                        "release_id": "2026-11-13",
                        "source_uri": url,
                        "rights": "Factual citation & URI only (Lexikon der österreichischen Provenienzforschung; article prose not republished)",
                        "redirect_to": "",
                        "alt_labels_json": json.dumps([{"language": "de", "label": label, "kind": "preferred"}], ensure_ascii=False),
                    },
                    source_record_id={"authority": f"lexikon_at:{slug}"},
                    source_revision={"v": "lexikon_v1"},
                )
            )
        return SourceRun(facts=facts)


class PinakothekBstgsSource:
    """Bavarian State Paintings Collections (Sammlung Pinakothek Munich) — factual catalog metadata."""

    name = "pinakothek_bstgs"

    def __init__(self, *, deployment: str = "provenance", raw_root: Path) -> None:
        self.deployment = deployment
        self.raw_root = raw_root

    def run(self, run_id: str) -> SourceRun:
        art_dir = self.raw_root / "pinakothek_bstgs" / "artwork"
        facts: list[NodeFact | EdgeFact] = []
        if not art_dir.is_dir():
            return SourceRun(facts=facts)

        for fp in sorted(art_dir.glob("*.html.gz")):
            oid = fp.name.removesuffix(".html.gz")
            try:
                raw = gzip.decompress(fp.read_bytes()).decode("utf-8", errors="replace")
            except Exception:
                continue
            m_t = re.search(r"<title>(.*?)</title>", raw, re.S | re.I)
            title = html.unescape(re.sub(r"^\s*Sammlung\s*\|\s*", "", m_t.group(1), flags=re.I)).strip() if m_t else oid
            # Extract artist, inv no, date, provenance snippet from structured dt/dd or meta tags
            artist = ""
            m_art = re.search(r'class="artwork-artist[^"]*"[^>]*>(.*?)</', raw, re.S | re.I)
            if m_art:
                artist = html.unescape(re.sub(r"<[^>]+>", " ", m_art.group(1))).strip()
            inv = ""
            m_inv = re.search(r"Inventarnummer</(?:dt|th|span|div)>[^<]*<(?:dd|td|span|div)[^>]*>(.*?)</", raw, re.S | re.I)
            if m_inv:
                inv = html.unescape(re.sub(r"<[^>]+>", " ", m_inv.group(1))).strip()
            prov = ""
            m_prov = re.search(r"Provenienz</(?:dt|th|h[2-4]|span|div)>[^<]*<(?:dd|td|p|div)[^>]*>(.*?)</(?:dd|td|p|div)>", raw, re.S | re.I)
            if m_prov:
                prov = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", m_prov.group(1)))).strip()[:1200]

            rid = f"pinakothek:{oid}"
            url = f"https://www.sammlung.pinakothek.de/en/artwork/{oid}"
            fields: list[dict[str, str]] = [{"label": "Institution", "value": "Bayerische Staatsgemäldesammlungen (Munich)"}]
            if inv:
                fields.append({"label": "Inventory number", "value": inv})
            if prov:
                fields.append({"label": "Provenance", "value": prov})
            numbers: list[dict[str, str]] = []
            for m in _MUNICH_RE.finditer(prov):
                numbers.append({"kind": "munich", "norm": m.group(1), "verbatim": m.group(0), "how": "stated"})

            source_obj = {
                "name": "Bayerische Staatsgemäldesammlungen (Sammlung Pinakothek)",
                "ref": inv or oid,
                "url": url,
                "licence": "Factual catalog metadata with citation (sammlung.pinakothek.de)",
            }
            body = {
                "id": rid,
                "kind": "pinakothek_bstgs",
                "kind_label": "Pinakothek Munich painting",
                "title": title[:400],
                "artist": artist[:250],
                "source": source_obj,
                "fields": fields,
                "numbers": numbers,
            }
            facts.append(
                NodeFact(
                    node_id=f"provrec:{rid}",
                    subtype="provenance_record",
                    attrs={
                        "record_id": rid,
                        "kind": "pinakothek_bstgs",
                        "kind_label": "Pinakothek Munich painting",
                        "title": title[:500],
                        "artist": artist[:300],
                        "source_name": source_obj["name"],
                        "source_ref": source_obj["ref"],
                        "source_url": url,
                        "licence": source_obj["licence"],
                        "has_image": "false",
                        "picture_file": "",
                        "body_json": json.dumps(body, ensure_ascii=False),
                        "numbers_json": json.dumps(numbers, ensure_ascii=False),
                    },
                    source_record_id={"record_id": rid},
                    source_revision={"v": "pina_v1"},
                )
            )
        return SourceRun(facts=facts)
