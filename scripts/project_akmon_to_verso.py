#!/usr/bin/env python3
"""Canonical Akmon Published Generation -> verso_serve PostgreSQL Materializer.

Treats Akmon (``okg.graph_nodes``, ``okg.graph_edges``, ``okg.generations``) as the
single canonical system of record and materializes Verso's read-only serving tables
(``verso_serve.*``) strictly from an immutable published Akmon generation via
``ChronosGraphStore.checkout_generation(generation_id)``.

Stamps ``verso_serve.meta`` with:
- ``akmon_store = 'chronos'``
- ``akmon_generation_id = <published generation id>``
- ``akmon_nodes = <total nodes in generation>``
- ``akmon_edges = <total edges in generation>``

Usage (run with ``deployment/provenance/.venv/bin/python`` where ``akmon`` is installed)::

    deployment/provenance/.venv/bin/python scripts/project_akmon_to_verso.py \
        --akmon-dsn "$VERSO_PG_DSN" \
        --verso-dsn "$VERSO_PG_DSN" \
        [--generation <gen_id>] [--verify-only]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

import psycopg

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.load_verso_postgres import SCHEMA_SQL, _refresh_config_cache
from services.verso.authorities import normalize_label

FORBIDDEN_ATTR_KEYS = frozenset({"match_score", "persecuted", "private_address", "phone", "telephone"})
SUBTYPE_TO_KIND: dict[str, tuple[str, str]] = {
    "wprov_property_card": ("card", "National Archives card"),
    "wprov_french_notice": ("notice", "French notice"),
    "wprov_museum_painting": ("museum", "Museum painting"),
    "wprov_stated_number": ("wikidata", "Wikidata item"),
    "wprov_ledger_entry": ("ledger", "Dealer ledger entry"),
    "wprov_photo_link": ("photo", "Munich photo"),
    "wprov_commission_ruling": ("commission_ruling", "Commission ruling"),
    "wprov_lostart_report": ("lostart_report", "LostArt.de report"),
    "wprov_loss_entry": ("loss_entry", "French loss entry"),
}
LEAD_SUBTYPES = frozenset({"wprov_commission_ruling", "wprov_lostart_report", "wprov_loss_entry"})
_PHONE_RE = re.compile(r"\b(?:\+?\d[\d\s().-]{7,}\d)\b")


def sanitize_attrs(attrs: dict[str, Any]) -> dict[str, Any]:
    """Strip forbidden keys (match_score, persecuted, private contact details) before public serving."""
    clean: dict[str, Any] = {}
    for k, v in attrs.items():
        if k in FORBIDDEN_ATTR_KEYS or k.startswith("_"):
            continue
        if isinstance(v, str) and k in ("reporter_verbatim", "owner_verbatim"):
            v = _PHONE_RE.sub("[redacted]", v)
        clean[k] = v
    return clean


def project_node_to_verso_record(node_id: str, subtype: str, raw_attrs: dict[str, Any]) -> dict[str, Any] | None:
    """Convert one Akmon typed node into a public-safe verso_serve record dict."""
    if subtype in ("provenance_record", "ProvenanceRecord"):
        a = sanitize_attrs(raw_attrs)
        body = _parse_json(a.get("body_json"), {})
        rid = str(a.get("record_id") or node_id.removeprefix("provrec:"))
        return {
            "id": rid,
            "kind": str(a.get("kind") or body.get("kind") or ""),
            "kind_label": str(a.get("kind_label") or body.get("kind_label") or ""),
            "title": str(a.get("title") or body.get("title") or rid),
            "artist": str(a.get("artist") or body.get("artist") or ""),
            "source": body.get("source") or {"name": str(a.get("source_name") or "")},
            "body": body,
        }
    mapping = SUBTYPE_TO_KIND.get(subtype)
    if mapping is None:
        return None
    kind, kind_label = mapping
    attrs = sanitize_attrs(raw_attrs)
    if subtype == "wprov_property_card" and attrs.get("naid"):
        rid = f"card:{attrs['naid']}"
    elif subtype == "wprov_french_notice" and attrs.get("ref"):
        rid = f"notice:{attrs['ref']}"
    elif subtype == "wprov_museum_painting" and attrs.get("institution") and attrs.get("object_id"):
        rid = f"museum:{attrs['institution']}:{attrs['object_id']}"
    elif subtype == "wprov_stated_number" and attrs.get("qid"):
        rid = f"wikidata:{attrs['qid']}"
    elif subtype == "wprov_commission_ruling" and attrs.get("case_id"):
        rid = f"ruling:{attrs['case_id']}"
    elif subtype == "wprov_lostart_report" and attrs.get("lostart_id"):
        rid = f"lostart:{attrs['lostart_id']}"
    else:
        rid = f"{kind}:{node_id.split(':')[-1]}"
    title = str(attrs.get("title") or attrs.get("title_verbatim") or attrs.get("subject_verbatim") or attrs.get("case_title") or rid).strip()
    artist = str(attrs.get("artist_names") or attrs.get("artist_verbatim") or attrs.get("creator_names") or "").strip()
    fields: list[dict[str, str]] = []
    for k, v in attrs.items():
        if v in (None, "", [], {}):
            continue
        label = k.replace("_verbatim", "").replace("_", " ").strip().capitalize()
        if k == "presumed_owner_ocr":
            label = "Presumed owner (OCR)"
        elif k == "history_ownership_ocr":
            label = "History / ownership (OCR)"
        elif k == "ocr_adapter":
            label = "OCR adapter"
        val_str = ", ".join(str(x) for x in v) if isinstance(v, list) else str(v)
        fields.append({"label": label, "value": val_str})
    source = {
        "name": str(attrs.get("source_name") or attrs.get("institution") or kind_label),
        "ref": str(attrs.get("ref") or attrs.get("naid") or attrs.get("object_id") or attrs.get("lostart_id") or attrs.get("case_id") or rid),
        "url": str(attrs.get("url") or attrs.get("source_url") or ""),
    }
    numbers: list[dict[str, str]] = []
    entity_val = str(attrs.get("entity") or "")
    if ":" in entity_val:
        ek, ev = entity_val.split(":", 1)
        if ek in ("munich", "mnr", "linz", "nk", "err", "wikidata") and ev:
            numbers.append({"kind": ek, "norm": ev.strip(), "verbatim": ev.strip(), "how": "stated"})
    body: dict[str, Any] = {
        "id": rid,
        "kind": kind,
        "kind_label": kind_label,
        "title": title,
        "artist": artist,
        "source": source,
        "fields": fields,
        "numbers": numbers,
    }
    if subtype in LEAD_SUBTYPES:
        body["kind_note"] = "Researcher lead from an official commission or registry — never an automated determination of ownership or wrongdoing."
    return {"id": rid, "kind": kind, "kind_label": kind_label, "title": title, "artist": artist, "source": source, "body": body, "numbers": numbers}


def _parse_json(val: Any, default: Any) -> Any:
    if isinstance(val, (dict, list)):
        return val
    if not val:
        return default
    try:
        return json.loads(val)
    except Exception:
        return default


def _int_or_none(val: Any) -> int | None:
    if val in (None, ""):
        return None
    try:
        return int(val)
    except Exception:
        return None


def _float_or_zero(val: Any) -> float:
    try:
        return float(val)
    except Exception:
        return 0.0


def resolve_published_generation(store: ChronosGraphStore, explicit: str | None = None, *, branch: str = "default") -> str:
    if explicit:
        return explicit
    gens = store.list_generations(deployment_name="provenance", branch=branch, status="published")
    if not gens:
        gens = store.list_generations(deployment_name=None, branch=branch, status="published")
    if not gens:
        raise RuntimeError("No published Akmon generation found. Run akmon_kb_store.py --publish first.")
    latest = gens[-1]
    return str(getattr(latest, "generation_id", None) or getattr(latest, "checkpoint_id", None) or latest)


def inspect_generation_counts(store: ChronosGraphStore, gen_id: str, *, branch: str = "default") -> dict[str, Any]:
    """Read authoritative node/edge counts by subtype & edge_type from a pinned Akmon generation."""
    session = store.checkout_generation(gen_id, branch=branch)
    try:
        node_rows = session.query(
            "SELECT subtype, count(*) AS n FROM okg.graph_nodes GROUP BY subtype ORDER BY n DESC"
        )
        edge_rows = session.query(
            "SELECT edge_type, count(*) AS n FROM okg.graph_edges GROUP BY edge_type ORDER BY n DESC"
        )
    finally:
        session.close()
    nodes_by_subtype = {str(r["subtype"]): int(r["n"]) for r in node_rows}
    edges_by_type = {str(r["edge_type"]): int(r["n"]) for r in edge_rows}
    return {
        "generation_id": gen_id,
        "nodes_total": sum(nodes_by_subtype.values()),
        "edges_total": sum(edges_by_type.values()),
        "nodes_by_subtype": nodes_by_subtype,
        "edges_by_type": edges_by_type,
    }


def stamp_akmon_metadata(verso_dsn: str, counts: dict[str, Any]) -> None:
    """Record the exact Akmon published generation & graph counts into verso_serve.meta."""
    with psycopg.connect(verso_dsn, autocommit=False) as pg:
        meta_pairs = [
            ("akmon_store", "chronos"),
            ("akmon_generation_id", str(counts["generation_id"])),
            ("akmon_nodes", str(counts["nodes_total"])),
            ("akmon_edges", str(counts["edges_total"])),
            ("akmon_nodes_by_subtype", json.dumps(counts["nodes_by_subtype"], sort_keys=True)),
            ("akmon_edges_by_type", json.dumps(counts["edges_by_type"], sort_keys=True)),
            ("generation", str(counts["generation_id"])),
        ]
        with pg.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO verso_serve.meta (key, value) VALUES (%s, %s)
                ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
                """,
                meta_pairs,
            )
        _refresh_config_cache(pg)
        pg.commit()


