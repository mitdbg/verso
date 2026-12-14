"""Unit tests for Akmon ontology dossier views and Ask citation routing."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Any

from fastapi.testclient import TestClient

from services.verso import ontology_views as ONT
from services.verso.app import create_app


class _FakeResult:
    def __init__(self, rows: list[dict[str, Any]]):
        self._rows = rows

    def fetchone(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[dict[str, Any]]:
        return list(self._rows)


class _FakeConn:
    def __init__(self, nodes: dict[str, tuple[str, dict[str, Any]]], edges: list[dict[str, Any]], records: dict[str, dict[str, Any]]):
        self.nodes = nodes
        self.edges = edges
        self.records = records

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> _FakeResult:
        s = " ".join(sql.split())
        if "FROM pg_tables" in s and "_okg_graph_nodes_" in s:
            return _FakeResult([{"tablename": "_chronos_b_interval_okg_graph_nodes_deadbeef01"}])
        if "FROM pg_tables" in s and "_okg_graph_edges_" in s:
            return _FakeResult([{"tablename": "_chronos_b_interval_okg_graph_edges_deadbeef02"}])
        if "FROM verso_serve.works WHERE id = %s" in s:
            return _FakeResult([])
        if "FROM verso_serve.records WHERE id = ANY(%s)" in s:
            wanted = set(params[0])
            rows = [self.records[r] for r in params[0] if r in wanted and r in self.records]
            if "GROUP BY kind" in s:
                counts: dict[str, int] = {}
                for row in rows:
                    counts[row["kind"]] = counts.get(row["kind"], 0) + 1
                return _FakeResult([{"kind": k, "n": n} for k, n in counts.items()])
            if "GROUP BY artist" in s:
                counts = {}
                for row in rows:
                    if row.get("artist"):
                        counts[row["artist"]] = counts.get(row["artist"], 0) + 1
                return _FakeResult([{"artist": a, "n": n} for a, n in counts.items()])
            return _FakeResult(rows)
        if "FROM public._chronos_b_interval_okg_graph_nodes_" in s:
            if "node_id = ANY(%s)" in s:
                out = []
                for nid in params[0]:
                    if nid in self.nodes:
                        st, attrs = self.nodes[nid]
                        out.append({"node_id": nid, "subtype": st, "attrs": attrs})
                return _FakeResult(out)
            if "subtype = 'collection'" in s:
                return _FakeResult([
                    {"node_id": nid, "attrs": attrs}
                    for nid, (st, attrs) in self.nodes.items()
                    if st == "collection"
                ])
            if "subtype = 'sale_event'" in s:
                return _FakeResult([
                    {"node_id": nid, "attrs": attrs}
                    for nid, (st, attrs) in self.nodes.items()
                    if st == "sale_event"
                ])
        if "FROM public._chronos_b_interval_okg_graph_edges_" in s:
            if "GROUP BY dst" in s and "in_collection" in s:
                cnts: dict[str, set[str]] = {}
                for e in self.edges:
                    if e["edge_type"] == "in_collection":
                        cnts.setdefault(e["dst"], set()).add(e["src"])
                return _FakeResult([{"dst": d, "n": len(v)} for d, v in cnts.items()])
            if "GROUP BY dst" in s and "lot_in_sale" in s:
                cnts_l: dict[str, int] = {}
                for e in self.edges:
                    if e["edge_type"] == "lot_in_sale":
                        cnts_l[e["dst"]] = cnts_l.get(e["dst"], 0) + 1
                return _FakeResult([{"dst": d, "n": n} for d, n in cnts_l.items()])
            if "edge_type = 'owned_by'" in s and "src = %s" not in s:
                return _FakeResult([e for e in self.edges if e["edge_type"] == "owned_by"])
            if "src = ANY(%s)" in s and "edge_type = ANY(%s)" in s:
                srcs = set(params[0])
                ets = set(params[1])
                return _FakeResult([e for e in self.edges if e["src"] in srcs and e["edge_type"] in ets])
            if "dst = ANY(%s)" in s and "edge_type = ANY(%s)" in s:
                dsts = set(params[0])
                ets = set(params[1])
                return _FakeResult([e for e in self.edges if e["dst"] in dsts and e["edge_type"] in ets])
            if "src = ANY(%s)" in s and "linked_to_authority" in s:
                srcs = set(params[0])
                return _FakeResult([e for e in self.edges if e["src"] in srcs and e["edge_type"] == "linked_to_authority"])
            if "src = %s" in s and "edge_type = 'owned_by'" in s:
                return _FakeResult([e for e in self.edges if e["src"] == params[0] and e["edge_type"] == "owned_by"])
            if "dst = %s" in s and "count(DISTINCT src)" in s:
                if "in_collection" in s:
                    vals = {e["src"] for e in self.edges if e["dst"] == params[0] and e["edge_type"] == "in_collection"}
                elif "lot_in_sale" in s:
                    vals = {e["src"] for e in self.edges if e["dst"] == params[0] and e["edge_type"] == "lot_in_sale"}
                else:
                    vals = {e["src"] for e in self.edges if e["dst"] == params[0] and e["edge_type"] == params[1] and e["src"].startswith("provrec:")}
                return _FakeResult([{"n": len(vals)}])
            if "dst = %s" in s and "SELECT DISTINCT src" in s:
                if "in_collection" in s:
                    vals = sorted({e["src"] for e in self.edges if e["dst"] == params[0] and e["edge_type"] == "in_collection"})
                    return _FakeResult([{"src": v} for v in vals])
                if "lot_in_sale" in s:
                    vals = sorted({e["src"] for e in self.edges if e["dst"] == params[0] and e["edge_type"] == "lot_in_sale"})
                    return _FakeResult([{"src": v} for v in vals])
                if "archival_unit:" in s:
                    vals = sorted({e["src"] for e in self.edges if e["dst"] == params[0] and e["edge_type"] == "held_by" and e["src"].startswith("archival_unit:")})
                    return _FakeResult([{"src": v} for v in vals])
                vals = sorted({e["src"] for e in self.edges if e["dst"] == params[0] and e["edge_type"] == params[1] and e["src"].startswith("provrec:")})
                return _FakeResult([{"src": v} for v in vals])
            if "src = %s" in s and "count(DISTINCT dst)" in s:
                vals = {e["dst"] for e in self.edges if e["src"] == params[0] and e["edge_type"] == "actor_participates_in"}
                return _FakeResult([{"n": len(vals)}])
            if "src = %s" in s and "conducted_by" in s:
                return _FakeResult([e for e in self.edges if e["src"] == params[0] and e["edge_type"] in ("conducted_by", "occurred_at")])
            if "src = %s" in s and "linked_to_authority" in s:
                return _FakeResult([e for e in self.edges if e["src"] == params[0] and e["edge_type"] in ("linked_to_authority", "located_at", "associated_with", "actor_participates_in")])
            if "dst = %s" in s and "owned_by" in s:
                return _FakeResult([e for e in self.edges if e["dst"] == params[0] and e["edge_type"] in ("owned_by", "conducted_by", "associated_with")])
        return _FakeResult([])


class _FakePool:
    def __init__(self, conn: _FakeConn):
        self._conn = conn

    @contextmanager
    def connection(self):
        yield self._conn


def _sample_pool() -> _FakePool:
    ONT._TABLES_CACHE = None
    ONT._COLLECTIONS_CACHE["items"] = None
    ONT._SALES_CACHE["items"] = None
    nodes = {
        "person:rembrandt-van-rijn": ("person", {"canonical_name": "Rembrandt van Rijn", "source_actor_id": ""}),
        "org:rijksmuseum-amsterdam": ("organization", {"canonical_name": "Rijksmuseum Amsterdam", "org_kind": "museum"}),
        "org:paul-graupe": ("organization", {"canonical_name": "Paul Graupe", "org_kind": "auction_house"}),
        "collection:rothschild-collection": ("collection", {"name": "Rothschild Collection", "collection_kind": "private_collection", "err_code": "R"}),
        "sale_event:D-1234": ("sale_event", {"title": "Graupe Berlin Sale 142", "catalog_number": "D-1234", "sale_date": "1935-05-10", "year": "1935", "auction_house": "Paul Graupe", "city": "Berlin", "country": "Germany"}),
        "archival_unit:goupil-book-1": ("archival_unit", {"title": "Goupil Stock Book 1", "unit_kind": "stock_book", "repository": "org:rijksmuseum-amsterdam"}),
        "authority:ulan:500011051": ("authority_entity", {"scheme": "ulan", "external_id": "500011051", "preferred_label": "Rembrandt van Rijn", "canonical_uri": "http://vocab.getty.edu/ulan/500011051"}),
        "authority:aat:300033618": ("authority_entity", {"scheme": "aat", "external_id": "300033618", "preferred_label": "paintings (visual works)", "canonical_uri": "http://vocab.getty.edu/aat/300033618"}),
        "provplace:berlin": ("provenance_place", {"name": "Berlin", "country": "DE"}),
    }
    edges = [
        {"src": "provrec:rec:1", "dst": "person:rembrandt-van-rijn", "edge_type": "attributed_to", "attrs": {"qualifier": "by"}},
        {"src": "provrec:rec:1", "dst": "org:rijksmuseum-amsterdam", "edge_type": "held_by", "attrs": {}},
        {"src": "provrec:rec:1", "dst": "collection:rothschild-collection", "edge_type": "in_collection", "attrs": {}},
        {"src": "provrec:rec:1", "dst": "sale_event:D-1234", "edge_type": "lot_in_sale", "attrs": {}},
        {"src": "provrec:rec:1", "dst": "authority:aat:300033618", "edge_type": "classified_as", "attrs": {}},
        {"src": "provrec:rec:1", "dst": "provrec:rec:2", "edge_type": "same_accession_number", "attrs": {"identifier_value": "SK-A-1"}},
        {"src": "person:rembrandt-van-rijn", "dst": "authority:ulan:500011051", "edge_type": "linked_to_authority", "attrs": {}},
        {"src": "collection:rothschild-collection", "dst": "person:rembrandt-van-rijn", "edge_type": "owned_by", "attrs": {}},
        {"src": "sale_event:D-1234", "dst": "org:paul-graupe", "edge_type": "conducted_by", "attrs": {}},
        {"src": "sale_event:D-1234", "dst": "provplace:berlin", "edge_type": "occurred_at", "attrs": {}},
    ]
    records = {
        "rec:1": {"id": "rec:1", "kind": "rijksmuseum_lido", "title": "Night Watch Study", "artist": "Rembrandt van Rijn", "source_name": "Rijksmuseum", "ref": "SK-A-1", "images": []},
        "rec:2": {"id": "rec:2", "kind": "museum", "title": "Night Watch Study (Copy)", "artist": "Rembrandt van Rijn", "source_name": "Rijksmuseum", "ref": "SK-A-1", "images": []},
    }
    return _FakePool(_FakeConn(nodes, edges, records))


def test_record_graph_context_returns_typed_ontology_neighborhood() -> None:
    pool = _sample_pool()
    ctx = ONT.get_record_graph_context(pool, "rec:1")
    assert ctx["available"] is True
    assert ctx["artists"][0]["name"] == "Rembrandt van Rijn"
    assert ctx["artists"][0]["authorities"][0]["scheme"] == "ulan"
    assert ctx["holding_orgs"][0]["slug"] == "rijksmuseum-amsterdam"
    assert ctx["collections"][0]["slug"] == "rothschild-collection"
    assert ctx["sales"][0]["slug"] == "D-1234"
    assert ctx["classifications"][0]["code"] == "300033618"
    assert ctx["exact_links"][0]["record_id"] == "rec:2"
    assert ctx["legal_frameworks"] == []


def test_collections_directory_and_dossier() -> None:
    pool = _sample_pool()
    listing = ONT.list_collections(pool, q="rothschild")
    assert listing["total"] == 1
    assert listing["items"][0]["slug"] == "rothschild-collection"
    assert listing["items"][0]["record_count"] == 1

    dossier = ONT.get_collection_dossier(pool, "rothschild-collection")
    assert dossier is not None
    assert dossier["collection"]["name"] == "Rothschild Collection"
    assert dossier["records"]["total"] == 1
    assert dossier["records"]["items"][0]["id"] == "rec:1"


def test_sales_directory_nazi_era_filter_and_dossier() -> None:
    pool = _sample_pool()
    listing = ONT.list_sales(pool, nazi_era=True)
    assert listing["total"] == 1
    assert listing["nazi_era_total"] == 1
    assert listing["items"][0]["auction_house"] == "Paul Graupe"

    dossier = ONT.get_sale_dossier(pool, "D-1234")
    assert dossier is not None
    assert dossier["auction_house_org"]["slug"] == "paul-graupe"
    assert dossier["place"]["id"] == "berlin"
    assert dossier["lots"]["total"] == 1


def test_entity_dossier_person_and_organization() -> None:
    pool = _sample_pool()
    person = ONT.get_entity_dossier(pool, "person", "rembrandt-van-rijn")
    assert person is not None
    assert person["entity"]["name"] == "Rembrandt van Rijn"
    assert person["authorities"][0]["scheme"] == "ulan"
    assert person["records"]["role"] == "attributed"
    assert person["records"]["total"] == 1

    org = ONT.get_entity_dossier(pool, "organization", "paul-graupe")
    assert org is not None
    assert org["sales"][0]["slug"] == "D-1234"


def test_resolve_ontology_citations_pg() -> None:
    pool = _sample_pool()
    res = ONT.resolve_ontology_citations_pg(
        pool,
        [
            "collection:rothschild-collection",
            "sale_event:D-1234",
            "person:rembrandt-van-rijn",
            "org:paul-graupe",
            "archival_unit:goupil-book-1",
        ],
    )
    assert res["collection:rothschild-collection"]["collection"] == "rothschild-collection"
    assert res["sale_event:D-1234"]["sale"] == "D-1234"
    assert res["person:rembrandt-van-rijn"]["entity"] == {"type": "person", "id": "rembrandt-van-rijn"}
    assert res["org:paul-graupe"]["entity"] == {"type": "organization", "id": "paul-graupe"}
    assert res["archival_unit:goupil-book-1"]["entity"] == {"type": "organization", "id": "rijksmuseum-amsterdam"}


def test_app_endpoints_graceful_without_pg() -> None:
    app = create_app(findings=None, provenance_chat=None, pg_dsn=None)
    client = TestClient(app)
    r1 = client.get("/api/atlas/provenance/graph-context/rec:1")
    assert r1.status_code == 200
    assert r1.json()["available"] is False
    r2 = client.get("/api/atlas/provenance/collections")
    assert r2.status_code == 200
    assert r2.json()["items"] == []
    r3 = client.get("/api/atlas/provenance/sales")
    assert r3.status_code == 200
    assert r3.json()["items"] == []
    r4 = client.get("/api/atlas/provenance/entities/invalid/foo")
    assert r4.status_code == 400
