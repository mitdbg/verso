"""Indexed Akmon Chronos ontology query service for Verso dossiers and directories.

Surfaces the 8.84M-edge canonical ontology (Person, Organization, Collection,
SaleEvent, ArchivalUnit, AuthorityEntity, LegalFramework, and exact cross-record
links) via fast, indexed queries on Akmon's Chronos tables, joined with
``verso_serve.records`` for titles, artists, sources, and thumbnails.

Epistemic invariants strictly preserved:
- Never exposes raw numeric similarity scores or auto-merges fuzzy/visual leads.
- Never assigns flat perpetrator/victim accusation labels; roles stay source-attributed.
- Only surfaces LegalFramework citations where an explicit ``cites_framework`` edge exists.
"""
from __future__ import annotations

import collections
import re
import threading
import time
import unicodedata
from typing import Any

_IDENT_RE = re.compile(r"^[a-z0-9_]+$")

_TABLES_LOCK = threading.Lock()
_TABLES_CACHE: tuple[str, str] | None = None

_COLLECTIONS_LOCK = threading.Lock()
_COLLECTIONS_CACHE: dict[str, Any] = {"at": 0.0, "items": None, "kinds": None}
_COLLECTIONS_TTL = 300.0

_SALES_LOCK = threading.Lock()
_SALES_CACHE: dict[str, Any] = {"at": 0.0, "items": None, "cities": None, "houses": None, "nazi_era_total": 0}
_SALES_TTL = 300.0

EXACT_LINK_TYPES = (
    "same_goupil_object",
    "same_accession_number",
    "same_lostart_id",
    "same_jdp_number",
)

EXACT_LINK_LABELS: dict[str, str] = {
    "same_goupil_object": "Shared Goupil object ID",
    "same_accession_number": "Shared museum accession number",
    "same_lostart_id": "Shared LostArt ID",
    "same_jdp_number": "Shared Jeu de Paume / ERR number",
}

ENTITY_DISCLAIMER = (
    "Structured connections derived from source-attributed archival and museum records. "
    "Graph links reflect original catalogue wording and never constitute a legal determination."
)


def _fold(text: str) -> str:
    norm = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(ch for ch in norm if not unicodedata.combining(ch))


def _chronos_tables(conn: Any) -> tuple[str, str] | None:
    """Auto-discover active Akmon Chronos node & edge interval tables (cached)."""
    global _TABLES_CACHE
    with _TABLES_LOCK:
        if _TABLES_CACHE is not None:
            return _TABLES_CACHE
    nrow = conn.execute(
        """
        SELECT tablename FROM pg_tables
        WHERE schemaname = 'public'
          AND tablename ~ '^_chronos_.*_okg_graph_nodes_[0-9a-f]+$'
        ORDER BY tablename DESC LIMIT 1
        """
    ).fetchone()
    erow = conn.execute(
        """
        SELECT tablename FROM pg_tables
        WHERE schemaname = 'public'
          AND tablename ~ '^_chronos_.*_okg_graph_edges_[0-9a-f]+$'
        ORDER BY tablename DESC LIMIT 1
        """
    ).fetchone()
    if not nrow or not erow:
        return None
    ntbl = str(nrow["tablename"])
    etbl = str(erow["tablename"])
    if not (_IDENT_RE.match(ntbl) and _IDENT_RE.match(etbl)):
        return None
    with _TABLES_LOCK:
        _TABLES_CACHE = (ntbl, etbl)
    return ntbl, etbl


def _fetch_nodes(conn: Any, ntbl: str, node_ids: list[str]) -> dict[str, dict[str, Any]]:
    uniq = list(dict.fromkeys(n for n in node_ids if n))
    if not uniq:
        return {}
    rows = conn.execute(
        f"""
        SELECT DISTINCT ON (node_id) node_id, subtype, attrs
        FROM public.{ntbl}
        WHERE deleted = FALSE AND node_id = ANY(%s)
        ORDER BY node_id, live_lo DESC
        """,
        (uniq,),
    ).fetchall()
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        out[str(r["node_id"])] = {
            "node_id": str(r["node_id"]),
            "subtype": str(r["subtype"] or ""),
            "attrs": r["attrs"] if isinstance(r["attrs"], dict) else {},
        }
    return out


def _first_picture(images: Any) -> dict[str, str] | None:
    if not isinstance(images, list):
        return None
    for im in images:
        if not isinstance(im, dict):
            continue
        f = str(im.get("file") or "").strip()
        u = str(im.get("url") or "").strip()
        if f:
            return {"file": f, "url": u}
        if u:
            return {"file": "", "url": u}
    return None


def _enrich_records(conn: Any, record_ids: list[str]) -> dict[str, dict[str, Any]]:
    uniq = list(dict.fromkeys(r for r in record_ids if r))
    if not uniq:
        return {}
    rows = conn.execute(
        """
        SELECT id, kind, title, artist,
               source->>'name' AS source_name,
               source->>'ref' AS ref,
               body->'images' AS images
        FROM verso_serve.records
        WHERE id = ANY(%s)
        """,
        (uniq,),
    ).fetchall()
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        pic = _first_picture(r["images"])
        out[str(r["id"])] = {
            "id": str(r["id"]),
            "kind": str(r["kind"] or ""),
            "title": str(r["title"] or r["id"]),
            "artist": str(r["artist"] or ""),
            "source_name": str(r["source_name"] or ""),
            "ref": str(r["ref"] or ""),
            "picture_file": pic["file"] if pic else "",
            "picture_url": pic["url"] if pic else "",
        }
    return out