def _iter_subtype_pages(session: Any, subtype: str, page_size: int = 25_000):
    """Keyset-paginated read of all nodes of one subtype from a pinned Akmon Chronos checkout."""
    last_id = ""
    while True:
        rows = session.query(
            """
            SELECT node_id, attrs FROM okg.graph_nodes
            WHERE subtype = :st AND node_id > :last_id
            ORDER BY node_id
            LIMIT :lim
            """,
            {"st": subtype, "last_id": last_id, "lim": page_size},
        )
        if not rows:
            break
        yield rows
        last_id = str(rows[-1]["node_id"])
        if len(rows) < page_size:
            break


def project_from_akmon_generation(
    akmon_dsn: str,
    verso_dsn: str,
    *,
    generation_id: str | None = None,
    branch: str = "default",
    verify_only: bool = False,
    full_rebuild: bool = False,
) -> dict[str, Any]:
    """Project verso_serve tables strictly from a pinned published Akmon generation."""
    from okg.substrate.graph_store import ChronosGraphStore

    t0 = time.monotonic()
    store = ChronosGraphStore.connect(akmon_dsn, backend="interval", ensure_schema=False)
    try:
        gen_id = resolve_published_generation(store, generation_id, branch=branch)
        counts = inspect_generation_counts(store, gen_id, branch=branch)
        print(
            f"[project-akmon] Checked out published Akmon generation {gen_id}: "
            f"{counts['nodes_total']:,} nodes, {counts['edges_total']:,} edges",
            flush=True,
        )
        if verify_only:
            stamp_akmon_metadata(verso_dsn, counts)
            return counts

        session = store.checkout_generation(gen_id, branch=branch)
        try:
            with psycopg.connect(verso_dsn, autocommit=False) as pg:
                pg.execute(SCHEMA_SQL.read_text(encoding="utf-8"))
                pg.commit()

                # 1. Places
                place_rows = session.query(
                    "SELECT attrs FROM okg.graph_nodes WHERE subtype = 'provenance_place'"
                )
                if place_rows:
                    pg.execute("TRUNCATE verso_serve.places")
                    with pg.cursor().copy(
                        "COPY verso_serve.places (id, name, lat, lon, country, kind, qid, note) FROM STDIN"
                    ) as cp:
                        for row in place_rows:
                            a = _parse_json(row["attrs"], {})
                            cp.write_row((
                                str(a.get("place_id") or ""),
                                str(a.get("name") or ""),
                                _float_or_zero(a.get("lat")),
                                _float_or_zero(a.get("lon")),
                                str(a.get("country") or ""),
                                str(a.get("place_kind") or ""),
                                a.get("qid") or None,
                                a.get("note") or None,
                            ))
                    pg.commit()

                # 2. Authorities & Labels
                auth_rows = session.query(
                    "SELECT attrs FROM okg.graph_nodes WHERE subtype = 'authority_entity'"
                )
                if auth_rows:
                    pg.execute("ALTER TABLE verso_serve.authorities DROP CONSTRAINT IF EXISTS authorities_scheme_check")
                    pg.execute(
                        "ALTER TABLE verso_serve.authorities ADD CONSTRAINT authorities_scheme_check "
                        "CHECK (scheme IN ('ulan', 'tgn', 'aat', 'gnd', 'wikidata', 'lexikon_at'))"
                    )
                    pg.execute("TRUNCATE verso_serve.authority_labels, verso_serve.authorities CASCADE")
                    label_rows: list[tuple[str, str, str, str, str, str]] = []
                    seen_lbl: set[tuple[str, str, str, str]] = set()
                    with pg.cursor().copy(
                        "COPY verso_serve.authorities (scheme, external_id, entity_class, preferred_label, canonical_uri, release_id, source_uri, rights, redirect_to) FROM STDIN"
                    ) as cp:
                        for row in auth_rows:
                            a = _parse_json(row["attrs"], {})
                            sc, eid = str(a.get("scheme") or ""), str(a.get("external_id") or "")
                            plbl = str(a.get("preferred_label") or eid)
                            cp.write_row((
                                sc, eid, str(a.get("entity_class") or "concept"), plbl,
                                str(a.get("canonical_uri") or ""), str(a.get("release_id") or ""),
                                str(a.get("source_uri") or ""), str(a.get("rights") or ""),
                                a.get("redirect_to") or None,
                            ))
                            alts = _parse_json(a.get("alt_labels_json"), [])
                            if not alts:
                                alts = [{"language": "en", "label": plbl, "kind": "preferred"}]
                            for alt in alts:
                                lbl = str(alt.get("label") or "")
                                lang = str(alt.get("language") or "en")
                                norm = normalize_label(lbl)
                                if norm and (sc, eid, lang, norm) not in seen_lbl:
                                    seen_lbl.add((sc, eid, lang, norm))
                                    label_rows.append((sc, eid, lang, lbl, norm, str(alt.get("kind") or "alt")))
                    if label_rows:
                        with pg.cursor().copy(
                            "COPY verso_serve.authority_labels (scheme, external_id, language, label, normalized_label, label_kind) FROM STDIN"
                        ) as cp:
                            for lr in label_rows:
                                cp.write_row(lr)
                    pg.commit()

                # 3. Legal Frameworks & Passages
                lf_rows = session.query("SELECT attrs FROM okg.graph_nodes WHERE subtype = 'legal_framework'")
                lp_rows = session.query("SELECT attrs FROM okg.graph_nodes WHERE subtype = 'legal_passage'")
                if lf_rows:
                    pg.execute("TRUNCATE verso_serve.legal_passages, verso_serve.legal_documents CASCADE")
                    with pg.cursor().copy(
                        "COPY verso_serve.legal_documents (id, instrument_key, edition, language, title, issuer, jurisdiction, document_kind, legal_effect, published_on, effective_from, effective_to, source_uri, content_sha256, rights, supersedes_id) FROM STDIN"
                    ) as cp:
                        for row in lf_rows:
                            a = _parse_json(row["attrs"], {})
                            meta = _parse_json(a.get("summary"), {})
                            doc_id = str(a.get("doc_id") or "")
                            cp.write_row((
                                doc_id,
                                str(meta.get("instrument_key") or doc_id),
                                str(meta.get("edition") or "1"),
                                str(meta.get("language") or "en"),
                                str(a.get("title") or doc_id),
                                str(meta.get("issuer") or ""),
                                str(a.get("jurisdiction") or ""),
                                str(meta.get("document_kind") or "declaration"),
                                str(meta.get("legal_effect") or a.get("status") or "non_binding_principles"),
                                str(meta.get("published_on") or a.get("effective_from") or ""),
                                a.get("effective_from") or None,
                                a.get("effective_to") or None,
                                str(a.get("source_url") or ""),
                                str(meta.get("content_sha256") or ""),
                                str(a.get("rights") or ""),
                                meta.get("supersedes_id") or None,
                            ))
                    with pg.cursor().copy(
                        "COPY verso_serve.legal_passages (document_id, anchor, section_label, heading, text) FROM STDIN"
                    ) as cp:
                        for row in lp_rows:
                            a = _parse_json(row["attrs"], {})
                            pid = str(a.get("passage_id") or "")
                            anchor = str(a.get("effective_from") or (pid.split("#", 1)[1] if "#" in pid else pid))
                            cp.write_row((
                                str(a.get("doc_id") or ""),
                                anchor,
                                str(a.get("section_ref") or anchor),
                                str(a.get("heading") or ""),
                                str(a.get("excerpt") or ""),
                            ))
                    pg.execute("UPDATE verso_serve.legal_passages SET search_vec = to_tsvector('simple', coalesce(section_label,'') || ' ' || coalesce(heading,'') || ' ' || coalesce(text,''))")
                    pg.commit()

                # 4. Typed record_links directly from Akmon edges (including candidate_match & visual_candidate leads)
                rl_rows = session.query(
                    """
                    SELECT src, dst, edge_type, attrs
                    FROM okg.graph_edges
                    WHERE edge_type IN (
                        'same_munich_number', 'same_wikidata_qid', 'same_mnr_number',
                        'same_linz_number', 'same_err_number', 'same_nk_number', 'same_goering_number',
                        'candidate_match', 'visual_candidate'
                    )
                    """
                )
                if rl_rows:
                    # Ensure CHECK constraints accept candidate_match / visual_candidate on upgraded DBs
                    pg.execute("ALTER TABLE verso_serve.record_links DROP CONSTRAINT IF EXISTS record_links_link_type_check")
                    pg.execute(
                        """
                        ALTER TABLE verso_serve.record_links ADD CONSTRAINT record_links_link_type_check
                        CHECK (link_type IN (
                            'same_wikidata_qid', 'same_mnr_number', 'same_munich_number',
                            'same_linz_number', 'same_nk_number', 'same_err_number',
                            'same_goering_number', 'ruling_cites_number', 'same_accession',
                            'candidate_match', 'visual_candidate'
                        ))
                        """
                    )
                    pg.execute("ALTER TABLE verso_serve.record_links DROP CONSTRAINT IF EXISTS record_links_tier_check")
                    pg.execute(
                        """
                        ALTER TABLE verso_serve.record_links ADD CONSTRAINT record_links_tier_check
                        CHECK (tier IN ('exact_authority', 'exact_wartime_number', 'cited_reference', 'candidate_review', 'visual_review'))
                        """
                    )
                    pg.execute("TRUNCATE verso_serve.record_links")
                    seen_rl: set[tuple[str, str, str, str]] = set()
                    with pg.cursor().copy(
                        "COPY verso_serve.record_links (id, a, b, link_type, identifier_kind, identifier_value, tier, disputed, why) FROM STDIN"
                    ) as cp:
                        for row in rl_rows:
                            a = _parse_json(row["attrs"], {})
                            src_id = str(row["src"]).removeprefix("provrec:")
                            dst_id = str(row["dst"]).removeprefix("provrec:")
                            et = str(row["edge_type"])
                            ival = str(a.get("identifier_value") or a.get("basis_key") or et)
                            dedupe_k = (src_id, dst_id, et, ival)
                            if dedupe_k in seen_rl:
                                continue
                            seen_rl.add(dedupe_k)
                            tier = str(a.get("tier") or ("visual_review" if et == "visual_candidate" else "candidate_review" if et == "candidate_match" else "exact_wartime_number"))
                            cp.write_row((
                                str(a.get("link_id") or f"lnk:{src_id}|{dst_id}|{et}|{ival}")[:120],
                                src_id,
                                dst_id,
                                et,
                                str(a.get("identifier_kind") or et),
                                ival,
                                tier,
                                str(a.get("disputed") or "").lower() == "true",
                                str(a.get("why") or a.get("basis") or ""),
                            ))
                    pg.commit()

                # 5. Authority links directly from Akmon edges
                al_rows = session.query(
                    "SELECT src, dst, attrs FROM okg.graph_edges WHERE edge_type = 'linked_to_authority'"
                )
                if al_rows:
                    pg.execute("TRUNCATE verso_serve.authority_links")
                    with pg.cursor().copy(
                        "COPY verso_serve.authority_links (id, scheme, external_id, actor_id, place_id, record_id, basis, evidence_uri, review_state, explanation) FROM STDIN"
                    ) as cp:
                        for idx, row in enumerate(al_rows):
                            a = _parse_json(row["attrs"], {})
                            src = str(row["src"])
                            dst_parts = str(row["dst"]).split(":", 2)
                            if len(dst_parts) != 3:
                                continue
                            _, sc, eid = dst_parts
                            act_id = pl_id = rec_id = None
                            if src.startswith("provplace:"):
                                pl_id = src.removeprefix("provplace:")
                            elif src.startswith("provactor:"):
                                act_id = src.removeprefix("provactor:")
                            else:
                                rec_id = src.removeprefix("provrec:")
                            lid = str(a.get("link_id") or f"alink:{idx}:{sc}:{eid}")
                            cp.write_row((
                                lid, sc, eid, act_id, pl_id, rec_id,
                                str(a.get("basis") or "curated_reference"),
                                str(a.get("evidence_uri") or ""),
                                str(a.get("review_state") or "verified"),
                                str(a.get("explanation") or ""),
                            ))
                    pg.commit()

                # 5b. Concord Findings (all findings from Akmon -> verso_serve.findings)
                cf_rows = session.query(
                    "SELECT node_id, attrs FROM okg.graph_nodes WHERE subtype = 'concord_finding'"
                )
                if cf_rows:
                    pg.execute("TRUNCATE verso_serve.findings")
                    check_counts: dict[str, int] = {}
                    with pg.cursor().copy(
                        "COPY verso_serve.findings (id, check_key, artifact, title, artist, summary, body) FROM STDIN"
                    ) as cp:
                        for row in cf_rows:
                            a = _parse_json(row["attrs"], {})
                            fid = str(a.get("finding_id") or str(row["node_id"]).removeprefix("concord:"))
                            ck = str(a.get("check_key") or "unknown")
                            check_counts[ck] = check_counts.get(ck, 0) + 1
                            body = _parse_json(a.get("body_json"), None)
                            if not isinstance(body, dict) or not body:
                                body = {
                                    "id": fid,
                                    "check": ck,
                                    "artifact": str(a.get("artifact") or ""),
                                    "title": str(a.get("title") or fid),
                                    "artist": str(a.get("artist") or ""),
                                    "summary": str(a.get("summary") or ""),
                                    "records": _parse_json(a.get("record_ids_json"), []),
                                    "evidence": _parse_json(a.get("evidence_json"), []),
                                }
                            cp.write_row((
                                fid,
                                ck,
                                str(a.get("artifact") or ""),
                                str(a.get("title") or fid),
                                str(a.get("artist") or ""),
                                str(a.get("summary") or ""),
                                json.dumps(body, ensure_ascii=False),
                            ))
                    pg.execute(
                        "UPDATE verso_serve.findings SET search_vec = to_tsvector('simple', coalesce(title,'') || ' ' || coalesce(artist,'') || ' ' || coalesce(summary,'') || ' ' || coalesce(artifact,''))"
                    )
                    pg.execute(
                        """
                        INSERT INTO verso_serve.findings_meta (key, value)
                        VALUES ('checks', %s::jsonb)
                        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
                        """,
                        (json.dumps(check_counts, sort_keys=True),),
                    )
                    pg.commit()

                if not full_rebuild:
                    # 5c. Incremental upsert of open-museum & VLM-OCR-enriched provenance_record nodes into records/numbers/works
                    new_open_rows = session.query(
                        """
                        SELECT node_id, attrs FROM okg.graph_nodes
                        WHERE subtype = 'provenance_record'
                          AND (
                              attrs->>'kind' IN ('met_open', 'cleveland_open', 'aic_open', 'smk_open', 'diplomatie_209sup', 'pinakothek_bstgs', 'rijksmuseum_lido', 'smithsonian_archive', 'arco_iccd')
                              OR coalesce(attrs->>'ocr_adapter', '') <> ''
                          )
                        """
                    )
                    if new_open_rows:
                        print(f"[project-akmon] Upserting {len(new_open_rows):,} open-museum & VLM-OCR records into verso_serve...", flush=True)
                        has_search_text = bool(
                            pg.execute(
                                """
                                SELECT 1 FROM information_schema.columns
                                WHERE table_schema='verso_serve' AND table_name='works' AND column_name='search_text'
                                """
                            ).fetchone()
                        )
                        rec_batch: list[tuple[Any, ...]] = []
                        num_batch: list[tuple[str, str, str, str, str]] = []
                        work_batch: list[tuple[Any, ...]] = []
                        open_num_ids: list[str] = []
                        open_kinds = frozenset({"met_open", "cleveland_open", "aic_open", "smk_open", "diplomatie_209sup", "pinakothek_bstgs", "rijksmuseum_lido", "smithsonian_archive", "arco_iccd"})
                        for row in new_open_rows:
                            a = _parse_json(row["attrs"], {})
                            body = _parse_json(a.get("body_json"), {})
                            rid = str(a.get("record_id") or str(row["node_id"]).removeprefix("provrec:"))
                            kind = str(a.get("kind") or "")
                            klabel = str(a.get("kind_label") or kind)
                            title = str(a.get("title") or rid)
                            artist = str(a.get("artist") or "")
                            src = body.get("source") if isinstance(body.get("source"), dict) else {"name": str(a.get("source_name") or "")}
                            thumb = body.get("thumb") if isinstance(body.get("thumb"), dict) else None
                            ocr_owner = str(a.get("presumed_owner_ocr") or "")
                            ocr_hist = str(a.get("history_ownership_ocr") or "")
                            rec_batch.append((
                                rid, kind, klabel, title, artist,
                                json.dumps(src, ensure_ascii=False),
                                json.dumps(thumb, ensure_ascii=False) if thumb else None,
                                str(a.get("has_image") or "").lower() == "true",
                                str(a.get("picture_file") or ""),
                                json.dumps(body, ensure_ascii=False),
                            ))
                            refs: list[dict[str, Any]] = []
                            if kind in open_kinds:
                                open_num_ids.append(rid)
                                nums = _parse_json(a.get("numbers_json"), [])
                                for n in nums:
                                    if isinstance(n, dict) and n.get("kind") and n.get("norm"):
                                        num_batch.append((rid, str(n["kind"]), str(n["norm"]), str(n.get("verbatim") or n["norm"]), str(n.get("how") or "stated")))
                                        refs.append({"kind": str(n["kind"]), "norm": str(n["norm"]), "verbatim": str(n.get("verbatim") or n["norm"])})
                            held_name = str(src.get("name") or klabel)
                            search_txt = " ".join(x for x in (title, artist, held_name, ocr_owner, ocr_hist, rid) if x).strip()[:4000]
                            work_batch.append((
                                rid, True, title, artist, "", kind, klabel,
                                [rid], [kind], [], [], "", "",
                                False, "", held_name, None, None,
                                str(a.get("has_image") or "").lower() == "true", str(a.get("picture_file") or ""), False, [],
                                json.dumps(refs, ensure_ascii=False),
                                search_txt,
                            ))
                        with pg.cursor() as cur:
                            cur.executemany(
                                """
                                INSERT INTO verso_serve.records (id, kind, kind_label, title, artist, source, thumb, has_image, picture_file, body, search_vec)
                                VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s::jsonb,
                                        to_tsvector('simple', coalesce(%s,'') || ' ' || coalesce(%s,'') || ' ' || %s))
                                ON CONFLICT (id) DO UPDATE SET
                                    kind=EXCLUDED.kind, kind_label=EXCLUDED.kind_label, title=EXCLUDED.title,
                                    artist=CASE WHEN EXCLUDED.artist <> '' THEN EXCLUDED.artist ELSE verso_serve.records.artist END,
                                    source=EXCLUDED.source, body=EXCLUDED.body,
                                    search_vec=EXCLUDED.search_vec
                                """,
                                [(*r, r[3], r[4], r[0]) for r in rec_batch],
                            )
                            if num_batch and open_num_ids:
                                cur.execute("DELETE FROM verso_serve.numbers WHERE record_id = ANY(%s)", (open_num_ids,))
                                with cur.copy("COPY verso_serve.numbers (record_id, kind, norm, verbatim, how) FROM STDIN") as cp:
                                    for nr in num_batch:
                                        cp.write_row(nr)
                            if has_search_text:
                                cur.executemany(
                                    """
                                    INSERT INTO verso_serve.works (
                                        id, is_work, title, artist, artist_note, primary_kind, kind_label,
                                        record_ids, source_kinds, place_ids, place_kinds, primary_place_id,
                                        primary_place_name, held_now, held_id, held_name, min_year, max_year,
                                        has_image, picture_file, has_differs, differs_checks, refs, search_text, search_vec
                                    )
                                    VALUES (
                                        %s, %s, %s, %s, %s, %s, %s,
                                        %s, %s, %s, %s, %s,
                                        %s, %s, %s, %s, %s, %s,
                                        %s, %s, %s, %s, %s::jsonb, %s,
                                        to_tsvector('simple', coalesce(%s,'') || ' ' || coalesce(%s,'') || ' ' || coalesce(%s,'') || ' ' || %s)
                                    )
                                    ON CONFLICT (id) DO UPDATE SET
                                        title=CASE WHEN verso_serve.works.primary_kind = 'card' THEN verso_serve.works.title ELSE EXCLUDED.title END,
                                        artist=CASE WHEN EXCLUDED.artist <> '' THEN EXCLUDED.artist ELSE verso_serve.works.artist END,
                                        held_name=CASE WHEN verso_serve.works.primary_kind = 'card' THEN verso_serve.works.held_name ELSE EXCLUDED.held_name END,
                                        refs=CASE WHEN verso_serve.works.primary_kind = 'card' THEN verso_serve.works.refs ELSE EXCLUDED.refs END,
                                        search_text=EXCLUDED.search_text,
                                        search_vec=EXCLUDED.search_vec
                                    """,
                                    [(*w, w[2], w[3], w[23], w[0]) for w in work_batch],
                                )
                            else:
                                cur.executemany(
                                    """
                                    INSERT INTO verso_serve.works (
                                        id, is_work, title, artist, artist_note, primary_kind, kind_label,
                                        record_ids, source_kinds, place_ids, place_kinds, primary_place_id,
                                        primary_place_name, held_now, held_id, held_name, min_year, max_year,
                                        has_image, picture_file, has_differs, differs_checks, refs, search_vec
                                    )
                                    VALUES (
                                        %s, %s, %s, %s, %s, %s, %s,
                                        %s, %s, %s, %s, %s,
                                        %s, %s, %s, %s, %s, %s,
                                        %s, %s, %s, %s, %s::jsonb,
                                        to_tsvector('simple', coalesce(%s,'') || ' ' || coalesce(%s,'') || ' ' || coalesce(%s,'') || ' ' || %s)
                                    )
                                    ON CONFLICT (id) DO UPDATE SET
                                        title=EXCLUDED.title, artist=EXCLUDED.artist, held_name=EXCLUDED.held_name,
                                        refs=EXCLUDED.refs, search_vec=EXCLUDED.search_vec
                                    """,
                                    [(*w[:-1], w[2], w[3], w[15], w[0]) for w in work_batch],
                                )
                        pg.commit()

                if full_rebuild:
                    # 6. Full rebuild of records, numbers, stops, works, actors/claims, and findings from Akmon
                    print("[project-akmon] Running --full-rebuild of records, stops, works, actors, and findings from Akmon...", flush=True)
                    pg.execute(
                        "TRUNCATE verso_serve.records, verso_serve.numbers, verso_serve.stops, "
                        "verso_serve.works, verso_serve.findings, "
                        "verso_serve.event_parties, verso_serve.event_subjects, verso_serve.event_claims, "
                        "verso_serve.actor_kinds, verso_serve.actors, verso_serve.claim_evidence CASCADE"
                    )
                    for page in _iter_subtype_pages(session, "provenance_record"):
                        with pg.cursor().copy(
                            "COPY verso_serve.records (id, kind, kind_label, title, artist, source, thumb, has_image, picture_file, body) FROM STDIN"
                        ) as cp_rec:
                            nums_buf: list[tuple[str, str, str, str, str]] = []
                            for row in page:
                                a = _parse_json(row["attrs"], {})
                                body = _parse_json(a.get("body_json"), {})
                                rid = str(a.get("record_id") or str(row["node_id"]).removeprefix("provrec:"))
                                src = body.get("source") if isinstance(body.get("source"), dict) else {"name": str(a.get("source_name") or "")}
                                thumb = body.get("thumb") if isinstance(body.get("thumb"), dict) else None
                                cp_rec.write_row((
                                    rid, str(a.get("kind") or ""), str(a.get("kind_label") or ""),
                                    str(a.get("title") or rid), str(a.get("artist") or ""),
                                    json.dumps(src, ensure_ascii=False),
                                    json.dumps(thumb, ensure_ascii=False) if thumb else None,
                                    str(a.get("has_image") or "").lower() == "true",
                                    str(a.get("picture_file") or ""),
                                    json.dumps(body, ensure_ascii=False),
                                ))
                                for n in _parse_json(a.get("numbers_json"), []):
                                    if isinstance(n, dict) and n.get("kind") and n.get("norm"):
                                        nums_buf.append((rid, str(n["kind"]), str(n["norm"]), str(n.get("verbatim") or n["norm"]), str(n.get("how") or "stated")))
                        if nums_buf:
                            with pg.cursor().copy("COPY verso_serve.numbers (record_id, kind, norm, verbatim, how) FROM STDIN") as cp_num:
                                for nr in nums_buf:
                                    cp_num.write_row(nr)
                    pg.execute("UPDATE verso_serve.records SET search_vec = to_tsvector('simple', coalesce(title,'') || ' ' || coalesce(artist,'') || ' ' || id)")
                    pg.commit()

                    for page in _iter_subtype_pages(session, "provenance_stop"):
                        with pg.cursor().copy(
                            "COPY verso_serve.stops (id, record_id, step, layer, status, place_id, written, words, field, how, reason, lang, y0, y1, date_words, date_how, stated_from, stated_to, country, together) FROM STDIN"
                        ) as cp:
                            for row in page:
                                a = _parse_json(row["attrs"], {})
                                sid = _int_or_none(a.get("stop_id"))
                                if sid is None:
                                    continue
                                cp.write_row((
                                    sid, str(a.get("record_id") or ""), _int_or_none(a.get("step")) or 0,
                                    str(a.get("layer") or ""), str(a.get("status") or "unresolved"),
                                    a.get("place_id") or None, a.get("written") or None, a.get("words") or None,
                                    a.get("field") or None, a.get("how") or None, a.get("reason") or None,
                                    a.get("lang") or None, _int_or_none(a.get("y0")), _int_or_none(a.get("y1")),
                                    a.get("date_words") or None, a.get("date_how") or None,
                                    _int_or_none(a.get("stated_from")), _int_or_none(a.get("stated_to")),
                                    a.get("country") or None, str(a.get("together") or "").lower() == "true",
                                ))
                    pg.commit()

                    for page in _iter_subtype_pages(session, "provenance_work"):
                        with pg.cursor().copy(
                            "COPY verso_serve.works (id, is_work, title, artist, artist_note, primary_kind, kind_label, record_ids, source_kinds, place_ids, place_kinds, primary_place_id, primary_place_name, held_now, held_id, held_name, min_year, max_year, has_image, picture_file, has_differs, differs_checks, refs) FROM STDIN"
                        ) as cp:
                            for row in page:
                                a = _parse_json(row["attrs"], {})
                                wid = str(a.get("work_id") or str(row["node_id"]).removeprefix("provwork:"))
                                cp.write_row((
                                    wid, str(a.get("is_work") or "true").lower() == "true",
                                    str(a.get("title") or wid), str(a.get("artist") or ""), str(a.get("artist_note") or ""),
                                    str(a.get("primary_kind") or ""), str(a.get("kind_label") or ""),
                                    _parse_json(a.get("record_ids_json"), [wid]),
                                    _parse_json(a.get("source_kinds_json"), []),
                                    _parse_json(a.get("place_ids_json"), []),
                                    _parse_json(a.get("place_kinds_json"), []),
                                    str(a.get("primary_place_id") or ""), str(a.get("primary_place_name") or ""),
                                    str(a.get("held_now") or "").lower() == "true",
                                    str(a.get("held_id") or ""), str(a.get("held_name") or ""),
                                    _int_or_none(a.get("min_year")), _int_or_none(a.get("max_year")),
                                    str(a.get("has_image") or "").lower() == "true", str(a.get("picture_file") or ""),
                                    str(a.get("has_differs") or "").lower() == "true",
                                    _parse_json(a.get("differs_checks_json"), []),
                                    json.dumps(_parse_json(a.get("refs_json"), []), ensure_ascii=False),
                                ))
                    pg.execute("UPDATE verso_serve.works SET search_vec = to_tsvector('simple', coalesce(title,'') || ' ' || coalesce(artist,'') || ' ' || coalesce(primary_place_name,'') || ' ' || coalesce(held_name,'') || ' ' || id)")
                    pg.commit()
        finally:
            session.close()

        stamp_akmon_metadata(verso_dsn, counts)
        print(f"[project-akmon] Projected & stamped Akmon generation {gen_id} in {time.monotonic()-t0:.1f}s", flush=True)
        return counts
    finally:
        store.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Materialize verso_serve strictly from a published Akmon generation.")
    parser.add_argument("--akmon-dsn", required=True, help="PostgreSQL DSN holding the Akmon Chronos graph")
    parser.add_argument("--verso-dsn", required=True, help="PostgreSQL DSN holding verso_serve")
    parser.add_argument("--generation", default=None, help="Explicit Akmon published generation ID (defaults to latest)")
    parser.add_argument("--branch", default="default")
    parser.add_argument("--verify-only", action="store_true", help="Only verify the published generation counts and stamp verso_serve.meta")
    parser.add_argument("--full-rebuild", action="store_true", help="Rebuild all verso_serve tables (records, stops, works, links, authorities, legal) from scratch from the Akmon generation")
    args = parser.parse_args()

    res = project_from_akmon_generation(
        args.akmon_dsn,
        args.verso_dsn,
        generation_id=args.generation,
        branch=args.branch,
        verify_only=args.verify_only,
        full_rebuild=args.full_rebuild,
    )
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
