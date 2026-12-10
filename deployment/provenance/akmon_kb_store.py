#!/usr/bin/env python3
"""Canonical Akmon Knowledge Base ingestion, migration, and publish engine for Verso.

Moves ALL Verso provenance data into Akmon's Chronos-versioned PostgreSQL graph
(``okg.graph_nodes``, ``okg.graph_edges``, ``okg.generations``) validated against
``deployment/provenance/schemas/verso_kb.yaml`` and
``deployment/provenance/schemas/bridges/verso_kb_links.yaml``.

Usage (inside ``deployment/provenance`` virtualenv with Akmon installed)::

    # 1. Migrate Akmon schema + load Verso LinkML ontology catalog:
    OKG_DSN="$VERSO_PG_DSN" uv run okg migrate --dsn "$VERSO_PG_DSN"
    OKG_DSN="$VERSO_PG_DSN" uv run okg catalog load --deployment . --apply

    # 2. Load ALL Verso KB entities & edges into Akmon and publish a generation:
    uv run python akmon_kb_store.py --dsn "$VERSO_PG_DSN" --migrate-from-serving --publish

    # 3. Or ingest individual Akmon open-source adapters into Akmon + publish:
    uv run python akmon_kb_store.py --dsn "$VERSO_PG_DSN" \
        --raw-root /srv/almagest/raw/provenance/records \
        --ingest knoedler,belgium_looted,agorha,mkg_hamburg,reference_kb --publish
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

import psycopg

from okg.substrate.graph_store import ChronosGraphStore
from okg.substrate.library.sources.base import EdgeFact, NodeFact

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from provenance_sources.open_kb_sources import (
    AgorhaSource,
    BelgiumLootedSource,
    KnoedlerSource,
    MkgHamburgSource,
    ReferenceKbSource,
)
from provenance_sources.open_museum_adapters import (
    AicOpenAccessSource,
    ClevelandOpenAccessSource,
    MetOpenAccessSource,
    RkdCollectorsSource,
    SmkPublicDomainSource,
)
from provenance_sources.mosaic_gap_sources import (
    Diplomatie209SupSource,
    LexikonAuthoritySource,
    PinakothekBstgsSource,
)
from provenance_sources.extended_open_sources import (
    ArcoIccdArtSource,
    RijksmuseumLidoSource,
    SmithsonianArchivesSource,
)

DEFAULT_BATCH_SIZE = 20_000


def _sha16(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _batched(stream: Iterable[NodeFact | EdgeFact], size: int) -> Iterator[list[NodeFact | EdgeFact]]:
    buf: list[NodeFact | EdgeFact] = []
    for item in stream:
        buf.append(item)
        if len(buf) >= size:
            yield buf
            buf = []
    if buf:
        yield buf


def _active_catalog_version_id(dsn: str) -> int | None:
    with psycopg.connect(dsn) as conn:
        row = conn.execute(
            """
            SELECT catalog_version_id FROM okg.catalog_versions
            WHERE deployment_name = 'provenance' AND status = 'applied'
            ORDER BY catalog_version_id DESC LIMIT 1
            """
        ).fetchone()
        if row:
            return int(row[0])
        row2 = conn.execute(
            "SELECT catalog_version_id FROM okg.catalog_versions ORDER BY catalog_version_id DESC LIMIT 1"
        ).fetchone()
        return int(row2[0]) if row2 else None


def _apply_stream(
    store: ChronosGraphStore,
    stream: Iterable[NodeFact | EdgeFact],
    *,
    source: str,
    label: str,
    branch: str = "default",
    batch_size: int = DEFAULT_BATCH_SIZE,
    strict_endpoints: bool = True,
) -> dict[str, int]:
    t0 = time.monotonic()
    total_facts = 0
    total_nodes = 0
    total_edges = 0
    run_id = f"run:{source}:{int(t0)}"
    obs = datetime.now(timezone.utc)

    for batch_idx, batch in enumerate(_batched(stream, batch_size), 1):
        res = store.apply_facts(
            batch,
            branch=branch,
            source=source,
            run_id=run_id,
            observed_at=obs,
            strict_endpoints=strict_endpoints,
        )
        total_facts += len(batch)
        total_nodes += getattr(res, "nodes_inserted", 0) + getattr(res, "nodes_updated", 0)
        total_edges += getattr(res, "edges_inserted", 0) + getattr(res, "edges_updated", 0)
        if batch_idx % 5 == 0:
            rate = total_facts / max(time.monotonic() - t0, 0.001)
            print(f"  [akmon:{label}] {total_facts:,} facts applied ({rate:,.0f} facts/s)...", flush=True)

    dt = time.monotonic() - t0
    rate = total_facts / max(dt, 0.001)
    print(f"[akmon:{label}] DONE: {total_facts:,} facts ({total_nodes:,} node writes, {total_edges:,} edge writes) in {dt:.1f}s ({rate:,.0f} facts/s)", flush=True)
    return {"facts": total_facts, "nodes": total_nodes, "edges": total_edges}


# ======================================================================================
# Phase streamers: read every Verso KB entity and emit canonical Akmon NodeFact/EdgeFact
# ======================================================================================

def stream_places(pg: psycopg.Connection) -> Iterator[NodeFact]:
    for r in pg.execute(
        "SELECT id, name, kind, country, lat, lon, qid, note FROM verso_serve.places ORDER BY id"
    ).fetchall():
        pid = str(r[0])
        yield NodeFact(
            node_id=f"provplace:{pid}",
            subtype="provenance_place",
            attrs={
                "place_id": pid,
                "name": str(r[1] or pid),
                "place_kind": str(r[2] or ""),
                "country": str(r[3] or ""),
                "lat": str(r[4]) if r[4] is not None else "",
                "lon": str(r[5]) if r[5] is not None else "",
                "qid": str(r[6] or ""),
                "note": str(r[7] or ""),
            },
            source_record_id={"place_id": pid},
            source_revision={"v": "1"},
        )


def stream_authorities(pg: psycopg.Connection) -> Iterator[NodeFact]:
    alt_map: dict[tuple[str, str], list[dict[str, str]]] = {}
    for sc, eid, lang, lbl, lkind in pg.execute(
        "SELECT scheme, external_id, language, label, label_kind FROM verso_serve.authority_labels"
    ).fetchall():
        alt_map.setdefault((sc, eid), []).append({"language": lang, "label": lbl, "kind": lkind})

    for sc, eid, ecls, plbl, curi, rel, suri, rights, redir in pg.execute(
        """
        SELECT scheme, external_id, entity_class, preferred_label, canonical_uri,
               release_id, source_uri, rights, redirect_to
        FROM verso_serve.authorities ORDER BY scheme, external_id
        """
    ).fetchall():
        nid = f"authority:{sc}:{eid}"
        yield NodeFact(
            node_id=nid,
            subtype="authority_entity",
            attrs={
                "scheme": str(sc),
                "external_id": str(eid),
                "entity_class": str(ecls),
                "preferred_label": str(plbl),
                "canonical_uri": str(curi),
                "release_id": str(rel or ""),
                "source_uri": str(suri or ""),
                "rights": str(rights or ""),
                "redirect_to": str(redir or ""),
                "alt_labels_json": json.dumps(alt_map.get((sc, eid), []), ensure_ascii=False),
            },
            source_record_id={"authority": f"{sc}:{eid}"},
            source_revision={"v": "1"},
        )


def stream_legal(pg: psycopg.Connection) -> Iterator[NodeFact | EdgeFact]:
    for r in pg.execute(
        """
        SELECT id, instrument_key, edition, language, title, issuer, jurisdiction,
               document_kind, legal_effect, published_on, effective_from, effective_to,
               source_uri, content_sha256, rights, supersedes_id
        FROM verso_serve.legal_documents ORDER BY id
        """
    ).fetchall():
        doc_id = str(r[0])
        meta_json = json.dumps({
            "instrument_key": r[1], "edition": r[2], "language": r[3], "issuer": r[5],
            "document_kind": r[7], "legal_effect": r[8], "published_on": r[9],
            "content_sha256": r[13], "supersedes_id": r[15],
        }, ensure_ascii=False)
        yield NodeFact(
            node_id=f"legal_framework:{doc_id}",
            subtype="legal_framework",
            attrs={
                "doc_id": doc_id,
                "title": str(r[4] or doc_id),
                "jurisdiction": str(r[6] or ""),
                "effective_from": str(r[10] or ""),
                "effective_to": str(r[11] or ""),
                "citation": f"{r[5]} ({r[9]})",
                "summary": meta_json,
                "source_url": str(r[12] or ""),
                "rights": str(r[14] or ""),
                "status": str(r[8] or "non_binding_principles"),
            },
            source_record_id={"legal_doc": doc_id},
            source_revision={"v": "1"},
        )
    for r in pg.execute(
        """
        SELECT document_id, anchor, section_label, heading, text
        FROM verso_serve.legal_passages ORDER BY document_id, anchor
        """
    ).fetchall():
        doc_id, anchor = str(r[0]), str(r[1])
        pid = f"{doc_id}#{anchor}"
        pnid = f"legal_passage:{pid}"
        fnid = f"legal_framework:{doc_id}"
        yield NodeFact(
            node_id=pnid,
            subtype="legal_passage",
            attrs={
                "passage_id": pid,
                "doc_id": doc_id,
                "section_ref": str(r[2] or anchor),
                "heading": str(r[3] or ""),
                "excerpt": str(r[4] or ""),
                "language": "en",
                "effective_from": anchor,
                "effective_to": "",
            },
            source_record_id={"legal_passage": pid},
            source_revision={"v": "1"},
        )
        yield EdgeFact(
            src=pnid,
            dst=fnid,
            edge_type="passage_of_framework",
            attrs={"section_ref": str(r[2] or anchor), "anchor": anchor},
            source_record_id={"legal_passage": pid},
            source_revision={"v": "1"},
        )


def stream_records(pg: psycopg.Connection, *, kinds: list[str] | None = None) -> Iterator[NodeFact]:
    # Preload numbers grouped by record_id? Too large for 2M records in one dict; instead read body (already has numbers)
    # and fall back to numbers table via LEFT JOIN LATERAL or stream ordered by id!
    where = "WHERE r.kind = ANY(%s)" if kinds else ""
    params = (kinds,) if kinds else ()
    with pg.cursor(name="akmon_migrate_records_cur") as cur:
        cur.itersize = 10_000
        cur.execute(
            f"""
            SELECT r.id, r.kind, r.kind_label, r.title, r.artist, r.source,
                   r.has_image, r.picture_file, r.body
            FROM verso_serve.records r
            {where}
            ORDER BY r.id
            """,
            params,
        )
        for rid, kind, klabel, title, artist, src_raw, has_img, pic_file, body_raw in cur:
            src = src_raw if isinstance(src_raw, dict) else (json.loads(src_raw) if src_raw else {})
            body = body_raw if isinstance(body_raw, dict) else (json.loads(body_raw) if body_raw else {})
            body_str = json.dumps(body, ensure_ascii=False)
            nums_str = json.dumps(body.get("numbers") or [], ensure_ascii=False)
            yield NodeFact(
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


def stream_stops(pg: psycopg.Connection) -> Iterator[NodeFact | EdgeFact]:
    valid_recs = {r[0] for r in pg.execute("SELECT id FROM verso_serve.records").fetchall()}
    valid_places = {r[0] for r in pg.execute("SELECT id FROM verso_serve.places").fetchall()}
    with pg.cursor(name="akmon_migrate_stops_cur") as cur:
        cur.itersize = 10_000
        cur.execute(
            """
            SELECT id, record_id, step, layer, status, place_id, written, words,
                   field, how, reason, lang, y0, y1, date_words, date_how,
                   stated_from, stated_to, country, together
            FROM verso_serve.stops
            ORDER BY id
            """
        )
        for row in cur:
            sid, rid = str(row[0]), str(row[1])
            if rid not in valid_recs:
                continue
            snid = f"provstop:{sid}"
            pid = str(row[5]) if row[5] else ""
            yield NodeFact(
                node_id=snid,
                subtype="provenance_stop",
                attrs={
                    "stop_id": sid,
                    "record_id": rid,
                    "step": str(row[2]),
                    "layer": str(row[3] or ""),
                    "status": str(row[4] or "unresolved"),
                    "place_id": pid,
                    "written": str(row[6] or "")[:300],
                    "words": str(row[7] or "")[:400],
                    "field": str(row[8] or ""),
                    "how": str(row[9] or ""),
                    "reason": str(row[10] or ""),
                    "lang": str(row[11] or ""),
                    "y0": str(row[12]) if row[12] is not None else "",
                    "y1": str(row[13]) if row[13] is not None else "",
                    "date_words": str(row[14] or "")[:160],
                    "date_how": str(row[15] or ""),
                    "stated_from": str(row[16]) if row[16] is not None else "",
                    "stated_to": str(row[17]) if row[17] is not None else "",
                    "country": str(row[18] or ""),
                    "together": "true" if row[19] else "false",
                },
                source_record_id={"stop_id": sid},
                source_revision={"v": "1"},
            )
            yield EdgeFact(
                src=f"provrec:{rid}",
                dst=snid,
                edge_type="record_has_stop",
                attrs={"step": str(row[2]), "status": str(row[4] or "unresolved")},
                source_record_id={"stop_id": sid},
                source_revision={"v": "1"},
            )
            if pid and pid in valid_places:
                yield EdgeFact(
                    src=snid,
                    dst=f"provplace:{pid}",
                    edge_type="stop_at_place",
                    attrs={"layer": str(row[3] or "")},
                    source_record_id={"stop_id": sid},
                    source_revision={"v": "1"},
                )


def stream_findings(pg: psycopg.Connection) -> Iterator[NodeFact | EdgeFact]:
    valid_recs = {r[0] for r in pg.execute("SELECT id FROM verso_serve.records").fetchall()}
    for fid, ckey, art, title, artist, summary, body_raw in pg.execute(
        "SELECT id, check_key, artifact, title, artist, summary, body FROM verso_serve.findings ORDER BY id"
    ).fetchall():
        fnid = f"concord:{fid}"
        bstr = json.dumps(body_raw, ensure_ascii=False) if isinstance(body_raw, dict) else str(body_raw or "{}")
        yield NodeFact(
            node_id=fnid,
            subtype="concord_finding",
            attrs={
                "finding_id": str(fid),
                "check_key": str(ckey or ""),
                "artifact": str(art or ""),
                "title": str(title or fid)[:500],
                "artist": str(artist or "")[:300],
                "summary": str(summary or "")[:1000],
                "body_json": bstr,
            },
            source_record_id={"finding_id": str(fid)},
            source_revision={"sha": _sha16(bstr)},
        )
    for fid, rid, pos in pg.execute(
        "SELECT finding, record_id, position FROM verso_serve.finding_records ORDER BY finding, position"
    ).fetchall():
        if str(rid) in valid_recs:
            yield EdgeFact(
                src=f"concord:{fid}",
                dst=f"provrec:{rid}",
                edge_type="finding_references_record",
                attrs={"position": str(pos)},
                source_record_id={"finding_ref": f"{fid}|{rid}|{pos}"},
                source_revision={"v": "1"},
            )


def stream_actors_and_claims(pg: psycopg.Connection) -> Iterator[NodeFact | EdgeFact]:
    valid_recs = {r[0] for r in pg.execute("SELECT id FROM verso_serve.records").fetchall()}
    kinds_by_actor: dict[str, list[str]] = {}
    for aid, akind in pg.execute("SELECT DISTINCT actor_id, kind FROM verso_serve.actor_kinds").fetchall():
        kinds_by_actor.setdefault(str(aid), []).append(str(akind))

    valid_actors: set[str] = set()
    for aid, lbl, ekind in pg.execute("SELECT id, label, entity_kind FROM verso_serve.actors ORDER BY id").fetchall():
        aid_s = str(aid)
        valid_actors.add(aid_s)
        yield NodeFact(
            node_id=f"provactor:{aid_s}",
            subtype="provenance_actor",
            attrs={
                "actor_id": aid_s,
                "label": str(lbl or aid_s)[:300],
                "entity_kind": str(ekind or "unknown"),
                "kinds_json": json.dumps(sorted(kinds_by_actor.get(aid_s, [])), ensure_ascii=False),
            },
            source_record_id={"actor_id": aid_s},
            source_revision={"v": "1"},
        )

    valid_events: set[str] = set()
    with pg.cursor(name="akmon_migrate_claims_cur") as cur:
        cur.itersize = 10_000
        cur.execute(
            """
            SELECT ec.id, ec.evidence_id, ce.record_id, ce.source_family, ce.locator,
                   ce.reading, ce.reading_sha256, ce.public_excerpt, ce.graph_public,
                   ec.kind, ec.stance, ec.duress, ec.attributed_to, ec.date_words,
                   ec.y0, ec.y1, ec.source_order,
                   coalesce(es.subject_key, 'primary'), coalesce(es.description, ''), coalesce(es.unit, 'object')
            FROM verso_serve.event_claims ec
            JOIN verso_serve.claim_evidence ce ON ce.id = ec.evidence_id
            LEFT JOIN verso_serve.event_subjects es ON es.event_id = ec.id
            ORDER BY ec.id
            """
        )
        for r in cur:
            ecid, evid, rid = str(r[0]), str(r[1]), str(r[2])
            if rid not in valid_recs or ecid in valid_events:
                continue
            valid_events.add(ecid)
            cnid = f"evclaim:{ecid}"
            yield NodeFact(
                node_id=cnid,
                subtype="event_claim",
                attrs={
                    "event_id": ecid,
                    "evidence_id": evid,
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
                    "subject_key": str(r[17] or "primary"),
                    "subject_description": str(r[18] or "")[:400],
                    "unit": str(r[19] or "object"),
                },
                source_record_id={"event_id": ecid},
                source_revision={"sha": str(r[6] or "1")[:16]},
            )
            yield EdgeFact(
                src=cnid,
                dst=f"provrec:{rid}",
                edge_type="claim_documented_in",
                attrs={"source_family": str(r[3] or ""), "locator": str(r[4] or "")},
                source_record_id={"event_id": ecid},
                source_revision={"v": "1"},
            )

    with pg.cursor(name="akmon_migrate_parties_cur") as cur:
        cur.itersize = 10_000
        cur.execute(
            "SELECT id, event_id, actor_id, role, written, stance FROM verso_serve.event_parties WHERE actor_id IS NOT NULL ORDER BY id"
        )
        for pid, ecid, aid, role, written, stance in cur:
            ecid_s, aid_s = str(ecid), str(aid)
            if ecid_s in valid_events and aid_s in valid_actors:
                yield EdgeFact(
                    src=f"provactor:{aid_s}",
                    dst=f"evclaim:{ecid_s}",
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


def stream_links_and_works(pg: psycopg.Connection) -> Iterator[NodeFact | EdgeFact]:
    valid_recs = {r[0] for r in pg.execute("SELECT id FROM verso_serve.records").fetchall()}
    valid_places = {r[0] for r in pg.execute("SELECT id FROM verso_serve.places").fetchall()}
    valid_actors = {r[0] for r in pg.execute("SELECT id FROM verso_serve.actors").fetchall()}
    valid_auths = {(r[0], r[1]) for r in pg.execute("SELECT scheme, external_id FROM verso_serve.authorities").fetchall()}

    # 1. Typed cross-source record_links
    for lid, a, b, ltype, ikind, ival, tier, disputed, why in pg.execute(
        """
        SELECT id, a, b, link_type, identifier_kind, identifier_value, tier, disputed, why
        FROM verso_serve.record_links ORDER BY id
        """
    ).fetchall():
        a_s, b_s = str(a), str(b)
        if a_s in valid_recs and b_s in valid_recs:
            yield EdgeFact(
                src=f"provrec:{a_s}",
                dst=f"provrec:{b_s}",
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

    # 2. Archival twin joins
    for a, b, jkind, why in pg.execute("SELECT a, b, kind, why FROM verso_serve.joins WHERE kind = 'twin'").fetchall():
        a_s, b_s = str(a), str(b)
        if a_s in valid_recs and b_s in valid_recs:
            yield EdgeFact(
                src=f"provrec:{a_s}",
                dst=f"provrec:{b_s}",
                edge_type="record_twin",
                attrs={"why": str(why or "")},
                source_record_id={"twin": f"{a_s}|{b_s}"},
                source_revision={"v": "1"},
            )

    # 3. Authority links (places/actors/records -> AuthorityEntity)
    for aid, sc, eid, act_id, pl_id, rec_id, basis, ev_uri, rev_state, expl in pg.execute(
        """
        SELECT id, scheme, external_id, actor_id, place_id, record_id,
               basis, evidence_uri, review_state, explanation
        FROM verso_serve.authority_links
        """
    ).fetchall():
        if (str(sc), str(eid)) not in valid_auths:
            continue
        src_nid = ""
        if pl_id and str(pl_id) in valid_places:
            src_nid = f"provplace:{pl_id}"
        elif act_id and str(act_id) in valid_actors:
            src_nid = f"provactor:{act_id}"
        elif rec_id and str(rec_id) in valid_recs:
            src_nid = f"provrec:{rec_id}"
        if src_nid:
            yield EdgeFact(
                src=src_nid,
                dst=f"authority:{sc}:{eid}",
                edge_type="linked_to_authority",
                attrs={
                    "link_id": str(aid),
                    "basis": str(basis or "curated_reference"),
                    "evidence_uri": str(ev_uri or ""),
                    "review_state": str(rev_state or "verified"),
                    "explanation": str(expl or ""),
                },
                source_record_id={"auth_link": str(aid)},
                source_revision={"v": "1"},
            )

    # 4. Visible & multi-record ProvenanceWorks + work_includes_record edges
    with pg.cursor(name="akmon_migrate_works_cur") as cur:
        cur.itersize = 10_000
        cur.execute(
            """
            SELECT id, is_work, title, artist, artist_note, primary_kind, kind_label,
                   record_ids, source_kinds, place_ids, place_kinds,
                   primary_place_id, primary_place_name, held_now, held_id, held_name,
                   min_year, max_year, has_image, picture_file, has_differs, differs_checks, refs
            FROM verso_serve.works
            WHERE is_work = TRUE OR array_length(record_ids, 1) > 1
            ORDER BY id
            """
        )
        for r in cur:
            wid = str(r[0])
            wnid = f"provwork:{wid}"
            rids = [str(x) for x in (r[7] or [wid])]
            yield NodeFact(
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
            for mid in rids:
                if mid in valid_recs:
                    yield EdgeFact(
                        src=wnid,
                        dst=f"provrec:{mid}",
                        edge_type="work_includes_record",
                        attrs={"primary": "true" if mid == wid else "false"},
                        source_record_id={"work_member": f"{wid}|{mid}"},
                        source_revision={"v": "1"},
                    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest/migrate the full Verso KB into Akmon Chronos graph and publish a generation.")
    parser.add_argument("--dsn", required=True, help="PostgreSQL DSN with Akmon schema migrated")
    parser.add_argument("--raw-root", type=Path, help="Raw provenance records root for adapter ingestion")
    parser.add_argument("--ingest", default="", help="Comma-separated adapters: knoedler,belgium_looted,agorha,mkg_hamburg,reference_kb,met_openaccess,cleveland_openaccess,aic_openaccess,smk_public_domain,rkd_collectors")
    parser.add_argument("--ingest-visual-candidates", type=Path, default=None, help="JSONL of geometrically verified visual candidates to ingest into Akmon as visual_candidate edges")
    parser.add_argument("--migrate-from-serving", action="store_true", help="Migrate all Verso KB entities & edges into Akmon Chronos graph")
    parser.add_argument("--phases", default="places,authorities,legal,records,stops,findings,actors,links_works", help="Phases to run")
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    parser.add_argument("--publish", action="store_true", help="Checkpoint an immutable published Akmon generation")
    parser.add_argument("--branch", default="default")
    args = parser.parse_args()

    t0 = time.monotonic()
    cat_ver = _active_catalog_version_id(args.dsn)
    print(f"[akmon-kb] Connected (active catalog_version_id={cat_ver})", flush=True)

    store = ChronosGraphStore.connect(args.dsn, backend="interval", ensure_schema=True)
    store._catalog_version_id = cat_ver
    summary: dict[str, Any] = {}
    try:
        if args.ingest:
            wanted = {s.strip() for s in args.ingest.split(",") if s.strip()}
            adapter_map = {
                "knoedler": lambda: KnoedlerSource(deployment="provenance", raw_root=args.raw_root),
                "belgium_looted": lambda: BelgiumLootedSource(deployment="provenance", raw_root=args.raw_root),
                "agorha": lambda: AgorhaSource(deployment="provenance", raw_root=args.raw_root),
                "mkg_hamburg": lambda: MkgHamburgSource(deployment="provenance", raw_root=args.raw_root),
                "reference_kb": lambda: ReferenceKbSource(deployment="provenance", reference_dir=HERE / "reference"),
                "met_openaccess": lambda: MetOpenAccessSource(deployment="provenance", raw_root=args.raw_root),
                "cleveland_openaccess": lambda: ClevelandOpenAccessSource(deployment="provenance", raw_root=args.raw_root),
                "aic_openaccess": lambda: AicOpenAccessSource(deployment="provenance", raw_root=args.raw_root),
                "smk_public_domain": lambda: SmkPublicDomainSource(deployment="provenance", raw_root=args.raw_root),
                "rkd_collectors": lambda: RkdCollectorsSource(deployment="provenance", raw_root=args.raw_root),
                "diplomatie_209sup": lambda: Diplomatie209SupSource(deployment="provenance", raw_root=args.raw_root),
                "lexikon_provenienzforschung": lambda: LexikonAuthoritySource(deployment="provenance", raw_root=args.raw_root),
                "pinakothek_bstgs": lambda: PinakothekBstgsSource(deployment="provenance", raw_root=args.raw_root),
                "rijksmuseum_lido": lambda: RijksmuseumLidoSource(deployment="provenance", raw_root=args.raw_root),
                "smithsonian_archives": lambda: SmithsonianArchivesSource(deployment="provenance", raw_root=args.raw_root),
                "arco_iccd": lambda: ArcoIccdArtSource(deployment="provenance", raw_root=args.raw_root),
            }
            for key in wanted:
                if key not in adapter_map:
                    raise SystemExit(f"Unknown adapter: {key}")
                adapter = adapter_map[key]()
                srun = adapter.run(f"run:{key}")
                summary[f"adapter:{key}"] = _apply_stream(
                    store, srun.facts, source=adapter.name, label=key, branch=args.branch, batch_size=args.batch_size
                )

        if args.migrate_from_serving:
            phases = [p.strip() for p in args.phases.split(",") if p.strip()]
            with psycopg.connect(args.dsn) as read_pg:
                if "places" in phases:
                    summary["places"] = _apply_stream(
                        store, stream_places(read_pg), source="system:verso_places", label="places", branch=args.branch, batch_size=args.batch_size
                    )
                if "authorities" in phases:
                    summary["authorities"] = _apply_stream(
                        store, stream_authorities(read_pg), source="system:verso_authorities", label="authorities", branch=args.branch, batch_size=args.batch_size
                    )
                if "legal" in phases:
                    summary["legal"] = _apply_stream(
                        store, stream_legal(read_pg), source="system:verso_legal", label="legal", branch=args.branch, batch_size=args.batch_size
                    )
                if "records" in phases:
                    summary["records"] = _apply_stream(
                        store, stream_records(read_pg), source="system:verso_records", label="records", branch=args.branch, batch_size=args.batch_size
                    )
                if "stops" in phases:
                    summary["stops"] = _apply_stream(
                        store, stream_stops(read_pg), source="system:verso_stops", label="stops", branch=args.branch, batch_size=args.batch_size
                    )
                if "findings" in phases:
                    summary["findings"] = _apply_stream(
                        store, stream_findings(read_pg), source="system:verso_findings", label="findings", branch=args.branch, batch_size=args.batch_size
                    )
                if "actors" in phases:
                    summary["actors"] = _apply_stream(
                        store, stream_actors_and_claims(read_pg), source="system:verso_actors", label="actors", branch=args.branch, batch_size=args.batch_size
                    )
                if "links_works" in phases:
                    summary["links_works"] = _apply_stream(
                        store, stream_links_and_works(read_pg), source="system:verso_links_works", label="links_works", branch=args.branch, batch_size=args.batch_size
                    )

        if args.ingest_visual_candidates and args.ingest_visual_candidates.is_file():
            vis_edges: list[EdgeFact] = []
            for line in args.ingest_visual_candidates.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                row = json.loads(line)
                a_id = f"provrec:{row['a_record_id']}"
                b_id = f"provrec:{row['b_record_id']}"
                src_n, dst_n = (a_id, b_id) if a_id < b_id else (b_id, a_id)
                lid = f"vis:{_sha16(f'{src_n}|{dst_n}|visual_candidate')}"
                vis_edges.append(
                    EdgeFact(
                        src=src_n,
                        dst=dst_n,
                        edge_type="visual_candidate",
                        attrs={
                            "link_id": lid,
                            "identifier_kind": "visual_geometry",
                            "identifier_value": f"inliers:{row.get('inliers', 0)}",
                            "tier": "visual_review",
                            "review_state": "unreviewed",
                            "disputed": "false",
                            "why": str(row.get("public_why") or "Multi-vector visual + geometric keypoint candidate — awaiting side-by-side researcher review"),
                        },
                        source_record_id={"link_id": lid},
                        source_revision={"v": "1"},
                    )
                )
            summary["visual_candidates"] = _apply_stream(
                store, vis_edges, source="system:verso_visual_pilot", label="visual_candidates",
                branch=args.branch, batch_size=args.batch_size, strict_endpoints=True,
            )

        if args.publish:
            gen_id = store.checkpoint_generation(
                deployment_name="provenance",
                branch=args.branch,
                catalog_version_id=cat_ver,
                status="published",
                metadata={"source": "akmon_kb_store", "summary": summary},
            )
            # Materialize Akmon effective-attribute overlay marker so MCP expand/inspect/filter
            # can read this generation cleanly without overlay_generation_unmaterialized.
            from okg.substrate.attributes import materialize_effective_attributes_for_generation

            with psycopg.connect(args.dsn) as mconn:
                ov = materialize_effective_attributes_for_generation(mconn, generation_id=gen_id)
                summary["overlay_materialization"] = ov
            print(f"[akmon-kb] PUBLISHED Akmon generation: {gen_id} (overlay={ov.get('reason')}, total elapsed {time.monotonic()-t0:.1f}s)", flush=True)
            summary["published_generation_id"] = gen_id
    finally:
        store.close()

    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