def _clean_slug(raw: str, prefix: str) -> str:
    s = raw.strip()
    if s.startswith(prefix):
        s = s[len(prefix):]
    return s


# ---------------------------------------------------------------------------
# 1. Per-Record / Per-Work Graph Neighborhood (/records/{id}/graph-context)
# ---------------------------------------------------------------------------

def get_record_graph_context(pool: Any, record_id: str) -> dict[str, Any]:
    """Return 1-hop structured ontology connections for a record or work dossier."""
    rid = (record_id or "").strip()
    empty: dict[str, Any] = {
        "record_id": rid,
        "available": False,
        "artists": [],
        "holding_orgs": [],
        "collections": [],
        "sales": [],
        "archival_units": [],
        "classifications": [],
        "legal_frameworks": [],
        "exact_links": [],
        "total_connections": 0,
    }
    if not rid or pool is None:
        return empty

    with pool.connection() as conn:
        tables = _chronos_tables(conn)
        if tables is None:
            return empty
        ntbl, etbl = tables

        # Expand work_id into its member record_ids (capped at 16) so multi-record dossiers
        # show the unified ontology neighborhood across all their joined source records.
        member_rids = [rid]
        wrow = conn.execute(
            "SELECT record_ids FROM verso_serve.works WHERE id = %s",
            (rid,),
        ).fetchone()
        if wrow and wrow["record_ids"]:
            for m in wrow["record_ids"][:16]:
                ms = str(m)
                if ms not in member_rids:
                    member_rids.append(ms)

        src_nids = [f"provrec:{m}" for m in member_rids]
        src_set = set(src_nids)

        out_edges = conn.execute(
            f"""
            SELECT src, dst, edge_type, attrs
            FROM public.{etbl}
            WHERE deleted = FALSE
              AND src = ANY(%s)
              AND edge_type = ANY(%s)
            LIMIT 400
            """,
            (
                src_nids,
                [
                    "attributed_to",
                    "held_by",
                    "in_collection",
                    "lot_in_sale",
                    "record_in_unit",
                    "classified_as",
                    "cites_framework",
                    *EXACT_LINK_TYPES,
                ],
            ),
        ).fetchall()

        in_exact = conn.execute(
            f"""
            SELECT src, dst, edge_type, attrs
            FROM public.{etbl}
            WHERE deleted = FALSE
              AND dst = ANY(%s)
              AND edge_type = ANY(%s)
            LIMIT 80
            """,
            (src_nids, list(EXACT_LINK_TYPES)),
        ).fetchall()

        target_nids: list[str] = []
        exact_peer_rids: list[str] = []
        for e in out_edges:
            et = str(e["edge_type"])
            dst = str(e["dst"])
            if et in EXACT_LINK_TYPES:
                if dst not in src_set and dst.startswith("provrec:"):
                    exact_peer_rids.append(dst.removeprefix("provrec:"))
            else:
                target_nids.append(dst)
        for e in in_exact:
            src = str(e["src"])
            if src not in src_set and src.startswith("provrec:"):
                exact_peer_rids.append(src.removeprefix("provrec:"))

        nodes = _fetch_nodes(conn, ntbl, target_nids)
        peer_recs = _enrich_records(conn, exact_peer_rids[:40])

        # Also check ULAN/Lexikon authorities for linked artists so RecordPage can show authority badges
        artist_nids = [nid for nid in target_nids if nid.startswith("person:")]
        artist_auths: dict[str, list[dict[str, str]]] = collections.defaultdict(list)
        if artist_nids:
            aedges = conn.execute(
                f"""
                SELECT src, dst FROM public.{etbl}
                WHERE deleted = FALSE AND src = ANY(%s) AND edge_type = 'linked_to_authority'
                LIMIT 60
                """,
                (list(dict.fromkeys(artist_nids)),),
            ).fetchall()
            auth_nids = [str(ae["dst"]) for ae in aedges]
            auth_nodes = _fetch_nodes(conn, ntbl, auth_nids)
            for ae in aedges:
                an = auth_nodes.get(str(ae["dst"]))
                if an:
                    a = an["attrs"]
                    artist_auths[str(ae["src"])].append({
                        "scheme": str(a.get("scheme") or ""),
                        "external_id": str(a.get("external_id") or ""),
                        "uri": str(a.get("canonical_uri") or ""),
                    })

        artists_map: dict[str, dict[str, Any]] = {}
        orgs_map: dict[str, dict[str, Any]] = {}
        colls_map: dict[str, dict[str, Any]] = {}
        sales_map: dict[str, dict[str, Any]] = {}
        units_map: dict[str, dict[str, Any]] = {}
        class_map: dict[str, dict[str, Any]] = {}
        fw_map: dict[str, dict[str, Any]] = {}
        exact_map: dict[tuple[str, str], dict[str, Any]] = {}

        for e in out_edges:
            et = str(e["edge_type"])
            dst = str(e["dst"])
            eattrs = e["attrs"] if isinstance(e["attrs"], dict) else {}
            if et == "attributed_to" and dst in nodes:
                a = nodes[dst]["attrs"]
                slug = _clean_slug(dst, "person:")
                artists_map.setdefault(dst, {
                    "id": dst,
                    "slug": slug,
                    "name": str(a.get("canonical_name") or slug),
                    "qualifier": str(eattrs.get("qualifier") or "by"),
                    "authorities": artist_auths.get(dst, [])[:3],
                })
            elif et == "held_by" and dst in nodes:
                a = nodes[dst]["attrs"]
                slug = _clean_slug(dst, "org:")
                orgs_map.setdefault(dst, {
                    "id": dst,
                    "slug": slug,
                    "name": str(a.get("canonical_name") or slug),
                    "org_kind": str(a.get("org_kind") or "organization"),
                })
            elif et == "in_collection" and dst in nodes:
                a = nodes[dst]["attrs"]
                slug = _clean_slug(dst, "collection:")
                colls_map.setdefault(dst, {
                    "id": dst,
                    "slug": slug,
                    "name": str(a.get("name") or slug),
                    "kind": str(a.get("collection_kind") or "collection"),
                })
            elif et == "lot_in_sale" and dst in nodes:
                a = nodes[dst]["attrs"]
                slug = _clean_slug(dst, "sale_event:")
                sales_map.setdefault(dst, {
                    "id": dst,
                    "slug": slug,
                    "title": str(a.get("title") or f"Sale {slug}"),
                    "auction_house": str(a.get("auction_house") or ""),
                    "date": str(a.get("sale_date") or a.get("year") or ""),
                    "city": str(a.get("city") or ""),
                })
            elif et == "record_in_unit" and dst in nodes:
                a = nodes[dst]["attrs"]
                slug = _clean_slug(dst, "archival_unit:")
                units_map.setdefault(dst, {
                    "id": dst,
                    "slug": slug,
                    "title": str(a.get("title") or slug),
                    "unit_kind": str(a.get("unit_kind") or "archival_unit"),
                })
            elif et == "classified_as" and dst in nodes:
                a = nodes[dst]["attrs"]
                class_map.setdefault(dst, {
                    "id": dst,
                    "code": str(a.get("external_id") or ""),
                    "label": str(a.get("preferred_label") or dst),
                    "uri": str(a.get("canonical_uri") or ""),
                })
            elif et == "cites_framework" and dst in nodes:
                a = nodes[dst]["attrs"]
                fw_map.setdefault(dst, {
                    "id": dst,
                    "doc_id": str(a.get("doc_id") or ""),
                    "title": str(a.get("title") or dst),
                    "jurisdiction": str(a.get("jurisdiction") or ""),
                })
            elif et in EXACT_LINK_TYPES and dst not in src_set and dst.startswith("provrec:"):
                prid = dst.removeprefix("provrec:")
                prec = peer_recs.get(prid)
                exact_map.setdefault((prid, et), {
                    "record_id": prid,
                    "title": prec["title"] if prec else prid,
                    "artist": prec["artist"] if prec else "",
                    "kind": prec["kind"] if prec else "",
                    "source_name": prec["source_name"] if prec else "",
                    "edge_type": et,
                    "label": EXACT_LINK_LABELS.get(et, et.replace("_", " ")),
                    "identifier_value": str(eattrs.get("identifier_value") or ""),
                })

        for e in in_exact:
            et = str(e["edge_type"])
            src = str(e["src"])
            if src in src_set or not src.startswith("provrec:"):
                continue
            prid = src.removeprefix("provrec:")
            eattrs = e["attrs"] if isinstance(e["attrs"], dict) else {}
            prec = peer_recs.get(prid)
            exact_map.setdefault((prid, et), {
                "record_id": prid,
                "title": prec["title"] if prec else prid,
                "artist": prec["artist"] if prec else "",
                "kind": prec["kind"] if prec else "",
                "source_name": prec["source_name"] if prec else "",
                "edge_type": et,
                "label": EXACT_LINK_LABELS.get(et, et.replace("_", " ")),
                "identifier_value": str(eattrs.get("identifier_value") or ""),
            })

        artists = list(artists_map.values())
        holding_orgs = list(orgs_map.values())
        collections_list = list(colls_map.values())
        sales = list(sales_map.values())
        archival_units = list(units_map.values())
        classifications = list(class_map.values())
        legal_frameworks = list(fw_map.values())
        exact_links = list(exact_map.values())[:30]

        total = (
            len(artists) + len(holding_orgs) + len(collections_list) + len(sales)
            + len(archival_units) + len(classifications) + len(legal_frameworks) + len(exact_links)
        )
        return {
            "record_id": rid,
            "available": True,
            "artists": artists,
            "holding_orgs": holding_orgs,
            "collections": collections_list,
            "sales": sales,
            "archival_units": archival_units,
            "classifications": classifications,
            "legal_frameworks": legal_frameworks,
            "exact_links": exact_links,
            "total_connections": total,
        }


