"""Movement and actor-place network queries over Verso's read-only places and records SQLite export."""
from __future__ import annotations

import collections
import threading
from typing import Any, Optional

from . import placemap as PM
from . import workbench as W

_CACHE_LOCK = threading.Lock()
_CACHE_MAX = 64


def _matching_record_ids(record_store: W.RecordStore, kind: str) -> set[str]:
    """Return record IDs matching ``kind`` using an indexed lookup (cached per store)."""
    cache = getattr(record_store, "_kind_id_cache", None)
    if cache is None:
        cache = {}
        setattr(record_store, "_kind_id_cache", cache)
    with _CACHE_LOCK:
        if kind in cache:
            return cache[kind]
    rdb = record_store.db()
    ids = {row[0] for row in rdb.execute("select id from records where kind = ?", (kind,)).fetchall()}
    with _CACHE_LOCK:
        cache[kind] = ids
    return ids


def build_place_network(
    place_store: PM.PlaceStore,
    record_store: W.RecordStore,
    *,
    y0: Optional[int] = None,
    y1: Optional[int] = None,
    layer: Optional[str] = None,
    kind: Optional[str] = None,
    focus: Optional[str] = None,
    limit: int = 100,
) -> dict[str, Any]:
    """Compute a directed movement network (place -> next place) across provenance stops.

    Only consecutive placed stops within the same record (or joined work) are connected when
    both stops fall inside the requested filters. Undocumented gaps are never bridged into
    fabricated edges; each edge returns the supporting record count and sample record IDs.
    """
    if not place_store.available() or not record_store.available():
        return {"nodes": [], "edges": [], "summary": {"nodes": 0, "edges": 0, "records": 0}}

    if getattr(place_store, "is_pg", False):
        return place_store.network(y0=y0, y1=y1, layer=layer, kind=kind, focus=focus, limit=limit)  # type: ignore[attr-defined]

    cache_key = (y0, y1, layer or "", kind or "", focus or "", limit)
    net_cache: dict[tuple[Any, ...], dict[str, Any]] | None = getattr(place_store, "_network_cache", None)
    if net_cache is None:
        net_cache = {}
        setattr(place_store, "_network_cache", net_cache)
    with _CACHE_LOCK:
        cached = net_cache.get(cache_key)
    if cached is not None:
        return cached

    pdb = place_store.db()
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

    allowed_ids: set[str] | None = _matching_record_ids(record_store, kind) if kind else None

    # Read ALL stops per record in step order so unresolved or filtered-out middle stops
    # break adjacency instead of fabricating an A -> B edge across an undocumented gap.
    rows = pdb.execute(
        "select record_id, status, place_id, layer, y0, y1 from stops order by record_id, step"
    ).fetchall()

    place_records: dict[str, set[str]] = collections.defaultdict(set)
    edge_records: dict[tuple[str, str], list[str]] = collections.defaultdict(list)
    matched_records: set[str] = set()

    cur_rid: Optional[str] = None
    prev_pid: Optional[str] = None
    for row in rows:
        rid, st, pid, row_layer, ry0, ry1 = row[0], row[1], row[2], row[3], row[4], row[5]
        if allowed_ids is not None and rid not in allowed_ids:
            continue
        if rid != cur_rid:
            cur_rid = rid
            prev_pid = None

        in_window = (
            st == "placed"
            and pid is not None
            and pid in places
            and (not layer or row_layer == layer)
            and (y0 is None or ry1 is None or ry1 >= y0)
            and (y1 is None or ry0 is None or ry0 <= y1)
        )
        if not in_window:
            # An unresolved or out-of-window stop breaks consecutive adjacency.
            prev_pid = None
            continue

        matched_records.add(rid)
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
    if focus:
        focus_edges = [e for e in edges if e["source"] == focus or e["target"] == focus][: limit * 2]
        touch_ids = {focus} | {e["source"] for e in focus_edges} | {e["target"] for e in focus_edges}
        kept_nodes = [n for n in active_nodes if n["id"] in touch_ids]
        kept_ids = {n["id"] for n in kept_nodes}
        kept_edges = [e for e in focus_edges if e["source"] in kept_ids and e["target"] in kept_ids]
    else:
        kept_nodes = active_nodes[:limit]
        kept_ids = {n["id"] for n in kept_nodes}
        kept_edges = [e for e in edges if e["source"] in kept_ids and e["target"] in kept_ids][: limit * 2]

    result = {
        "nodes": kept_nodes,
        "edges": kept_edges,
        "summary": {
            "nodes": len(kept_nodes),
            "edges": len(kept_edges),
            "records": len(matched_records),
            "filters": {"y0": y0, "y1": y1, "layer": layer, "kind": kind, "focus": focus},
        },
    }
    with _CACHE_LOCK:
        if len(net_cache) >= _CACHE_MAX:
            net_cache.clear()
        net_cache[cache_key] = result
    return result
