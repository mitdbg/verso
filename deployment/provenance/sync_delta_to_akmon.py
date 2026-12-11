#!/usr/bin/env python3
"""Fast incremental Akmon Chronos delta-sync & generation publisher for Verso.

Detects newly added ``verso_serve`` records, actors, event claims, event parties,
works, and typed cross-archive record links (e.g., Heidelberg 1933-1945 VLM-OCR lots,
Wikidata Dutch NK / LostArt / Soviet Trophy works, Q5 occupied-Paris non-European
holdings, and verified AIC/Cleveland visual leads) that are not yet present in the
active Akmon Chronos graph, applies them via ``ChronosGraphStore.apply_facts``,
publishes a new canonical Akmon generation, and materializes its effective-attribute
overlay so ``verso-mcp.service`` can query and cite them immediately.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psycopg

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from okg.substrate.attributes import materialize_effective_attributes_for_generation
from okg.substrate.graph_store import ChronosGraphStore
from okg.substrate.library.sources.base import EdgeFact, NodeFact

from akmon_kb_store import _active_catalog_version_id, _apply_stream, _sha16


def _latest_chronos_tables(conn: psycopg.Connection) -> tuple[str | None, str | None]:
    ntbl = conn.execute(
        """
        SELECT tablename FROM pg_tables
        WHERE schemaname = 'public' AND tablename ~ '^_chronos_.*_okg_graph_nodes_[0-9a-f]+$'
        ORDER BY tablename DESC LIMIT 1
        """
    ).fetchone()
    etbl = conn.execute(
        """
        SELECT tablename FROM pg_tables
        WHERE schemaname = 'public' AND tablename ~ '^_chronos_.*_okg_graph_edges_[0-9a-f]+$'
        ORDER BY tablename DESC LIMIT 1
        """
    ).fetchone()
    return (str(ntbl[0]) if ntbl else None, str(etbl[0]) if etbl else None)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dsn", default=os.environ.get("VERSO_PG_DSN", ""))
    ap.add_argument("--branch", default="default")
    ap.add_argument("--batch-size", type=int, default=10_000)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if not args.dsn:
        print("ERROR: VERSO_PG_DSN required", file=sys.stderr)
        return 2

    t0 = time.monotonic()
    nodes_to_add: list[NodeFact] = []
    edges_to_add: list[EdgeFact] = []

    with psycopg.connect(args.dsn) as conn:
        ntbl, etbl = _latest_chronos_tables(conn)
        if not ntbl:
            print("ERROR: No Akmon Chronos graph_nodes table found; run akmon_kb_store.py --migrate-from-serving first.", file=sys.stderr)
            return 1
        print(f"Inspecting delta against Akmon tables: {ntbl} / {etbl}", flush=True)

        # 1. Missing provenance_record nodes
        rec_rows = conn.execute(
            f"""
            SELECT r.id, r.kind, r.kind_label, r.title, r.artist, r.source,
                   r.has_image, r.picture_file, r.body
            FROM verso_serve.records r
            WHERE NOT EXISTS (
                SELECT 1 FROM public.{ntbl} n
                WHERE n.deleted = FALSE AND n.node_id = 'provrec:' || r.id
            )
            ORDER BY r.id
            """
        ).fetchall()
        print(f"  + missing provenance_record nodes: {len(rec_rows)}", flush=True)
        for rid, kind, klabel, title, artist, src_raw, has_img, pic_file, body_raw in rec_rows:
            src = src_raw if isinstance(src_raw, dict) else (json.loads(src_raw) if src_raw else {})
            body = body_raw if isinstance(body_raw, dict) else (json.loads(body_raw) if body_raw else {})
            body_str = json.dumps(body, ensure_ascii=False)
            nums_str = json.dumps(body.get("numbers") or [], ensure_ascii=False)
            nodes_to_add.append(
                NodeFact(
                    node_id=f"provrec:{rid}",
                    subtype="provenance_record",
                    attrs={
                        "record_id": str(rid),
                        "kind": str(kind or ""),
                        "kind_label": str(klabel or ""),
                        "title": str(title or rid)[:500],
                        "artist": str(artist or "")[:300],
                        "source_name": str(src.get("name") or "")[:300],
                        "source_ref": str(src.get("ref") or "")[:300],
                        "source_url": str(src.get("url") or "")[:500],
                        "licence": str(src.get("licence") or "")[:300],
                        "has_image": "true" if has_img else "false",
                        "picture_file": str(pic_file or ""),
                        "body_json": body_str,
                        "numbers_json": nums_str,
                    },
                    source_record_id={"record_id": str(rid)},
                    source_revision={"sha": _sha16(body_str)},
                )
            )

        # 2. Missing actors
        act_rows = conn.execute(
            f"""
            SELECT a.id, a.label, a.entity_kind
            FROM verso_serve.actors a
            WHERE NOT EXISTS (
                SELECT 1 FROM public.{ntbl} n
                WHERE n.deleted = FALSE AND n.node_id = 'provactor:' || a.id
            )
            ORDER BY a.id
            """
        ).fetchall()
        print(f"  + missing provenance_actor nodes: {len(act_rows)}", flush=True)
        for aid, label, ekind in act_rows:
            nodes_to_add.append(
                NodeFact(
                    node_id=f"provactor:{aid}",
                    subtype="provenance_actor",
                    attrs={
                        "actor_id": str(aid),
                        "label": str(label or aid)[:300],
                        "entity_kind": str(ekind or "unknown"),
                    },
                    source_record_id={"actor_id": str(aid)},
                    source_revision={"v": "1"},
                )
            )

        # 3. Missing event claims from our newly added sources (+ claim_documented_in + actor_participates_in)
        claim_rows = conn.execute(
            f"""
            SELECT ec.id, ec.evidence_id, ce.record_id, ce.source_family, ce.locator,
                   ce.reading, ce.reading_sha256, ce.public_excerpt, ce.graph_public,
                   ec.kind, ec.stance, ec.duress, ec.attributed_to, ec.date_words,
                   ec.y0, ec.y1, ec.source_order
            FROM verso_serve.event_claims ec
            JOIN verso_serve.claim_evidence ce ON ce.id = ec.evidence_id
            WHERE (ec.id LIKE 'evclaim:heidelberg:%%' OR ec.id LIKE 'evclaim:wdrest:%%' OR ec.id LIKE 'evclaim:q5paris:%%')
              AND NOT EXISTS (
                SELECT 1 FROM public.{ntbl} n
                WHERE n.deleted = FALSE AND n.node_id = 'evclaim:' || ec.id
            )
            ORDER BY ec.id
            """
        ).fetchall()
        print(f"  + missing event_claim nodes: {len(claim_rows)}", flush=True)
        new_claim_ids: set[str] = set()
        for r in claim_rows:
            ecid = str(r[0])
            rid = str(r[2])
            cnid = f"evclaim:{ecid}"
            new_claim_ids.add(ecid)
            nodes_to_add.append(
                NodeFact(
                    node_id=cnid,
                    subtype="provenance_event_claim",
                    attrs={
                        "event_id": ecid,
                        "evidence_id": str(r[1]),
                        "record_id": rid,
                        "source_family": str(r[3] or ""),
                        "locator": str(r[4] or ""),
                        "reading": str(r[5] or "")[:1500],
                        "reading_sha256": str(r[6] or ""),
                        "public_excerpt": str(r[7] or "")[:320],
                        "graph_public": "true" if r[8] else "false",
                        "event_kind": str(r[9] or "unknown"),
                        "stance": str(r[10] or "stated"),
                        "duress": str(r[11] or "unstated"),
                        "attributed_to": str(r[12] or ""),
                        "date_words": str(r[13] or "")[:160],
                        "y0": str(r[14]) if r[14] is not None else "",
                        "y1": str(r[15]) if r[15] is not None else "",
                        "source_order": str(r[16] or 0),
                    },
                    source_record_id={"event_id": ecid},
                    source_revision={"sha": str(r[6] or "1")[:16]},
                )
            )
            edges_to_add.append(
                EdgeFact(
                    src=cnid,
                    dst=f"provrec:{rid}",
                    edge_type="claim_documented_in",
                    attrs={"source_family": str(r[3] or ""), "locator": str(r[4] or "")},
                    source_record_id={"event_id": ecid},
                    source_revision={"v": "1"},
                )
            )

        if new_claim_ids:
            party_rows = conn.execute(
                """
                SELECT id, event_id, actor_id, role, written, stance
                FROM verso_serve.event_parties
                WHERE event_id = ANY(%s) AND actor_id IS NOT NULL
                """,
                (list(new_claim_ids),),
            ).fetchall()
            print(f"  + event_party edges for new claims: {len(party_rows)}", flush=True)
            for pid, ecid, aid, role, written, stance in party_rows:
                edges_to_add.append(
                    EdgeFact(
                        src=f"provactor:{aid}",
                        dst=f"evclaim:{ecid}",
                        edge_type="actor_participates_in",
                        attrs={
                            "party_id": str(pid),
                            "role": str(role or "mentioned"),
                            "written": str(written or "")[:240],
                            "stance": str(stance or "stated"),
                        },
                        source_record_id={"party_id": str(pid)},
                        source_revision={"v": "1"},
                    )
                )

        # 4. Missing visible works from newly ingested records (+ work_includes_record)
        new_rec_ids = [str(r[0]) for r in rec_rows]
        work_rows = conn.execute(
            f"""
            SELECT w.id, w.is_work, w.title, w.artist, w.artist_note, w.primary_kind, w.kind_label,
                   w.record_ids, w.source_kinds, w.place_ids, w.place_kinds,
                   w.primary_place_id, w.primary_place_name, w.held_now, w.held_id, w.held_name,
                   w.min_year, w.max_year, w.has_image, w.picture_file, w.has_differs, w.differs_checks, w.refs
            FROM verso_serve.works w
            WHERE w.id = ANY(%s)
              AND NOT EXISTS (
                SELECT 1 FROM public.{ntbl} n
                WHERE n.deleted = FALSE AND n.node_id = 'provwork:' || w.id
              )
            ORDER BY w.id
            """,
            (new_rec_ids,),
        ).fetchall() if new_rec_ids else []
        print(f"  + missing provenance_work nodes: {len(work_rows)}", flush=True)
        for r in work_rows:
            wid = str(r[0])
            wnid = f"provwork:{wid}"
            rids = [str(x) for x in (r[7] or [wid])]
            nodes_to_add.append(
                NodeFact(
                    node_id=wnid,
                    subtype="provenance_work",
                    attrs={
                        "work_id": wid,
                        "is_work": "true" if r[1] else "false",
                        "title": str(r[2] or wid)[:500],
                        "artist": str(r[3] or "")[:300],
                        "artist_note": str(r[4] or "")[:300],
                        "primary_kind": str(r[5] or ""),
                        "kind_label": str(r[6] or ""),
                        "record_ids_json": json.dumps(rids, ensure_ascii=False),
                        "source_kinds_json": json.dumps(list(r[8] or []), ensure_ascii=False),
                        "place_ids_json": json.dumps(list(r[9] or []), ensure_ascii=False),
                        "place_kinds_json": json.dumps(list(r[10] or []), ensure_ascii=False),
                        "primary_place_id": str(r[11] or ""),
                        "primary_place_name": str(r[12] or ""),
                        "held_now": "true" if r[13] else "false",
                        "held_id": str(r[14] or ""),
                        "held_name": str(r[15] or ""),
                        "min_year": str(r[16]) if r[16] is not None else "",
                        "max_year": str(r[17]) if r[17] is not None else "",
                        "has_image": "true" if r[18] else "false",
                        "picture_file": str(r[19] or ""),
                        "has_differs": "true" if r[20] else "false",
                        "differs_checks_json": json.dumps(list(r[21] or []), ensure_ascii=False),
                        "refs_json": json.dumps(r[22] if isinstance(r[22], list) else [], ensure_ascii=False),
                    },
                    source_record_id={"work_id": wid},
                    source_revision={"v": "1"},
                )
            )
            for mid in rids:
                edges_to_add.append(
                    EdgeFact(
                        src=wnid,
                        dst=f"provrec:{mid}",
                        edge_type="work_includes_record",
                        attrs={"work_id": wid},
                        source_record_id={"work_id": wid, "record_id": mid},
                        source_revision={"v": "1"},
                    )
                )

        # 5. Missing typed record_links (especially new visual_candidate, candidate_match, same_wikidata_qid)
        link_rows = conn.execute(
            f"""
            SELECT l.id, l.a, l.b, l.link_type, l.identifier_kind, l.identifier_value, l.tier, l.disputed, l.why
            FROM verso_serve.record_links l
            WHERE NOT EXISTS (
                SELECT 1 FROM public.{etbl} e
                WHERE e.deleted = FALSE
                  AND e.edge_type = l.link_type
                  AND (
                    (e.src = 'provrec:' || l.a AND e.dst = 'provrec:' || l.b)
                    OR (e.src = 'provrec:' || l.b AND e.dst = 'provrec:' || l.a)
                  )
            )
            ORDER BY l.id
            """
        ).fetchall() if etbl else []
        print(f"  + missing typed record_links edges: {len(link_rows)}", flush=True)
        for lid, a, b, ltype, ikind, ival, tier, disputed, why in link_rows:
            edges_to_add.append(
                EdgeFact(
                    src=f"provrec:{a}",
                    dst=f"provrec:{b}",
                    edge_type=str(ltype),
                    attrs={
                        "link_id": str(lid),
                        "identifier_kind": str(ikind or ""),
                        "identifier_value": str(ival or ""),
                        "tier": str(tier or ""),
                        "disputed": "true" if disputed else "false",
                        "why": str(why or ""),
                    },
                    source_record_id={"link_id": str(lid)},
                    source_revision={"v": "1"},
                )
            )

    print(f"Delta prepared: {len(nodes_to_add)} nodes, {len(edges_to_add)} edges ({time.monotonic()-t0:.1f}s)", flush=True)
    if args.dry_run:
        return 0
    if not nodes_to_add and not edges_to_add:
        print("Akmon graph is already completely up to date with verso_serve!")
        return 0

    cat_ver = _active_catalog_version_id(args.dsn)
    store = ChronosGraphStore.connect(args.dsn, backend="interval", ensure_schema=True)
    store._catalog_version_id = cat_ver
    summary: dict[str, Any] = {}
    try:
        if nodes_to_add:
            summary["nodes"] = _apply_stream(
                store, nodes_to_add, source="system:verso_delta_sync", label="delta_nodes",
                branch=args.branch, batch_size=args.batch_size, strict_endpoints=False,
            )
        if edges_to_add:
            summary["edges"] = _apply_stream(
                store, edges_to_add, source="system:verso_delta_sync", label="delta_edges",
                branch=args.branch, batch_size=args.batch_size, strict_endpoints=False,
            )
        gen_id = store.checkpoint_generation(
            deployment_name="provenance",
            branch=args.branch,
            catalog_version_id=cat_ver,
            status="published",
            metadata={"source": "sync_delta_to_akmon", "summary": summary},
        )
        with psycopg.connect(args.dsn) as mconn:
            ov = materialize_effective_attributes_for_generation(mconn, generation_id=gen_id)
            summary["overlay_materialization"] = ov
            # Keep verso_serve.meta synchronized with the latest published Akmon generation & counts.
            if mconn.execute("SELECT to_regclass('verso_serve.meta')").fetchone()[0]:
                node_cnt = mconn.execute(f"SELECT count(*) FROM public.{ntbl} WHERE deleted = FALSE").fetchone()[0]
                edge_cnt = mconn.execute(f"SELECT count(*) FROM public.{etbl} WHERE deleted = FALSE").fetchone()[0] if etbl else 0
                for mk, mv in (
                    ("akmon_store", "chronos"),
                    ("akmon_generation_id", str(gen_id)),
                    ("akmon_nodes", str(int(node_cnt))),
                    ("akmon_edges", str(int(edge_cnt))),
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
        print(f"PUBLISHED Akmon generation: {gen_id} (overlay={ov.get('reason')}, elapsed {time.monotonic()-t0:.1f}s)", flush=True)
    finally:
        store.close()
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