# ---------------------------------------------------------------------------
# 2. Collections Directory & Dossier
# ---------------------------------------------------------------------------

def _load_collections_snapshot(pool: Any) -> tuple[list[dict[str, Any]], dict[str, int]]:
    now = time.monotonic()
    with _COLLECTIONS_LOCK:
        if _COLLECTIONS_CACHE["items"] is not None and now - _COLLECTIONS_CACHE["at"] < _COLLECTIONS_TTL:
            return _COLLECTIONS_CACHE["items"], _COLLECTIONS_CACHE["kinds"]

    with pool.connection() as conn:
        tables = _chronos_tables(conn)
        if tables is None:
            return [], {}
        ntbl, etbl = tables

        # Indexed scan on subtype='collection' (~7,803 rows)
        crows = conn.execute(
            f"""
            SELECT DISTINCT ON (node_id) node_id, attrs
            FROM public.{ntbl}
            WHERE deleted = FALSE AND subtype = 'collection'
            ORDER BY node_id, live_lo DESC
            """
        ).fetchall()

        # Indexed scan on edge_type='in_collection' (~48k edges) -> exact member count per collection
        cnt_rows = conn.execute(
            f"""
            SELECT dst, count(*) AS n
            FROM public.{etbl}
            WHERE deleted = FALSE AND edge_type = 'in_collection'
            GROUP BY dst
            """
        ).fetchall()
        counts = {str(r["dst"]): int(r["n"]) for r in cnt_rows}

        # Indexed scan on edge_type='owned_by' (~2k edges) -> owner node id
        own_rows = conn.execute(
            f"""
            SELECT src, dst
            FROM public.{etbl}
            WHERE deleted = FALSE AND edge_type = 'owned_by'
            """
        ).fetchall()
        owner_nids = list(dict.fromkeys(str(r["dst"]) for r in own_rows))
        owner_nodes = _fetch_nodes(conn, ntbl, owner_nids)
        owner_by_coll: dict[str, dict[str, str]] = {}
        for r in own_rows:
            cid = str(r["src"])
            oid = str(r["dst"])
            on = owner_nodes.get(oid)
            if on and cid not in owner_by_coll:
                oa = on["attrs"]
                otype = "organization" if oid.startswith("org:") else "person"
                owner_by_coll[cid] = {
                    "id": oid,
                    "type": otype,
                    "slug": _clean_slug(oid, "org:" if otype == "organization" else "person:"),
                    "name": str(oa.get("canonical_name") or oa.get("name") or oid),
                }

        items: list[dict[str, Any]] = []
        kinds_counter: collections.Counter[str] = collections.Counter()
        for r in crows:
            nid = str(r["node_id"])
            a = r["attrs"] if isinstance(r["attrs"], dict) else {}
            slug = _clean_slug(nid, "collection:")
            name = str(a.get("name") or slug).strip()
            ckind = str(a.get("collection_kind") or "private_collection")
            rc = counts.get(nid, 0)
            if rc <= 0:
                continue
            kinds_counter[ckind] += 1
            owner = owner_by_coll.get(nid)
            items.append({
                "id": nid,
                "slug": slug,
                "name": name,
                "kind": ckind,
                "err_code": str(a.get("err_code") or ""),
                "record_count": rc,
                "owner": owner,
                "_fold": _fold(f"{name} {slug} {owner['name'] if owner else ''}"),
            })

        items.sort(key=lambda x: (-x["record_count"], x["name"].lower()))
        kinds_dict = dict(kinds_counter.most_common())

    with _COLLECTIONS_LOCK:
        _COLLECTIONS_CACHE["at"] = time.monotonic()
        _COLLECTIONS_CACHE["items"] = items
        _COLLECTIONS_CACHE["kinds"] = kinds_dict
    return items, kinds_dict


