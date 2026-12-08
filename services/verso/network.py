"""Movement and actor-place network queries over Verso's read-only places and records SQLite export."""
from __future__ import annotations

import collections
from typing import Any, Optional

from . import placemap as PM
from . import workbench as W


def build_place_network(
    place_store: PM.PlaceStore,
    record_store: W.RecordStore,
    *,
    y0: Optional[int] = None,
    y1: Optional[int] = None,
    layer: Optional[str] = None,
    kind: Optional[str] = None,
    limit: int = 100,
) -> dict[str, Any]:
    """Compute a directed movement network (place -> next place) across provenance stops.

    Only consecutive placed stops within the same record (or joined work) are connected when
    both stops fall inside the requested filters. Undocumented gaps are never bridged into
    fabricated edges; each edge returns the supporting record count and sample record IDs.
    """
    if not place_store.available() or not record_store.available():
        return {"nodes": [], "edges": [], "summary": {"nodes": 0, "edges": 0, "records": 0}}

    pdb = place_store.db()
    rdb = record_store.db()
    places = {
        row["id"]: {
            "id": row["id"],
            "name": row["name"],
            "kind": row["kind"],
            "country": row["country"],
            "lat": row["lat"],
            "lon": row["lon"],
            "records": 0,
            "in_weight": 0,
            "out_weight": 0,
        }
        for row in pdb.execute("select id, name, kind, country, lat, lon from places").fetchall()
    }

    rec_kinds = {
        row["id"]: row["kind"]
        for row in rdb.execute("select id, kind from records").fetchall()
    }

    clauses = ["status = 'placed'", "place_id is not null"]
    params: list[Any] = []
    if layer:
        clauses.append("layer = ?")
        params.append(layer)
    if y0 is not None:
        clauses.append("(y1 is null or y1 >= ?)")
        params.append(y0)
    if y1 is not None:
        clauses.append("(y0 is null or y0 <= ?)")
        params.append(y1)

    sql = (
        "select record_id, step, layer, place_id, y0, y1 "
        f"from stops where {' and '.join(clauses)} "
        "order by record_id, step"
    )
    rows = pdb.execute(sql, params).fetchall()

    by_record: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for row in rows:
        rid = row["record_id"]
        if kind and rec_kinds.get(rid) != kind:
            continue
        if row["place_id"] not in places:
            continue
        by_record[rid].append(dict(row))

    place_records: dict[str, set[str]] = collections.defaultdict(set)
    edge_records: dict[tuple[str, str], list[str]] = collections.defaultdict(list)

    for rid, stops in by_record.items():
        prev_pid: Optional[str] = None
        for stop in stops:
            pid = stop["place_id"]
            place_records[pid].add(rid)
            if prev_pid is not None and prev_pid != pid:
                edge_records[(prev_pid, pid)].append(rid)
            prev_pid = pid

    edges: list[dict[str, Any]] = []
    for (src, dst), rids in sorted(edge_records.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        unique_rids = list(dict.fromkeys(rids))
        places[src]["out_weight"] += len(unique_rids)
        places[dst]["in_weight"] += len(unique_rids)
        edges.append({
            "source": src,
            "target": dst,
            "weight": len(unique_rids),
            "sample_records": unique_rids[:5],
        })

    active_nodes = []
    for pid, meta in places.items():
        count = len(place_records.get(pid, ()))
        if count > 0:
            meta["records"] = count
            active_nodes.append(meta)

    active_nodes.sort(key=lambda n: (-n["records"], -(n["in_weight"] + n["out_weight"]), n["id"]))
    kept_nodes = active_nodes[:limit]
    kept_ids = {n["id"] for n in kept_nodes}
    kept_edges = [e for e in edges if e["source"] in kept_ids and e["target"] in kept_ids][: limit * 2]

    return {
        "nodes": kept_nodes,
        "edges": kept_edges,
        "summary": {
            "nodes": len(kept_nodes),
            "edges": len(kept_edges),
            "records": len(by_record),
            "filters": {"y0": y0, "y1": y1, "layer": layer, "kind": kind},
        },
    }
