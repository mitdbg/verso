"""Global Authority IDs (Getty ULAN/TGN/AAT & DNB GND) and Legal Frameworks service.

Serves curated official legal instruments (Washington Principles 1998, Terezín Declaration
2009, Best Practices 2024, Dutch RC Procedure, German Advisory Commission 2003–2025, and
German Arbitration Tribunal effective 1 Dec 2025) and reconciled authority identifiers
(Getty ULAN/TGN/AAT, DNB GND, Wikidata) from PostgreSQL (``verso_serve``) with clean
offline YAML fallback for local/demo mode.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Mapping

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
LEGAL_CORPUS_YAML = REPO_ROOT / "deployment" / "provenance" / "reference" / "legal_corpus.yaml"
AUTHORITY_SEED_YAML = REPO_ROOT / "deployment" / "provenance" / "reference" / "authority_seed.yaml"

_CACHED_LEGAL: list[dict[str, Any]] | None = None
_CACHED_AUTH: list[dict[str, Any]] | None = None

EFFECT_LABELS: dict[str, str] = {
    "non_binding_principles": "Non-binding international principles",
    "advisory_recommendation": "Non-binding advisory recommendations",
    "binding_opinion_by_agreement": "Advisory (state) / Binding by agreement (non-state)",
    "binding_arbitral_award": "Legally binding arbitral awards",
}

AAT_CLASS_MAP: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("painting", "300033618", re.compile(r"\b(?:painting|paintings|oil\s+on|tempera|gemälde|tableau|canvas|panel)\b", re.I)),
    ("drawing", "300033973", re.compile(r"\b(?:drawing|drawings|watercolor|watercolour|pastel|gouache|zeichnung|aquarell|dessin|print|engraving|etching|woodcut)\b", re.I)),
    ("sculpture", "300047090", re.compile(r"\b(?:sculpture|plastik|skulptur|statue|bust|bronze|marble|terracotta|terrakotta)\b", re.I)),
    ("furniture", "300037680", re.compile(r"\b(?:furniture|möbel|mobilier|cabinet|commode|chair|table|armchair|secretaire|desk|wardrobe)\b", re.I)),
    ("books", "300028051", re.compile(r"\b(?:book|books|buch|bücher|livre|livres|library|manuscript|folio|incunabul)\b", re.I)),
    ("decorative_arts", "300054168", re.compile(r"\b(?:decorative\s+arts|porcelain|porzellan|silver|ceramic|tapestry|teppich|kunstgewerbe|vase|clock|jewelry|jewellery|objet\s+d'art)\b", re.I)),
)
_MIXED_LOT_RE = re.compile(r"\b(?:mixed\s+lot|konvolut|crate|kiste|various\s+objects|household\s+goods|diverse)\b", re.I)


def normalize_label(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", " ", plain).strip()


def classify_object_type(text: str) -> dict[str, Any]:
    """Classify a verbatim archival object/medium string into MOSAIC Q3 taxonomy + Getty AAT ID.

    Preserves ``mixed_lot`` and ``unknown`` explicitly rather than forcing everything to painting.
    """
    raw = (text or "").strip()
    if not raw or raw.lower() in ("unknown", "unbekannt", "illegible", "?", "-"):
        return {"object_class": "unknown", "aat_id": None, "aat_uri": None, "unit": "unknown"}
    if _MIXED_LOT_RE.search(raw):
        return {"object_class": "mixed_lot", "aat_id": None, "aat_uri": None, "unit": "lot"}
    for cls, aat_id, rx in AAT_CLASS_MAP:
        if rx.search(raw):
            return {
                "object_class": cls,
                "aat_id": aat_id,
                "aat_uri": f"http://vocab.getty.edu/aat/{aat_id}",
                "unit": "object",
            }
    return {"object_class": "unknown", "aat_id": None, "aat_uri": None, "unit": "unknown"}


def load_legal_corpus_yaml() -> list[dict[str, Any]]:
    global _CACHED_LEGAL
    if _CACHED_LEGAL is None:
        raw = yaml.safe_load(LEGAL_CORPUS_YAML.read_text(encoding="utf-8")) or {}
        docs = raw.get("documents") or []
        out = []
        for d in docs:
            copy_d = dict(d)
            copy_d["content_sha256"] = hashlib.sha256(
                json.dumps(copy_d, sort_keys=True, ensure_ascii=False).encode("utf-8")
            ).hexdigest()
            copy_d["legal_effect_label"] = EFFECT_LABELS.get(copy_d.get("legal_effect", ""), copy_d.get("legal_effect", ""))
            out.append(copy_d)
        _CACHED_LEGAL = out
    return _CACHED_LEGAL


def load_authority_seed_yaml() -> list[dict[str, Any]]:
    global _CACHED_AUTH
    if _CACHED_AUTH is None:
        raw = yaml.safe_load(AUTHORITY_SEED_YAML.read_text(encoding="utf-8")) or {}
        _CACHED_AUTH = list(raw.get("authorities") or [])
    return _CACHED_AUTH


def seed_legal_and_authorities_pg(pg: Any) -> dict[str, int]:
    """Idempotently load curated legal corpus and Getty/GND authorities into PostgreSQL ``verso_serve``."""
    counts = {"legal_documents": 0, "legal_passages": 0, "authorities": 0, "authority_links": 0}

    # 1. Legal documents & passages
    for doc in load_legal_corpus_yaml():
        pg.execute(
            """
            INSERT INTO verso_serve.legal_documents (
                id, instrument_key, edition, language, title, issuer, jurisdiction,
                document_kind, legal_effect, published_on, effective_from, effective_to,
                source_uri, content_sha256, rights, supersedes_id
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (id) DO UPDATE SET
                title = EXCLUDED.title, issuer = EXCLUDED.issuer, jurisdiction = EXCLUDED.jurisdiction,
                legal_effect = EXCLUDED.legal_effect, effective_to = EXCLUDED.effective_to,
                content_sha256 = EXCLUDED.content_sha256, supersedes_id = EXCLUDED.supersedes_id
            """,
            (
                doc["id"], doc["instrument_key"], doc["edition"], doc.get("language", "en"),
                doc["title"], doc["issuer"], doc["jurisdiction"], doc["document_kind"],
                doc["legal_effect"], doc["published_on"], doc.get("effective_from"),
                doc.get("effective_to"), doc["source_uri"], doc["content_sha256"],
                doc.get("rights", ""), doc.get("supersedes_id"),
            ),
        )
        counts["legal_documents"] += 1
        for p in doc.get("passages") or []:
            search_txt = f"{doc['title']} {p['section_label']} {p['heading']} {p['text']}"
            pg.execute(
                """
                INSERT INTO verso_serve.legal_passages (document_id, anchor, section_label, heading, text, search_vec)
                VALUES (%s, %s, %s, %s, %s, to_tsvector('simple', %s))
                ON CONFLICT (document_id, anchor) DO UPDATE SET
                    section_label = EXCLUDED.section_label, heading = EXCLUDED.heading,
                    text = EXCLUDED.text, search_vec = EXCLUDED.search_vec
                """,
                (doc["id"], p["anchor"], p["section_label"], p["heading"], p["text"], search_txt),
            )
            counts["legal_passages"] += 1

    # 2. Authorities & labels
    qid_to_auths: dict[str, list[dict[str, Any]]] = {}
    label_to_auths: dict[str, list[dict[str, Any]]] = {}
    for a in load_authority_seed_yaml():
        pg.execute(
            """
            INSERT INTO verso_serve.authorities (
                scheme, external_id, entity_class, preferred_label, canonical_uri, release_id, source_uri, rights
            )
            VALUES (%s, %s, %s, %s, %s, 'verso-seed-2026', %s, %s)
            ON CONFLICT (scheme, external_id) DO UPDATE SET
                preferred_label = EXCLUDED.preferred_label, canonical_uri = EXCLUDED.canonical_uri,
                rights = EXCLUDED.rights
            """,
            (
                a["scheme"], str(a["external_id"]), a["entity_class"], a["preferred_label"],
                a["canonical_uri"], a["canonical_uri"], a.get("rights", ""),
            ),
        )
        counts["authorities"] += 1
        if a.get("wikidata_qid"):
            qid_to_auths.setdefault(str(a["wikidata_qid"]).upper(), []).append(a)
        for lbl in [a["preferred_label"]] + list(a.get("labels") or []):
            norm = normalize_label(lbl)
            if not norm:
                continue
            pg.execute(
                """
                INSERT INTO verso_serve.authority_labels (scheme, external_id, language, label, normalized_label, label_kind)
                VALUES (%s, %s, 'en', %s, %s, %s)
                ON CONFLICT (scheme, external_id, language, normalized_label) DO NOTHING
                """,
                (a["scheme"], str(a["external_id"]), lbl, norm, "preferred" if lbl == a["preferred_label"] else "alt"),
            )
            label_to_auths.setdefault(norm, []).append(a)

    # 3. Link places via exact Wikidata QID crosswalk (zero bare-name guessing!)
    place_rows = pg.execute("SELECT id, name, qid FROM verso_serve.places WHERE qid <> ''").fetchall()
    for pid, pname, qid in place_rows:
        for a in qid_to_auths.get(str(qid).upper(), []):
            if a["entity_class"] != "place":
                continue
            lid = f"authlink:place:{pid}:{a['scheme']}:{a['external_id']}"
            pg.execute(
                """
                INSERT INTO verso_serve.authority_links (
                    id, scheme, external_id, place_id, basis, evidence_uri, review_state, explanation
                )
                VALUES (%s, %s, %s, %s, 'wikidata_crosswalk', %s, 'verified', %s)
                ON CONFLICT (id) DO NOTHING
                """,
                (
                    lid, a["scheme"], str(a["external_id"]), pid,
                    f"https://www.wikidata.org/wiki/{qid}",
                    f"Verified crosswalk from place Wikidata {qid} ({pname}).",
                ),
            )
            counts["authority_links"] += 1

    # 4. Link actors whose canonical label exactly matches a curated institutional/dealer/artist authority
    # (Private individuals not in authority files remain unlinked — "no authority record".)
    actor_rows = pg.execute("SELECT id, label, entity_kind FROM verso_serve.actors").fetchall()
    for aid, label, ekind in actor_rows:
        norm = normalize_label(label)
        for a in label_to_auths.get(norm, []):
            if a["entity_class"] not in ("person", "organization"):
                continue
            if ekind == "person" and a["entity_class"] != "person":
                continue
            lid = f"authlink:actor:{aid}:{a['scheme']}:{a['external_id']}"
            pg.execute(
                """
                INSERT INTO verso_serve.authority_links (
                    id, scheme, external_id, actor_id, basis, evidence_uri, review_state, explanation
                )
                VALUES (%s, %s, %s, %s, 'curated_reference', %s, 'verified', %s)
                ON CONFLICT (id) DO NOTHING
                """,
                (
                    lid, a["scheme"], str(a["external_id"]), aid,
                    a["canonical_uri"],
                    f"Exact curated authority match for {label} ({a['scheme'].upper()} {a['external_id']}).",
                ),
            )
            counts["authority_links"] += 1

    return counts


def list_frameworks(pool: Any | None = None, *, q: str = "", jurisdiction: str = "") -> dict[str, Any]:
    """Return legal instruments and passages (from Postgres if available, else YAML seed)."""
    ql = q.strip().lower()
    jl = jurisdiction.strip().lower()
    if pool is not None:
        with pool.connection() as conn:
            docs = conn.execute(
                "SELECT * FROM verso_serve.legal_documents ORDER BY published_on ASC, id"
            ).fetchall()
            if docs:
                passages = conn.execute(
                    "SELECT document_id, anchor, section_label, heading, text FROM verso_serve.legal_passages ORDER BY document_id, anchor"
                ).fetchall()
                by_doc: dict[str, list[dict[str, Any]]] = {}
                for p in passages:
                    by_doc.setdefault(p["document_id"], []).append({
                        "anchor": p["anchor"],
                        "section_label": p["section_label"],
                        "heading": p["heading"],
                        "text": p["text"],
                    })
                items = []
                for d in docs:
                    if jl and d["jurisdiction"].lower() != jl:
                        continue
                    dp = by_doc.get(d["id"], [])
                    if ql:
                        dp = [p for p in dp if ql in (p["section_label"] + " " + p["heading"] + " " + p["text"] + " " + d["title"]).lower()]
                        if not dp and ql not in (d["title"] + " " + d["issuer"] + " " + d["jurisdiction"]).lower():
                            continue
                    items.append({
                        **dict(d),
                        "legal_effect_label": EFFECT_LABELS.get(d["legal_effect"], d["legal_effect"]),
                        "passages": dp,
                    })
                return {
                    "total": len(items),
                    "documents": items,
                    "disclaimer": "Legal and procedural reference instruments only. Inclusion in this reference library does not assert that any artwork in Verso falls under a given framework.",
                }

    # YAML fallback (local demo / tests)
    items = []
    for d in load_legal_corpus_yaml():
        if jl and d["jurisdiction"].lower() != jl:
            continue
        dp = list(d.get("passages") or [])
        if ql:
            dp = [p for p in dp if ql in (p["section_label"] + " " + p["heading"] + " " + p["text"] + " " + d["title"]).lower()]
            if not dp and ql not in (d["title"] + " " + d["issuer"] + " " + d["jurisdiction"]).lower():
                continue
        items.append({**d, "passages": dp})
    return {
        "total": len(items),
        "documents": items,
        "disclaimer": "Legal and procedural reference instruments only. Inclusion in this reference library does not assert that any artwork in Verso falls under a given framework.",
    }


def lookup_authorities(
    pool: Any | None = None,
    *,
    q: str = "",
    scheme: str = "",
    entity_class: str = "",
    place_id: str = "",
    actor_id: str = "",
    limit: int = 50,
) -> dict[str, Any]:
    """Query Getty ULAN/TGN/AAT & DNB GND authorities and links."""
    ql = q.strip().lower()
    if pool is not None:
        with pool.connection() as conn:
            if place_id or actor_id:
                col = "al.place_id" if place_id else "al.actor_id"
                val = place_id or actor_id
                rows = conn.execute(
                    f"""
                    SELECT a.scheme, a.external_id, a.entity_class, a.preferred_label, a.canonical_uri,
                           a.rights, al.basis, al.evidence_uri, al.review_state, al.explanation
                    FROM verso_serve.authority_links al
                    JOIN verso_serve.authorities a ON a.scheme = al.scheme AND a.external_id = al.external_id
                    WHERE {col} = %s AND al.review_state = 'verified'
                    ORDER BY a.scheme, a.external_id
                    """,
                    (val,),
                ).fetchall()
                return {
                    "items": [dict(r) for r in rows],
                    "status": "linked" if rows else "no_authority_record",
                }
            clauses: list[str] = []
            params: list[Any] = []
            if scheme:
                clauses.append("a.scheme = %s")
                params.append(scheme.lower())
            if entity_class:
                clauses.append("a.entity_class = %s")
                params.append(entity_class.lower())
            if ql:
                clauses.append(
                    "(a.preferred_label ILIKE %s OR a.external_id ILIKE %s OR EXISTS ("
                    "SELECT 1 FROM verso_serve.authority_labels lbl "
                    "WHERE lbl.scheme = a.scheme AND lbl.external_id = a.external_id AND lbl.label ILIKE %s))"
                )
                params.extend([f"%{q.strip()}%", f"%{q.strip()}%", f"%{q.strip()}%"])
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            rows = conn.execute(
                f"""
                SELECT a.scheme, a.external_id, a.entity_class, a.preferred_label, a.canonical_uri, a.rights,
                       (SELECT count(*) FROM verso_serve.authority_links al WHERE al.scheme = a.scheme AND al.external_id = a.external_id) AS link_count
                FROM verso_serve.authorities a
                {where}
                ORDER BY link_count DESC, a.scheme, a.preferred_label
                LIMIT %s
                """,
                params + [limit],
            ).fetchall()
            if rows:
                return {"items": [dict(r) for r in rows], "total": len(rows)}

    # YAML fallback
    out = []
    for a in load_authority_seed_yaml():
        if scheme and a["scheme"] != scheme.lower():
            continue
        if entity_class and a["entity_class"] != entity_class.lower():
            continue
        hay = " ".join([a["preferred_label"], str(a["external_id"])] + list(a.get("labels") or [])).lower()
        if ql and ql not in hay:
            continue
        out.append({
            "scheme": a["scheme"],
            "external_id": str(a["external_id"]),
            "entity_class": a["entity_class"],
            "preferred_label": a["preferred_label"],
            "canonical_uri": a["canonical_uri"],
            "rights": a.get("rights", ""),
            "link_count": 0,
        })
    return {"items": out[:limit], "total": len(out)}


def match_seed_authorities_for_name(name: str, *, entity_class: str | None = None) -> list[dict[str, Any]]:
    """Exact normalized lookup against curated Getty/GND seed (used in dossier/place badges & L2 benchmark)."""
    norm = normalize_label(name)
    if not norm:
        return []
    hits = []
    for a in load_authority_seed_yaml():
        if entity_class and a["entity_class"] != entity_class:
            continue
        labels_norm = {normalize_label(lbl) for lbl in [a["preferred_label"]] + list(a.get("labels") or [])}
        if norm in labels_norm:
            hits.append({
                "scheme": a["scheme"],
                "external_id": str(a["external_id"]),
                "entity_class": a["entity_class"],
                "preferred_label": a["preferred_label"],
                "canonical_uri": a["canonical_uri"],
                "basis": "curated_reference",
            })
    return hits