def list_collections(
    pool: Any,
    *,
    q: str = "",
    kind: str = "",
    limit: int = 40,
    offset: int = 0,
) -> dict[str, Any]:
    if pool is None:
        return {"total": 0, "offset": offset, "limit": limit, "kinds": {}, "items": []}
    all_items, kinds_dict = _load_collections_snapshot(pool)
    qf = _fold(q.strip())
    k = kind.strip()
    filtered = all_items
    if k:
        filtered = [it for it in filtered if it["kind"] == k]
    if qf:
        terms = [t for t in qf.split() if t]
        filtered = [it for it in filtered if all(t in it["_fold"] for t in terms)]
    page = [
        {key: val for key, val in it.items() if key != "_fold"}
        for it in filtered[offset : offset + limit]
    ]
    return {
        "total": len(filtered),
        "all_total": len(all_items),
        "offset": offset,
        "limit": limit,
        "kinds": kinds_dict,
        "items": page,
    }


def get_collection_dossier(
    pool: Any,
    collection_id: str,
    *,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any] | None:
    if pool is None:
        return None
    slug = _clean_slug(collection_id, "collection:")
    nid = f"collection:{slug}"
    with pool.connection() as conn:
        tables = _chronos_tables(conn)
        if tables is None:
            return None
        ntbl, etbl = tables

        nodes = _fetch_nodes(conn, ntbl, [nid])
        node = nodes.get(nid)
        if node is None:
            return None
        attrs = node["attrs"]

        # Owners via owned_by
        own_edges = conn.execute(
            f"""
            SELECT dst, attrs FROM public.{etbl}
            WHERE deleted = FALSE AND src = %s AND edge_type = 'owned_by'
            LIMIT 10
            """,
            (nid,),
        ).fetchall()
        own_nodes = _fetch_nodes(conn, ntbl, [str(r["dst"]) for r in own_edges])
        owners: list[dict[str, Any]] = []
        for r in own_edges:
            oid = str(r["dst"])
            on = own_nodes.get(oid)
            if on:
                oa = on["attrs"]
                otype = "organization" if oid.startswith("org:") else "person"
                owners.append({
                    "id": oid,
                    "type": otype,
                    "slug": _clean_slug(oid, "org:" if otype == "organization" else "person:"),
                    "name": str(oa.get("canonical_name") or oa.get("name") or oid),
                })

        total_row = conn.execute(
            f"""
            SELECT count(*) AS n FROM public.{etbl}
            WHERE deleted = FALSE AND dst = %s AND edge_type = 'in_collection'
            """,
            (nid,),
        ).fetchone()
        total_records = int(total_row["n"]) if total_row else 0

        member_rows = conn.execute(
            f"""
            SELECT src FROM public.{etbl}
            WHERE deleted = FALSE AND dst = %s AND edge_type = 'in_collection'
            ORDER BY src
            LIMIT %s OFFSET %s
            """,
            (nid, limit, offset),
        ).fetchall()
        rids = list(dict.fromkeys(str(r["src"]).removeprefix("provrec:") for r in member_rows if str(r["src"]).startswith("provrec:")))
        rec_map = _enrich_records(conn, rids)
        records = [rec_map[r] for r in rids if r in rec_map]

        # Breakdown by source kind & artist across a sample of up to 400 member records
        sample_rows = conn.execute(
            f"""
            SELECT src FROM public.{etbl}
            WHERE deleted = FALSE AND dst = %s AND edge_type = 'in_collection'
            LIMIT 400
            """,
            (nid,),
        ).fetchall()
        sample_rids = list(dict.fromkeys(str(r["src"]).removeprefix("provrec:") for r in sample_rows if str(r["src"]).startswith("provrec:")))
        by_kind: dict[str, int] = {}
        top_artists: list[dict[str, Any]] = []
        if sample_rids:
            krows = conn.execute(
                "SELECT kind, count(*) AS n FROM verso_serve.records WHERE id = ANY(%s) GROUP BY kind ORDER BY n DESC",
                (sample_rids,),
            ).fetchall()
            by_kind = {str(r["kind"]): int(r["n"]) for r in krows}
            arows = conn.execute(
                """
                SELECT artist, count(*) AS n FROM verso_serve.records
                WHERE id = ANY(%s) AND coalesce(artist, '') <> ''
                GROUP BY artist ORDER BY n DESC, artist LIMIT 12
                """,
                (sample_rids,),
            ).fetchall()
            top_artists = [{"name": str(r["artist"]), "count": int(r["n"])} for r in arows]

        return {
            "collection": {
                "id": nid,
                "slug": slug,
                "name": str(attrs.get("name") or slug),
                "kind": str(attrs.get("collection_kind") or "private_collection"),
                "err_code": str(attrs.get("err_code") or ""),
                "note": str(attrs.get("note") or ""),
                "disclaimer": ENTITY_DISCLAIMER,
            },
            "owners": owners,
            "stats": {
                "records": total_records,
                "by_kind": by_kind,
                "sample_capped": total_records > 400,
            },
            "top_artists": top_artists,
            "records": {
                "total": total_records,
                "offset": offset,
                "limit": limit,
                "items": records,
            },
        }


# ---------------------------------------------------------------------------
# 3. Auction Sales (SaleEvent) Directory & Dossier
# ---------------------------------------------------------------------------

def _parse_year(val: Any) -> int | None:
    s = str(val or "").strip()
    m = re.search(r"\b(1[6-9]\d{2}|20[0-2]\d)\b", s)
    return int(m.group(1)) if m else None


def _load_sales_snapshot(pool: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], int]:
    now = time.monotonic()
    with _SALES_LOCK:
        if _SALES_CACHE["items"] is not None and now - _SALES_CACHE["at"] < _SALES_TTL:
            return (
                _SALES_CACHE["items"],
                _SALES_CACHE["cities"],
                _SALES_CACHE["houses"],
                int(_SALES_CACHE["nazi_era_total"]),
            )

    with pool.connection() as conn:
        tables = _chronos_tables(conn)
        if tables is None:
            return [], [], [], 0
        ntbl, etbl = tables

        srows = conn.execute(
            f"""
            SELECT DISTINCT ON (node_id) node_id, attrs
            FROM public.{ntbl}
            WHERE deleted = FALSE AND subtype = 'sale_event'
            ORDER BY node_id, live_lo DESC
            """
        ).fetchall()

        # Indexed lot_in_sale counts
        lrows = conn.execute(
            f"""
            SELECT dst, count(*) AS n
            FROM public.{etbl}
            WHERE deleted = FALSE AND edge_type = 'lot_in_sale'
            GROUP BY dst
            """
        ).fetchall()
        lot_counts = {str(r["dst"]): int(r["n"]) for r in lrows}

        items: list[dict[str, Any]] = []
        city_counts: collections.Counter[str] = collections.Counter()
        house_counts: collections.Counter[str] = collections.Counter()
        nazi_era_total = 0

        for r in srows:
            nid = str(r["node_id"])
            a = r["attrs"] if isinstance(r["attrs"], dict) else {}
            slug = _clean_slug(nid, "sale_event:")
            title = str(a.get("title") or f"Sale {slug}").strip()
            ah = str(a.get("auction_house") or "").strip()
            city = str(a.get("city") or "").strip()
            country = str(a.get("country") or "").strip()
            sdate = str(a.get("sale_date") or "").strip()
            yr = _parse_year(a.get("year") or sdate)
            lots = lot_counts.get(nid, 0)
            if yr is not None and 1933 <= yr <= 1945:
                nazi_era_total += 1
            if city:
                city_counts[city] += 1
            if ah:
                house_counts[ah] += 1
            items.append({
                "id": nid,
                "slug": slug,
                "title": title,
                "catalog_number": str(a.get("catalog_number") or slug),
                "sale_code": str(a.get("sale_code") or ""),
                "sale_date": sdate or (str(yr) if yr else ""),
                "year": yr,
                "auction_house": ah,
                "city": city,
                "country": country,
                "source_name": str(a.get("source_name") or ""),
                "lot_count": lots,
                "_fold": _fold(f"{title} {ah} {city} {country} {slug} {a.get('sale_code') or ''} {sdate}"),
            })

        # Sort most documented lots first, then 1933-1945 prominence, then newest year
        items.sort(key=lambda x: (-x["lot_count"], -(x["year"] or 0), x["title"].lower()))
        top_cities = [{"name": k, "count": v} for k, v in city_counts.most_common(24)]
        top_houses = [{"name": k, "count": v} for k, v in house_counts.most_common(24)]

    with _SALES_LOCK:
        _SALES_CACHE["at"] = time.monotonic()
        _SALES_CACHE["items"] = items
        _SALES_CACHE["cities"] = top_cities
        _SALES_CACHE["houses"] = top_houses
        _SALES_CACHE["nazi_era_total"] = nazi_era_total
    return items, top_cities, top_houses, nazi_era_total


def list_sales(
    pool: Any,
    *,
    q: str = "",
    city: str = "",
    year_from: int | None = None,
    year_to: int | None = None,
    nazi_era: bool = False,
    limit: int = 40,
    offset: int = 0,
) -> dict[str, Any]:
    if pool is None:
        return {"total": 0, "all_total": 0, "nazi_era_total": 0, "offset": offset, "limit": limit, "top_cities": [], "top_houses": [], "items": []}
    all_items, top_cities, top_houses, nazi_era_total = _load_sales_snapshot(pool)
    filtered = all_items
    if nazi_era:
        filtered = [it for it in filtered if it["year"] is not None and 1933 <= it["year"] <= 1945]
    if year_from is not None:
        filtered = [it for it in filtered if it["year"] is not None and it["year"] >= year_from]
    if year_to is not None:
        filtered = [it for it in filtered if it["year"] is not None and it["year"] <= year_to]
    if city.strip():
        cf = _fold(city.strip())
        filtered = [it for it in filtered if _fold(it["city"]) == cf]
    qf = _fold(q.strip())
    if qf:
        terms = [t for t in qf.split() if t]
        filtered = [it for it in filtered if all(t in it["_fold"] for t in terms)]

    page = [
        {key: val for key, val in it.items() if key != "_fold"}
        for it in filtered[offset : offset + limit]
    ]
    return {
        "total": len(filtered),
        "all_total": len(all_items),
        "nazi_era_total": nazi_era_total,
        "offset": offset,
        "limit": limit,
        "top_cities": top_cities,
        "top_houses": top_houses,
        "items": page,
    }


def get_sale_dossier(
    pool: Any,
    sale_id: str,
    *,
    limit: int = 60,
    offset: int = 0,
) -> dict[str, Any] | None:
    if pool is None:
        return None
    slug = _clean_slug(sale_id, "sale_event:")
    nid = f"sale_event:{slug}"
    with pool.connection() as conn:
        tables = _chronos_tables(conn)
        if tables is None:
            return None
        ntbl, etbl = tables

        node = _fetch_nodes(conn, ntbl, [nid]).get(nid)
        if node is None:
            return None
        a = node["attrs"]

        out_edges = conn.execute(
            f"""
            SELECT dst, edge_type FROM public.{etbl}
            WHERE deleted = FALSE AND src = %s AND edge_type IN ('conducted_by', 'occurred_at')
            LIMIT 10
            """,
            (nid,),
        ).fetchall()
        rel_nodes = _fetch_nodes(conn, ntbl, [str(r["dst"]) for r in out_edges])
        auction_house_org: dict[str, Any] | None = None
        place_info: dict[str, Any] | None = None
        for r in out_edges:
            et = str(r["edge_type"])
            dst = str(r["dst"])
            rn = rel_nodes.get(dst)
            if not rn:
                continue
            ra = rn["attrs"]
            if et == "conducted_by" and auction_house_org is None:
                auction_house_org = {
                    "id": dst,
                    "slug": _clean_slug(dst, "org:"),
                    "name": str(ra.get("canonical_name") or dst),
                }
            elif et == "occurred_at" and place_info is None:
                place_info = {
                    "id": _clean_slug(dst, "provplace:"),
                    "name": str(ra.get("name") or dst),
                    "country": str(ra.get("country") or ""),
                }

        total_row = conn.execute(
            f"""
            SELECT count(*) AS n FROM public.{etbl}
            WHERE deleted = FALSE AND dst = %s AND edge_type = 'lot_in_sale'
            """,
            (nid,),
        ).fetchone()
        total_lots = int(total_row["n"]) if total_row else 0

        lot_rows = conn.execute(
            f"""
            SELECT src FROM public.{etbl}
            WHERE deleted = FALSE AND dst = %s AND edge_type = 'lot_in_sale'
            ORDER BY src
            LIMIT %s OFFSET %s
            """,
            (nid, limit, offset),
        ).fetchall()
        rids = list(dict.fromkeys(str(r["src"]).removeprefix("provrec:") for r in lot_rows if str(r["src"]).startswith("provrec:")))
        rec_map = _enrich_records(conn, rids)
        lots = [rec_map[r] for r in rids if r in rec_map]

        return {
            "sale": {
                "id": nid,
                "slug": slug,
                "title": str(a.get("title") or f"Sale {slug}"),
                "catalog_number": str(a.get("catalog_number") or slug),
                "sale_code": str(a.get("sale_code") or ""),
                "sale_date": str(a.get("sale_date") or a.get("year") or ""),
                "year": _parse_year(a.get("year") or a.get("sale_date")),
                "auction_house": str(a.get("auction_house") or ""),
                "city": str(a.get("city") or ""),
                "country": str(a.get("country") or ""),
                "source_name": str(a.get("source_name") or ""),
                "catalogue_record_id": str(a.get("record_id") or ""),
                "disclaimer": ENTITY_DISCLAIMER,
            },
            "auction_house_org": auction_house_org,
            "place": place_info,
            "lots": {
                "total": total_lots,
                "offset": offset,
                "limit": limit,
                "items": lots,
            },
        }


# ---------------------------------------------------------------------------
# 4. Person & Organization Dossier (/entities/{person|organization}/{id})
# ---------------------------------------------------------------------------

def get_entity_dossier(
    pool: Any,
    entity_type: str,
    entity_id: str,
    *,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any] | None:
    if pool is None or entity_type not in ("person", "organization"):
        return None
    prefix = "person:" if entity_type == "person" else "org:"
    slug = _clean_slug(entity_id, prefix)
    nid = f"{prefix}{slug}"

    with pool.connection() as conn:
        tables = _chronos_tables(conn)
        if tables is None:
            return None
        ntbl, etbl = tables

        node = _fetch_nodes(conn, ntbl, [nid]).get(nid)
        if node is None:
            return None
        a = node["attrs"]

        # Outgoing edges (authorities, locations, associates, event participation)
        out_edges = conn.execute(
            f"""
            SELECT dst, edge_type, attrs FROM public.{etbl}
            WHERE deleted = FALSE AND src = %s
              AND edge_type IN ('linked_to_authority', 'located_at', 'associated_with', 'actor_participates_in')
            LIMIT 250
            """,
            (nid,),
        ).fetchall()

        # Incoming metadata edges (owned collections, conducted sales, associated peers)
        in_meta_edges = conn.execute(
            f"""
            SELECT src, edge_type, attrs FROM public.{etbl}
            WHERE deleted = FALSE AND dst = %s
              AND edge_type IN ('owned_by', 'conducted_by', 'associated_with')
            LIMIT 200
            """,
            (nid,),
        ).fetchall()

        # Exact counts for primary record edges (attributed_to for person, held_by for org)
        primary_edge = "attributed_to" if entity_type == "person" else "held_by"
        rec_cnt_row = conn.execute(
            f"""
            SELECT count(*) AS n FROM public.{etbl}
            WHERE deleted = FALSE AND dst = %s AND edge_type = %s
              AND src >= 'provrec:' AND src < 'provrec;'
            """,
            (nid, primary_edge),
        ).fetchone()
        total_records = int(rec_cnt_row["n"]) if rec_cnt_row else 0

        rec_rows = conn.execute(
            f"""
            SELECT src FROM public.{etbl}
            WHERE deleted = FALSE AND dst = %s AND edge_type = %s
              AND src >= 'provrec:' AND src < 'provrec;'
            ORDER BY src
            LIMIT %s OFFSET %s
            """,
            (nid, primary_edge, limit, offset),
        ).fetchall()
        rids = list(dict.fromkeys(str(r["src"]).removeprefix("provrec:") for r in rec_rows))
        rec_map = _enrich_records(conn, rids)
        records = [rec_map[r] for r in rids if r in rec_map]

        # For organizations, also fetch archival_unit children via held_by
        archival_units: list[dict[str, Any]] = []
        if entity_type == "organization":
            urows = conn.execute(
                f"""
                SELECT src FROM public.{etbl}
                WHERE deleted = FALSE AND dst = %s AND edge_type = 'held_by'
                  AND src >= 'archival_unit:' AND src < 'archival_unit;'
                ORDER BY src LIMIT 40
                """,
                (nid,),
            ).fetchall()
            unids = list(dict.fromkeys(str(r["src"]) for r in urows))
            unodes = _fetch_nodes(conn, ntbl, unids)
            for unid in unids:
                un = unodes.get(unid)
                if un:
                    ua = un["attrs"]
                    archival_units.append({
                        "id": unid,
                        "slug": _clean_slug(unid, "archival_unit:"),
                        "title": str(ua.get("title") or unid),
                        "unit_kind": str(ua.get("unit_kind") or "archival_unit"),
                    })

        # Fetch all related target/source nodes in one batch
        rel_nids = [str(e["dst"]) for e in out_edges] + [str(e["src"]) for e in in_meta_edges]
        rel_nodes = _fetch_nodes(conn, ntbl, rel_nids)

        authorities: list[dict[str, Any]] = []
        places: list[dict[str, Any]] = []
        associates_map: dict[str, dict[str, Any]] = {}
        events: list[dict[str, Any]] = []
        collections_owned: list[dict[str, Any]] = []
        sales_conducted: list[dict[str, Any]] = []
        seen_auth: set[str] = set()
        seen_place: set[str] = set()
        seen_event: set[str] = set()

        for e in out_edges:
            et = str(e["edge_type"])
            dst = str(e["dst"])
            eattrs = e["attrs"] if isinstance(e["attrs"], dict) else {}
            rn = rel_nodes.get(dst)
            if not rn:
                continue
            ra = rn["attrs"]
            if et == "linked_to_authority" and dst not in seen_auth:
                seen_auth.add(dst)
                authorities.append({
                    "id": dst,
                    "scheme": str(ra.get("scheme") or ""),
                    "external_id": str(ra.get("external_id") or ""),
                    "label": str(ra.get("preferred_label") or dst),
                    "uri": str(ra.get("canonical_uri") or ""),
                })
            elif et == "located_at" and dst not in seen_place:
                seen_place.add(dst)
                places.append({
                    "id": _clean_slug(dst, "provplace:"),
                    "name": str(ra.get("name") or dst),
                    "country": str(ra.get("country") or ""),
                })
            elif et == "associated_with" and dst != nid:
                ptype = "organization" if dst.startswith("org:") else "person"
                associates_map.setdefault(dst, {
                    "id": dst,
                    "type": ptype,
                    "slug": _clean_slug(dst, "org:" if ptype == "organization" else "person:"),
                    "name": str(ra.get("canonical_name") or dst),
                })
            elif et == "actor_participates_in" and dst not in seen_event and len(events) < 60:
                seen_event.add(dst)
                events.append({
                    "id": dst,
                    "record_id": str(ra.get("record_id") or ""),
                    "event_kind": str(ra.get("event_kind") or "archival_mention"),
                    "role": str(eattrs.get("role") or "mentioned"),
                    "date_words": str(ra.get("date_words") or ""),
                    "duress": str(ra.get("duress") or "unstated"),
                    "excerpt": str(ra.get("public_excerpt") or ra.get("reading") or "")[:240],
                    "source_family": str(ra.get("source_family") or ""),
                })

        for e in in_meta_edges:
            et = str(e["edge_type"])
            src = str(e["src"])
            rn = rel_nodes.get(src)
            if not rn:
                continue
            ra = rn["attrs"]
            if et == "owned_by" and src.startswith("collection:"):
                collections_owned.append({
                    "id": src,
                    "slug": _clean_slug(src, "collection:"),
                    "name": str(ra.get("name") or src),
                    "kind": str(ra.get("collection_kind") or "collection"),
                })
            elif et == "conducted_by" and src.startswith("sale_event:"):
                sales_conducted.append({
                    "id": src,
                    "slug": _clean_slug(src, "sale_event:"),
                    "title": str(ra.get("title") or src),
                    "sale_date": str(ra.get("sale_date") or ra.get("year") or ""),
                    "city": str(ra.get("city") or ""),
                })
            elif et == "associated_with" and src != nid:
                ptype = "organization" if src.startswith("org:") else "person"
                associates_map.setdefault(src, {
                    "id": src,
                    "type": ptype,
                    "slug": _clean_slug(src, "org:" if ptype == "organization" else "person:"),
                    "name": str(ra.get("canonical_name") or src),
                })

        # Exact total event count
        ev_cnt_row = conn.execute(
            f"""
            SELECT count(*) AS n FROM public.{etbl}
            WHERE deleted = FALSE AND src = %s AND edge_type = 'actor_participates_in'
            """,
            (nid,),
        ).fetchone()
        total_events = int(ev_cnt_row["n"]) if ev_cnt_row else len(events)

        sales_conducted.sort(key=lambda s: s["sale_date"], reverse=True)

        return {
            "entity": {
                "id": nid,
                "type": entity_type,
                "slug": slug,
                "name": str(a.get("canonical_name") or slug),
                "org_kind": str(a.get("org_kind") or "") if entity_type == "organization" else "",
                "source_actor_id": str(a.get("source_actor_id") or ""),
                "disclaimer": ENTITY_DISCLAIMER,
            },
            "authorities": authorities,
            "places": places,
            "associates": list(associates_map.values())[:40],
            "collections": collections_owned[:40],
            "sales": sales_conducted[:50],
            "archival_units": archival_units,
            "events": {
                "total": total_events,
                "items": events,
            },
            "records": {
                "role": "attributed" if entity_type == "person" else "held",
                "total": total_records,
                "offset": offset,
                "limit": limit,
                "items": records,
            },
        }


# ---------------------------------------------------------------------------
# 5. Ask Citation Resolver for Ontology Nodes
# ---------------------------------------------------------------------------

def resolve_ontology_citations_pg(pool: Any, missing_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Resolve Ask citations for collection:*, sale_event:*, person:*, org:*, archival_unit:*."""
    if not missing_ids or pool is None:
        return {}
    wanted = [
        m for m in missing_ids
        if m.startswith(("collection:", "sale_event:", "person:", "org:", "archival_unit:"))
    ]
    if not wanted:
        return {}
    out: dict[str, dict[str, Any]] = {}
    with pool.connection() as conn:
        tables = _chronos_tables(conn)
        if tables is None:
            return {}
        ntbl, _ = tables
        nodes = _fetch_nodes(conn, ntbl, wanted)
        for nid in wanted:
            n = nodes.get(nid)
            if not n:
                continue
            a = n["attrs"]
            if nid.startswith("collection:"):
                slug = _clean_slug(nid, "collection:")
                out[nid] = {
                    "collection": slug,
                    "title": str(a.get("name") or slug),
                    "artist": "",
                    "kind": "collection",
                }
            elif nid.startswith("sale_event:"):
                slug = _clean_slug(nid, "sale_event:")
                out[nid] = {
                    "sale": slug,
                    "title": str(a.get("title") or f"Sale {slug}"),
                    "artist": str(a.get("auction_house") or ""),
                    "kind": "sale_event",
                }
            elif nid.startswith("person:"):
                slug = _clean_slug(nid, "person:")
                out[nid] = {
                    "entity": {"type": "person", "id": slug},
                    "title": str(a.get("canonical_name") or slug),
                    "artist": "",
                    "kind": "person",
                }
            elif nid.startswith("org:"):
                slug = _clean_slug(nid, "org:")
                out[nid] = {
                    "entity": {"type": "organization", "id": slug},
                    "title": str(a.get("canonical_name") or slug),
                    "artist": "",
                    "kind": "organization",
                }
            elif nid.startswith("archival_unit:"):
                slug = _clean_slug(nid, "archival_unit:")
                repo = str(a.get("repository") or "")
                entry: dict[str, Any] = {
                    "title": str(a.get("title") or slug),
                    "artist": "",
                    "kind": "archival_unit",
                }
                if repo.startswith("org:"):
                    entry["entity"] = {"type": "organization", "id": _clean_slug(repo, "org:")}
                    entry["part"] = "archival unit"
                out[nid] = entry
    return out
