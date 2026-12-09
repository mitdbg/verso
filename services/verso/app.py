"""Verso HTTP API: a standalone read-only art provenance workbench, map, findings viewer,
and optional MCP-backed research assistant (Ask).

Run from the repository root::

    VERSO_DATA_DIR=./demo-data \\
    VERSO_STATIC_ROOT=./frontend/dist \\
    uvicorn services.verso.app:app --host 127.0.0.1 --port 4174

``VERSO_DATA_DIR`` (or legacy ``ATLAS_FINDINGS_DIR``) points to a read-only export folder
containing ``findings.json``, ``records.sqlite``, ``places.sqlite``, and optional open ``images/``.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import actor_network as ANET
from . import authorities as AUTH
from . import dossier as DOS
from . import findings as PF
from . import leads as LD
from . import network as NET
from . import ocr_review as OCR
from . import placemap as PM
from . import reader as RD
from . import workbench as W
from . import workfilter as WF
from . import works as WK
from .edge import Edge, EdgeSettings, edge_of, reader_of

MAX_PAGE = 100
RECORDS_DIFFER = frozenset({
    "mnr-number-agrees", "ledger-dates", "ledger-price",
    "number-object-kind", "number-size", "number-artist",
})
NO_CACHE = "no-cache"
IMMUTABLE = "public, max-age=31536000, immutable"
SHORT_CACHE = "public, max-age=3600"
_HASHED = re.compile(r"-[0-9a-f]{16}\.[a-z0-9]+$")
_FROM_ENV = object()


class JsonAndTextGZip(GZipMiddleware):
    """GZip, except where it would hurt: tile archives and range requests."""

    async def __call__(self, scope, receive, send) -> None:  # type: ignore[override]
        if scope["type"] == "http":
            ranged = any(name == b"range" for name, _ in scope.get("headers", ()))
            if ranged or scope.get("path", "").endswith(".pmtiles"):
                await self.app(scope, receive, send)
                return
        await super().__call__(scope, receive, send)


class BrotliStatic(StaticFiles):
    """Serve precompressed Brotli copies (.br) of built JS/CSS assets when accepted."""

    async def get_response(self, path: str, scope) -> Response:  # type: ignore[override]
        accepted = {
            part.split(";")[0].strip()
            for value in (v.decode("latin-1") for k, v in scope.get("headers", ()) if k == b"accept-encoding")
            for part in value.split(",")
        }
        ranged = any(name == b"range" for name, _ in scope.get("headers", ()))
        if "br" in accepted and not ranged and path.endswith((".js", ".css")):
            full, stat = self.lookup_path(path + ".br")
            if stat is not None and os.path.isfile(full):
                response = FileResponse(
                    full, stat_result=stat,
                    media_type="text/css" if path.endswith(".css") else "text/javascript",
                )
                response.headers["Content-Encoding"] = "br"
                response.headers["Vary"] = "Accept-Encoding"
                return response
        response = await super().get_response(path, scope)
        response.headers.setdefault("Vary", "Accept-Encoding")
        return response


def static_cache_control(path: str) -> str:
    if path.startswith("/assets/") or _HASHED.search(path):
        return IMMUTABLE
    return SHORT_CACHE


def create_app(
    *,
    static_root: str | None = None,
    edge: EdgeSettings | None = None,
    findings: Any = _FROM_ENV,
    provenance_chat: Any = _FROM_ENV,
    pg_dsn: Any = _FROM_ENV,
) -> FastAPI:
    """Build the Verso FastAPI application."""
    edge = EdgeSettings.from_env() if edge is None else edge
    finding_settings: PF.Settings | None = PF.Settings.from_env() if findings is _FROM_ENV else findings
    resolved_pg_dsn: str | None = None
    if pg_dsn is _FROM_ENV:
        resolved_pg_dsn = (os.environ.get("VERSO_PG_DSN") or "").strip() or None
    elif pg_dsn:
        resolved_pg_dsn = str(pg_dsn).strip() or None

    pg_db: Any = None
    backend_kind = "sqlite"
    if resolved_pg_dsn is not None and findings is _FROM_ENV:
        from . import pg_store as PG

        backend_kind = "postgres"
        pg_db = PG.PgDatabase(resolved_pg_dsn)
        images_root = (finding_settings.root / "images") if finding_settings is not None else None
        finding_store: Any = PG.PgFindingsStore(pg_db, images_root=images_root)
        record_store: Any = PG.PgRecordStore(pg_db)
        notes_store: Any = PG.PgNotesStore(pg_db)
        ocr_review_store: Any = PG.PgOcrReviewStore(pg_db)
        place_store: Any = PG.PgPlaceStore(pg_db, record_store)
        work_index: Any = PG.PgWorkIndex(pg_db, place_store, record_store)
    else:
        finding_store = PF.FindingsStore(finding_settings) if finding_settings is not None else None
        workbench_settings = W.Settings.from_env(finding_settings.root) if finding_settings is not None else None
        record_store = W.RecordStore(workbench_settings.records) if workbench_settings is not None else None
        notes_store = (
            W.NotesStore(workbench_settings.notes)
            if workbench_settings is not None and workbench_settings.notes is not None
            else None
        )
        ocr_review_store = (
            OCR.OcrReviewStore(workbench_settings.notes)
            if workbench_settings is not None and workbench_settings.notes is not None
            else None
        )
        place_store = (
            PM.PlaceStore(finding_settings.root / "places.sqlite", record_store)
            if finding_settings is not None and record_store is not None
            else None
        )
        work_index = (
            WK.WorkIndex(place_store, record_store, reader=RD.Reader(finding_settings.root))
            if place_store is not None and record_store is not None and finding_settings is not None
            else None
        )

    def warm_works() -> None:
        if pg_db is not None or work_index is None or not work_index.available():
            return
        try:
            work_index.year(2026)
            work_index.finder()
            work_index.config()
        except Exception:
            logging.getLogger("uvicorn.error").exception("Verso could not pre-warm works ahead of first request")

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if pg_db is None and work_index is not None and work_index.available():
            threading.Thread(target=warm_works, name="verso-works", daemon=True).start()
        try:
            yield
        finally:
            if pg_db is not None:
                pg_db.close()

    app = FastAPI(title="Verso Art Provenance", lifespan=lifespan)
    app.add_middleware(Edge, settings=edge)
    app.add_middleware(JsonAndTextGZip, minimum_size=500)

    OFFSET = lambda: Query(0, ge=0, le=1_000_000)  # noqa: E731
    LIMIT = lambda: Query(25, ge=1, le=MAX_PAGE)  # noqa: E731

    @app.get("/api/atlas/session")
    def session(request: Request) -> JSONResponse:
        signed_in = reader_of(request)
        body = {
            "proxy": edge.secret is not None,
            "proxied": signed_in is not None,
            "name": signed_in.name if signed_in else None,
        }
        return JSONResponse(body, headers={"Cache-Control": "no-store"})

    @app.get("/api/atlas/config")
    def config() -> dict[str, Any]:
        generation = ""
        if record_store is not None and record_store.available():
            try:
                generation = record_store.meta().get("generation", "")
            except Exception:
                generation = ""
        elif finding_store is not None:
            try:
                generation = finding_store.summary().get("generation", "")
            except Exception:
                generation = ""
        return {
            "app": "verso",
            "backend": backend_kind,
            "generation": generation,
            "provenance_findings": finding_store is not None,
            "provenance_records": record_store is not None and record_store.available(),
            "shortlist_enabled": notes_store is not None,
            "ocr_reviews_enabled": ocr_review_store is not None,
        }

    # -- provenance findings (findings.py) --------------------------------------------

    def finding_answer(read: Any) -> Any:
        if finding_store is None:
            raise HTTPException(404, "Provenance findings are not loaded on this server.")
        try:
            return read(finding_store)
        except PF.FindingsError as error:
            raise HTTPException(500, f"Provenance findings could not be read: {error}.")

    @app.get("/api/atlas/provenance/summary")
    def provenance_summary() -> dict[str, Any]:
        return finding_answer(lambda s: s.summary())

    @app.get("/api/atlas/provenance/findings")
    def provenance_findings(
        check: str = Query("", max_length=40),
        q: str = Query("", max_length=200),
        offset: int = OFFSET(),
        limit: int = LIMIT(),
    ) -> dict[str, Any]:
        def read(s: PF.FindingsStore) -> dict[str, Any]:
            try:
                return s.findings(check=check, q=q, offset=offset, limit=limit)
            except PF.UnknownCheck:
                raise HTTPException(422, f"Unknown check {check!r}.")
        return finding_answer(read)

    @app.get("/api/atlas/provenance/findings/{finding_id}")
    def provenance_finding(finding_id: str) -> dict[str, Any]:
        found = finding_answer(lambda s: s.finding(finding_id))
        if found is None:
            raise HTTPException(404, "No finding with this identifier.")
        return found

    @app.get("/api/atlas/provenance/artifacts/{artifact_id}")
    def provenance_artifact(artifact_id: str) -> dict[str, Any]:
        found = finding_answer(lambda s: s.artifact(artifact_id))
        if found is None:
            raise HTTPException(404, "No artifact with this identifier.")
        return found

    @app.get("/api/atlas/provenance/photo-links")
    def provenance_photo_links(offset: int = OFFSET(), limit: int = LIMIT()) -> dict[str, Any]:
        return finding_answer(lambda s: s.photo_links(offset=offset, limit=limit))

    @app.get("/api/atlas/provenance/images/{name}")
    def provenance_image(name: str) -> Response:
        found = finding_answer(lambda s: s.image(name))
        if found is None:
            raise HTTPException(404, "No image with this name.")
        path, media_type = found
        return FileResponse(path, media_type=media_type, headers={"Cache-Control": IMMUTABLE})

    # -- provenance workbench (workbench.py) ------------------------------------------

    def record_answer(read: Any) -> Any:
        if record_store is None or not record_store.available():
            raise HTTPException(404, "Provenance records are not loaded on this server.")
        try:
            return read(record_store)
        except W.RecordsError as error:
            raise HTTPException(500, f"Provenance records could not be read: {error}.")

    @app.get("/api/atlas/provenance/search")
    def provenance_search(
        q: str = Query("", max_length=200),
        kind: str = Query("", max_length=20),
        offset: int = OFFSET(),
        limit: int = LIMIT(),
    ) -> dict[str, Any]:
        return record_answer(lambda s: s.search(q, kind=kind, offset=offset, limit=limit))

    @app.get("/api/atlas/provenance/records/{record_id:path}")
    def provenance_record(record_id: str) -> dict[str, Any]:
        found = record_answer(lambda s: s.record(record_id))
        if found is None:
            raise HTTPException(404, "No record with this identifier.")
        return found

    @app.get("/api/atlas/provenance/compare")
    def provenance_compare(ids: str = Query(..., max_length=1000)) -> dict[str, Any]:
        wanted = list(dict.fromkeys(i for i in ids.split(",") if i))
        if not 1 <= len(wanted) <= W.MAX_COMPARE:
            raise HTTPException(422, f"Compare takes one to {W.MAX_COMPARE} records.")

        def read(s: W.RecordStore) -> dict[str, Any]:
            try:
                return s.compare(wanted)
            except KeyError as error:
                raise HTTPException(404, f"No record with the identifier {error.args[0]}.")

        return record_answer(read)

    @app.get("/api/atlas/provenance/finding-records/{finding_id}")
    def provenance_finding_records(finding_id: str) -> dict[str, Any]:
        return {"ids": record_answer(lambda s: s.records_of_finding(finding_id))}

    # -- provenance map (placemap.py) -------------------------------------------------

    def place_answer(read: Any) -> Any:
        if place_store is None or not place_store.available() or record_store is None or not record_store.available():
            raise HTTPException(404, "The provenance map is not loaded on this server.")
        try:
            return read(place_store)
        except (PM.PlacesError, W.RecordsError) as error:
            raise HTTPException(500, f"The provenance map could not be read: {error}.")
        except ValueError as error:
            raise HTTPException(422, str(error))

    def map_layers(layers: str | None) -> list[str] | None:
        return None if layers is None else [x for x in layers.split(",") if x and x != "none"]

    @app.get("/api/atlas/provenance/map/places")
    def provenance_map_places(
        layers: str | None = Query(None, max_length=80),
        start: int | None = Query(None, alias="from", ge=1000, le=3000),
        end: int | None = Query(None, alias="to", ge=1000, le=3000),
        undated: int = Query(1, ge=0, le=1),
    ) -> dict[str, Any]:
        return place_answer(
            lambda s: s.places(map_layers(layers) if layers is not None else list(s.meta()["layers"]), start, end, bool(undated))
        )

    @app.get("/api/atlas/provenance/map/years")
    def provenance_map_years() -> dict[str, Any]:
        return place_answer(lambda s: s.years())

    @app.get("/api/atlas/provenance/map/unresolved")
    def provenance_map_unresolved(limit: int = Query(40, ge=1, le=500)) -> dict[str, Any]:
        return place_answer(lambda s: s.unresolved(limit))

    @app.get("/api/atlas/provenance/map/place/{place_id}")
    def provenance_map_place(
        place_id: str,
        layers: str | None = Query(None, max_length=80),
        start: int | None = Query(None, alias="from", ge=1000, le=3000),
        end: int | None = Query(None, alias="to", ge=1000, le=3000),
        undated: int = Query(1, ge=0, le=1),
        offset: int = Query(0, ge=0, le=1_000_000),
        limit: int = Query(PM.PAGE, ge=1, le=PM.MAX_PAGE),
    ) -> dict[str, Any]:
        found = place_answer(
            lambda s: s.place(place_id, map_layers(layers) if layers is not None else list(s.meta()["layers"]), start, end, bool(undated), offset, limit)
        )
        if found is None:
            raise HTTPException(404, "No place with this identifier.")
        return found

    @app.get("/api/atlas/provenance/map/route/{record_id:path}")
    def provenance_map_route(record_id: str, leave: str = Query("", max_length=1000)) -> dict[str, Any]:
        found = place_answer(lambda s: s.route(record_id, [x for x in leave.split(",") if x]))
        if found is None:
            raise HTTPException(404, "No record with this identifier.")
        return found

    @app.get("/api/atlas/provenance/network")
    def provenance_network(
        y0: Optional[int] = Query(None, ge=1000, le=3000),
        y1: Optional[int] = Query(None, ge=1000, le=3000),
        layer: Optional[str] = Query(None, max_length=40),
        kind: Optional[str] = Query(None, max_length=40),
        focus: Optional[str] = Query(None, max_length=120),
        limit: int = Query(100, ge=1, le=500),
    ) -> dict[str, Any]:
        if place_store is None or record_store is None or not place_store.available() or not record_store.available():
            raise HTTPException(404, "The provenance map is not loaded on this server.")
        return NET.build_place_network(
            place_store, record_store, y0=y0, y1=y1, layer=layer, kind=kind, focus=focus, limit=limit
        )

    @app.get("/api/atlas/provenance/network/actors")
    def provenance_actor_network(
        source: str = Query("", max_length=40),
        role: str = Query("", max_length=40),
        event_kind: str = Query("", max_length=40),
        q: str = Query("", max_length=120),
        focus: str = Query("", max_length=160),
        limit: int = Query(60, ge=1, le=200),
    ) -> dict[str, Any]:
        if pg_db is not None:
            return ANET.query_actor_network_pg(
                pg_db.pool,
                source=source.strip(),
                role=role.strip(),
                event_kind=event_kind.strip(),
                q=q.strip(),
                focus=focus.strip(),
                limit=limit,
            )
        if record_store is None or not record_store.available():
            raise HTTPException(404, "The provenance records are not loaded on this server.")
        return ANET.query_actor_network_sqlite(
            record_store,
            source=source.strip(),
            role=role.strip(),
            event_kind=event_kind.strip(),
            q=q.strip(),
            focus=focus.strip(),
            limit=limit,
        )

    @app.get("/api/atlas/provenance/frameworks")
    def provenance_frameworks(
        q: str = Query("", max_length=200),
        jurisdiction: str = Query("", max_length=60),
    ) -> dict[str, Any]:
        return AUTH.list_frameworks(pg_db.pool if pg_db is not None else None, q=q, jurisdiction=jurisdiction)

    @app.get("/api/atlas/provenance/authorities")
    def provenance_authorities(
        q: str = Query("", max_length=200),
        scheme: str = Query("", max_length=20),
        entity_class: str = Query("", max_length=40),
        place_id: str = Query("", max_length=120),
        actor_id: str = Query("", max_length=160),
        limit: int = Query(50, ge=1, le=200),
    ) -> dict[str, Any]:
        return AUTH.lookup_authorities(
            pg_db.pool if pg_db is not None else None,
            q=q,
            scheme=scheme,
            entity_class=entity_class,
            place_id=place_id,
            actor_id=actor_id,
            limit=limit,
        )

    @app.get("/api/atlas/provenance/kb-stats")
    def provenance_kb_stats() -> dict[str, Any]:
        if pg_db is not None:
            with pg_db.pool.connection() as conn:
                wrow = conn.execute(
                    """
                    SELECT
                        count(*) FILTER (WHERE is_work) AS visible_works,
                        count(*) FILTER (WHERE array_length(record_ids, 1) > 1) AS multi_record_works,
                        count(*) FILTER (WHERE array_length(source_kinds, 1) > 1) AS cross_source_works,
                        count(*) FILTER (WHERE is_work AND array_length(place_ids, 1) > 0) AS works_with_places
                    FROM verso_serve.works
                    """
                ).fetchone()
                links_by_type = {
                    r["link_type"]: int(r["n"])
                    for r in conn.execute(
                        "SELECT link_type, count(*) AS n FROM verso_serve.record_links GROUP BY link_type ORDER BY n DESC"
                    ).fetchall()
                }
                auth_by_scheme = {
                    r["scheme"]: int(r["n"])
                    for r in conn.execute(
                        "SELECT scheme, count(*) AS n FROM verso_serve.authorities GROUP BY scheme ORDER BY n DESC"
                    ).fetchall()
                }
                act_row = conn.execute(
                    "SELECT (SELECT count(*) FROM verso_serve.actors) AS actors, (SELECT count(*) FROM verso_serve.event_claims) AS events"
                ).fetchone()
                meta_rows = {
                    r["key"]: r["value"]
                    for r in conn.execute(
                        "SELECT key, value FROM verso_serve.meta WHERE key IN ('akmon_store', 'akmon_generation_id', 'akmon_nodes', 'akmon_edges')"
                    ).fetchall()
                }
            return {
                "akmon_store": meta_rows.get("akmon_store") or None,
                "akmon_generation_id": meta_rows.get("akmon_generation_id") or None,
                "akmon_nodes": int(meta_rows["akmon_nodes"]) if meta_rows.get("akmon_nodes", "").isdigit() else 0,
                "akmon_edges": int(meta_rows["akmon_edges"]) if meta_rows.get("akmon_edges", "").isdigit() else 0,
                "bm25_enabled": True,
                "visible_works": int(wrow["visible_works"]) if wrow else 0,
                "multi_record_works": int(wrow["multi_record_works"]) if wrow else 0,
                "cross_source_works": int(wrow["cross_source_works"]) if wrow else 0,
                "works_with_places": int(wrow["works_with_places"]) if wrow else 0,
                "record_links_total": sum(links_by_type.values()),
                "record_links_by_type": links_by_type,
                "authorities_total": sum(auth_by_scheme.values()),
                "authorities_by_scheme": auth_by_scheme,
                "actors": int(act_row["actors"]) if act_row else 0,
                "event_claims": int(act_row["events"]) if act_row else 0,
            }
        # SQLite fallback
        auths = AUTH.load_authority_seed_yaml()
        by_scheme: dict[str, int] = {}
        for a in auths:
            sc = str(a.get("scheme") or "")
            by_scheme[sc] = by_scheme.get(sc, 0) + 1
        return {
            "visible_works": 0,
            "multi_record_works": 0,
            "cross_source_works": 0,
            "works_with_places": 0,
            "record_links_total": 0,
            "record_links_by_type": {},
            "authorities_total": len(auths),
            "authorities_by_scheme": by_scheme,
            "actors": 0,
            "event_claims": 0,
        }

    @app.get("/api/atlas/provenance/graph/search")
    def provenance_graph_bm25_search(
        q: str = Query(..., min_length=1, max_length=200),
        subtype: str = Query("", max_length=60),
        limit: int = Query(20, ge=1, le=100),
    ) -> dict[str, Any]:
        """BM25 lexical search directly over Akmon's Chronos node table (zero opaque numeric scores exposed)."""
        query_text = q.strip()
        if pg_db is None or not query_text:
            return {"query": query_text, "method": "bm25", "items": [], "total": 0}
        with pg_db.pool.connection() as conn:
            idx_row = conn.execute(
                """
                SELECT tablename, indexname
                FROM pg_indexes
                WHERE schemaname = 'public' AND indexname ~ 'node_text_bm25_visible$'
                LIMIT 1
                """
            ).fetchone()
            if not idx_row:
                return {"query": query_text, "method": "bm25", "items": [], "total": 0}
            tbl, idx = idx_row["tablename"], idx_row["indexname"]
            idx_reg = f"public.{idx}"
            sub_clause = "AND subtype = %s" if subtype.strip() else ""
            cand_limit = min(limit * 4, 200)
            q_params: list[Any] = [query_text, idx_reg]
            if subtype.strip():
                q_params.append(subtype.strip())
            q_params.extend([query_text, idx_reg, cand_limit, limit])
            rows = conn.execute(
                f"""
                WITH ranked AS (
                    SELECT node_id, subtype, attrs,
                           (attrs->>'text') <@> to_bm25query(%s, %s) AS bm25_ord
                    FROM public.{tbl}
                    WHERE deleted = FALSE AND attrs ? 'text'
                      {sub_clause}
                    ORDER BY (attrs->>'text') <@> to_bm25query(%s, %s) ASC
                    LIMIT %s
                )
                SELECT node_id, subtype,
                       coalesce(attrs->>'title', attrs->>'preferred_label', attrs->>'label', attrs->>'name', attrs->>'heading', attrs->>'written', node_id) AS title,
                       left(attrs->>'text', 280) AS excerpt,
                       coalesce(attrs->>'record_id', attrs->>'work_id', attrs->>'actor_id', attrs->>'place_id', attrs->>'external_id', attrs->>'doc_id', '') AS ref_id
                FROM ranked
                WHERE bm25_ord < 0
                ORDER BY bm25_ord ASC, node_id
                LIMIT %s
                """,
                q_params,
            ).fetchall()
        items = [
            {
                "node_id": r["node_id"],
                "subtype": r["subtype"],
                "title": r["title"],
                "excerpt": r["excerpt"],
                "ref_id": r["ref_id"],
            }
            for r in rows
        ]
        return {"query": query_text, "method": "bm25", "items": items, "total": len(items)}

    # -- works on the map (works.py & workfilter.py) ----------------------------------

    def work_answer(read: Any) -> Any:
        if work_index is None or not work_index.available():
            raise HTTPException(404, "The provenance map is not loaded on this server.")
        try:
            return read(work_index)
        except (WK.WorksError, PM.PlacesError, W.RecordsError, RD.ReaderError) as error:
            raise HTTPException(500, f"The works could not be read: {error}.")
        except ValueError as error:
            raise HTTPException(422, str(error))

    @app.get("/api/atlas/provenance/works/year")
    def provenance_works_year(year: int = Query(..., ge=1000, le=3000)) -> dict[str, Any]:
        return work_answer(lambda w: w.year(year))

    def works_filter(
        q: str, y0: Optional[int], y1: Optional[int], how: str, src: str, kind: str,
        place: str, differ: bool = False, held: str = "", differs: str = "",
        sale: str = "", loose: bool = False, pic: bool = False,
    ) -> WF.Filter:
        if differ or differs:
            mark_differences()
        return WF.Filter(
            q=q, y0=y0, y1=y1, how=WF.tokens(how), source=WF.tokens(src), kind=WF.tokens(kind),
            place=place, differ=differ, held=held, differs=differs, sale=sale, loose=loose, pic=pic,
        )

    differ_lock = threading.Lock()
    differ_failed: list[str] = []

    def mark_differences(required: bool = True) -> None:
        finder = work_answer(lambda w: w.finder())
        if finder.differ_mask is not None or finding_store is None:
            return
        with differ_lock:
            if finder.differ_mask is not None or (differ_failed and not required):
                return
            try:
                found = finding_answer(
                    lambda s: [(f["id"], f["check"]) for f in s.data()["bundle"]["findings"] if f["check"] in RECORDS_DIFFER]
                )
                finder.differences_of = lambda records: [{"check": d["check"], "text": d["summary"]} for d in work_differences(records)]
                finder.mark_differ(
                    work_answer(lambda w: [(check, w.records.records_of_finding(i)) for i, check in found]),
                    sorted(RECORDS_DIFFER),
                )
            except Exception as error:
                differ_failed[:] = [str(getattr(error, "detail", error))]
                if required:
                    raise
                logging.getLogger("uvicorn.error").exception("Verso could not read checked differences")

    @app.get("/api/atlas/provenance/works/filter")
    def provenance_works_filter(
        q: str = Query("", max_length=200),
        differ: bool = False,
        differs: str = Query("", max_length=40),
        y0: Optional[int] = Query(None, ge=1000, le=3000),
        y1: Optional[int] = Query(None, ge=1000, le=3000),
        how: str = Query("", max_length=60),
        src: str = Query("", max_length=80),
        kind: str = Query("", max_length=80),
        place: str = Query("", max_length=120),
        held: str = Query("", max_length=120),
        sale: str = Query("", max_length=120),
        loose: bool = False,
        pic: bool = False,
        sort: str = Query("title", max_length=12),
        desc: bool = False,
        offset: int = Query(0, ge=0, le=1_000_000),
        limit: int = Query(50, ge=1, le=200),
        box: str = Query("", max_length=80),
    ) -> dict[str, Any]:
        mark_differences(required=False)
        f = works_filter(q, y0, y1, how, src, kind, place, differ, held, differs, sale, loose, pic)
        return work_answer(lambda w: w.finder().answer(f, sort, desc, offset, limit, WF.box_of(box)))

    @app.get("/api/atlas/provenance/works/filter.csv")
    def provenance_works_filter_csv(
        table: str = Query("works", pattern="^(works|places)$"),
        differ: bool = False,
        differs: str = Query("", max_length=40),
        q: str = Query("", max_length=200),
        y0: Optional[int] = Query(None, ge=1000, le=3000),
        y1: Optional[int] = Query(None, ge=1000, le=3000),
        how: str = Query("", max_length=60),
        src: str = Query("", max_length=80),
        kind: str = Query("", max_length=80),
        place: str = Query("", max_length=120),
        held: str = Query("", max_length=120),
        sale: str = Query("", max_length=120),
        loose: bool = False,
        pic: bool = False,
        sort: str = Query("title", max_length=12),
        desc: bool = False,
    ) -> StreamingResponse:
        f = works_filter(q, y0, y1, how, src, kind, place, differ, held, differs, sale, loose, pic)
        lines = work_answer(lambda w: w.finder().csv_places(f) if table == "places" else w.finder().csv_works(f, sort, desc))
        return StreamingResponse(
            lines,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="verso-{table}.csv"'},
        )

    @app.get("/api/atlas/provenance/works/view")
    def provenance_works_view(
        q: str = Query("", max_length=200),
        differ: bool = False,
        differs: str = Query("", max_length=40),
        y0: Optional[int] = Query(None, ge=1000, le=3000),
        y1: Optional[int] = Query(None, ge=1000, le=3000),
        how: str = Query("", max_length=60),
        src: str = Query("", max_length=80),
        kind: str = Query("", max_length=80),
        place: str = Query("", max_length=120),
        held: str = Query("", max_length=120),
        sale: str = Query("", max_length=120),
        loose: bool = False,
        pic: bool = False,
        box: str = Query("", max_length=80),
    ) -> dict[str, Any]:
        f = works_filter(q, y0, y1, how, src, kind, place, differ, held, differs, sale, loose, pic)
        return work_answer(lambda w: w.finder().view(f, WF.box_of(box)))

    @app.get("/api/atlas/provenance/works/config")
    def provenance_works_config() -> dict[str, Any]:
        return work_answer(lambda w: w.config())

    @app.get("/api/atlas/provenance/works/people")
    def provenance_works_people(
        q: str = Query("", max_length=200),
        offset: int = Query(0, ge=0, le=1_000_000),
        limit: int = Query(50, ge=1, le=200),
    ) -> dict[str, Any]:
        return work_answer(lambda w: w.people(q.strip(), offset, limit))

    @app.get("/api/atlas/provenance/works/lookup")
    def provenance_works_lookup(q: str = Query(..., min_length=2, max_length=200)) -> dict[str, Any]:
        return work_answer(lambda w: w.lookup(q.strip()))

    @app.get("/api/atlas/provenance/works/years")
    def provenance_works_years() -> dict[str, Any]:
        return work_answer(lambda w: w.years())

    @app.get("/api/atlas/provenance/works/opening")
    def provenance_works_opening() -> dict[str, Any]:
        return {"museums": work_answer(lambda w: w.opening())}

    @app.get("/api/atlas/provenance/works/place/{place_id}")
    def provenance_works_place(
        place_id: str,
        year: int = Query(..., ge=1000, le=3000),
        offset: int = Query(0, ge=0, le=1_000_000),
        limit: int = Query(WK.PAGE, ge=1, le=WK.MAX_PAGE),
    ) -> dict[str, Any]:
        found = work_answer(lambda w: w.place(place_id, year, offset, limit))
        if found is None:
            raise HTTPException(404, "No place with this identifier.")
        return found

    @app.get("/api/atlas/provenance/works/findings")
    def provenance_works_findings() -> dict[str, Any]:
        all_findings = finding_answer(lambda s: s.data()["bundle"]["findings"])
        return work_answer(lambda w: w.findings(all_findings))

    @app.get("/api/atlas/provenance/works/list")
    def provenance_works_list(
        q: str = Query("", max_length=200),
        person: str = Query("", max_length=40),
        offset: int = Query(0, ge=0, le=1_000_000),
        limit: int = Query(WK.PAGE, ge=1, le=WK.MAX_PAGE),
    ) -> dict[str, Any]:
        return work_answer(lambda w: w.listing(q.strip(), person, offset, limit))

    @app.get("/api/atlas/provenance/works/notes")
    def provenance_works_notes() -> dict[str, Any]:
        return {"notes": [{k: n[k] for k in ("name", "note", "source", "url")} for n in RD.KNOWN]}

    def work_differences(records: list[str]) -> list[dict[str, str]]:
        if finding_store is None:
            return []
        held, kinds = set(records), {r.split(":")[0] for r in records}

        def about(w: Any, finding: str) -> bool:
            first = (w.records.records_of_finding(finding) or [""])[0]
            return first in held or first.split(":")[0] not in kinds

        ids = work_answer(
            lambda w: [f for f in dict.fromkeys(f for r in records for f in w.records.findings_of(r)) if about(w, f)]
        )
        found = [finding_answer(lambda s, i=i: s.finding(i)) for i in ids]
        return [
            {"id": f["id"], "check": f["check"], "name": f["check_info"]["name"], "summary": f["summary"]}
            for f in found
            if f and f["check"] in RECORDS_DIFFER
        ]

    @app.get("/api/atlas/provenance/works/work/{record_id:path}/dossier")
    def provenance_work_dossier(
        record_id: str,
        request: Request,
        format: str = Query("jsonld", pattern="^(jsonld|markdown)$"),
    ) -> Response:
        found = work_answer(lambda w: w.work(record_id))
        if found is None:
            raise HTTPException(404, "No record with this identifier.")
        enriched = {**found, "differences": work_differences([r["id"] for r in found["records"]])}
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", record_id).strip("_") or "dossier"
        if format == "markdown":
            body = DOS.build_markdown_dossier(enriched)
            return Response(
                body,
                media_type="text/markdown; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="verso-{safe_name}.md"'},
            )
        base_url = str(request.base_url).rstrip("/")
        payload = DOS.build_linked_art_jsonld(enriched, base_url=base_url)
        return JSONResponse(
            payload,
            media_type="application/ld+json",
            headers={"Content-Disposition": f'attachment; filename="verso-{safe_name}.jsonld"'},
        )

    @app.get("/api/atlas/provenance/works/work/{record_id:path}/leads")
    def provenance_work_leads(
        record_id: str,
        limit: int = Query(15, ge=1, le=50),
    ) -> dict[str, Any]:
        found = work_answer(lambda w: w.work(record_id))
        if found is None:
            raise HTTPException(404, "No record with this identifier.")
        return record_answer(lambda s: LD.find_candidate_leads(found, s, limit=limit))

    @app.get("/api/atlas/provenance/works/work/{record_id:path}")
    def provenance_works_work(record_id: str) -> dict[str, Any]:
        found = work_answer(lambda w: w.work(record_id))
        if found is None:
            raise HTTPException(404, "No record with this identifier.")
        return {**found, "differences": work_differences([r["id"] for r in found["records"]])}

    # -- working shortlist (workbench.py) ---------------------------------------------

    def notes_or_refuse() -> W.NotesStore:
        if notes_store is None:
            raise HTTPException(503, "This server has no folder for working notes, so nothing can be saved here.")
        return notes_store

    @app.get("/api/atlas/provenance/shortlist")
    def provenance_shortlist() -> JSONResponse:
        if notes_store is None:
            return JSONResponse({"enabled": False, "items": []}, headers={"Cache-Control": "no-store"})
        if (problem := notes_store.problem()):
            raise HTTPException(500, f"The shortlist could not be read: {problem}.")
        try:
            items, meta = record_answer(lambda s: (notes_store.listing(s), s.meta()))
        except W.NotesError as error:
            raise HTTPException(500, f"The shortlist could not be read: {error}.")
        return JSONResponse(
            {"enabled": True, "items": items, "generation": meta["generation"]},
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/atlas/provenance/shortlist")
    def provenance_shortlist_change(request: Request, data: dict[str, Any] = Body(...)) -> JSONResponse:
        store = notes_or_refuse()
        if (problem := store.problem()):
            raise HTTPException(500, f"The shortlist could not be saved: {problem}.")
        origin = request.headers.get("origin")
        if (
            not origin
            or urlsplit(origin).netloc != request.headers.get("host", "")
            or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"
        ):
            raise HTTPException(403, "The shortlist takes changes only from Verso's own pages.")
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            raise HTTPException(415, "Send the change as JSON.")
        try:
            answer = record_answer(lambda s: store.apply(data, s))
        except ValueError as error:
            raise HTTPException(422, str(error))
        except W.NotesError as error:
            raise HTTPException(500, f"The shortlist could not be saved: {error}.")
        return JSONResponse(answer, headers={"Cache-Control": "no-store"})

    # -- OCR verification and correction queue (ocr_review.py) ------------------------

    def ocr_store_or_refuse() -> OCR.OcrReviewStore:
        if ocr_review_store is None:
            raise HTTPException(503, "This server has no folder for working notes, so OCR reviews cannot be saved here.")
        return ocr_review_store

    @app.get("/api/atlas/provenance/ocr-queue")
    def provenance_ocr_queue(
        status: str = Query("unreviewed", pattern="^(unreviewed|all|verified|corrected|flagged)$"),
        q: str = Query("", max_length=200),
        offset: int = Query(0, ge=0, le=1_000_000),
        limit: int = Query(25, ge=1, le=100),
    ) -> JSONResponse:
        if work_index is not None and hasattr(work_index, "ocr_queue"):
            payload = work_answer(lambda w: w.ocr_queue(status=status, q=q.strip(), offset=offset, limit=limit))
            return JSONResponse(
                {"enabled": ocr_review_store is not None, **payload},
                headers={"Cache-Control": "no-store"},
            )
        # SQLite fallback (demo / local dev mode): inspect card & heidelberg_sale records
        reviews_by_id: dict[str, dict[str, Any]] = {}
        if ocr_review_store is not None and not ocr_review_store.problem():
            for rev in ocr_review_store.listing():
                reviews_by_id[rev["record_id"]] = rev

        def _sqlite_queue(store: Any) -> dict[str, Any]:
            all_items: list[dict[str, Any]] = []
            con = store.db()
            rows = con.execute(
                "SELECT id, kind, title, artist, source, thumb, body FROM records WHERE kind IN ('card', 'heidelberg_sale') ORDER BY id LIMIT 2000"
            ).fetchall()
            for r in rows:
                body = json.loads(r["body"])
                fields = body.get("fields") or []
                adapter = ""
                ocr_fields: dict[str, str] = {}
                for f in fields:
                    if not isinstance(f, dict):
                        continue
                    lbl = str(f.get("label") or "")
                    val = str(f.get("value") or "")
                    if lbl.lower() == "ocr adapter":
                        adapter = val
                    elif lbl.lower().startswith("ocr ") or "(ocr)" in lbl.lower():
                        key = re.sub(r"^ocr\s+|\s*\(ocr\)$", "", lbl, flags=re.I).strip().lower()
                        key = re.sub(r"[^a-z0-9]+", "_", key).strip("_")
                        if key:
                            ocr_fields[key] = val
                # Include explicitly LoRA-extracted records, or any card with images in demo mode
                imgs = body.get("images") or []
                thumb = json.loads(r["thumb"]) if r["thumb"] else None
                if not imgs and isinstance(thumb, dict) and (thumb.get("file") or thumb.get("url")):
                    imgs = [thumb]
                if not adapter and not ocr_fields and not imgs:
                    continue
                src = json.loads(r["source"]) if r["source"] else {}
                rev = reviews_by_id.get(r["id"])
                all_items.append({
                    "id": r["id"],
                    "kind": r["kind"],
                    "kind_label": body.get("kind_label") or r["kind"],
                    "title": r["title"] or "Untitled",
                    "artist": r["artist"] or "",
                    "source_name": src.get("name") or "",
                    "ref": src.get("ref") or "",
                    "url": src.get("url") or "",
                    "adapter": adapter,
                    "ocr_fields": ocr_fields,
                    "images": imgs,
                    "review": rev,
                })
            summary = {
                "total_ocr": len(all_items),
                "unreviewed": sum(1 for x in all_items if x["review"] is None),
                "verified": sum(1 for x in all_items if (x["review"] or {}).get("status") == "verified"),
                "corrected": sum(1 for x in all_items if (x["review"] or {}).get("status") == "corrected"),
                "flagged": sum(1 for x in all_items if (x["review"] or {}).get("status") == "flagged"),
            }
            ql = q.strip().lower()
            filtered = []
            for item in all_items:
                rev = item["review"]
                if status == "unreviewed" and rev is not None:
                    continue
                if status in ("verified", "corrected", "flagged") and (not rev or rev.get("status") != status):
                    continue
                if ql and ql not in (item["id"] + " " + item["title"] + " " + item["artist"] + " " + " ".join(item["ocr_fields"].values())).lower():
                    continue
                filtered.append(item)
            return {
                "total": len(filtered),
                "offset": offset,
                "limit": limit,
                "summary": summary,
                "items": filtered[offset : offset + limit],
            }

        payload = record_answer(_sqlite_queue)
        return JSONResponse(
            {"enabled": ocr_review_store is not None, **payload},
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/atlas/provenance/ocr-reviews")
    def provenance_ocr_reviews(
        record_id: str = Query("", max_length=200),
        status: str = Query("", max_length=20),
    ) -> JSONResponse:
        if ocr_review_store is None:
            return JSONResponse({"enabled": False, "items": [], "review": None}, headers={"Cache-Control": "no-store"})
        if (problem := ocr_review_store.problem()):
            raise HTTPException(500, f"OCR reviews could not be read: {problem}.")
        try:
            if record_id:
                return JSONResponse(
                    {"enabled": True, "review": ocr_review_store.get(record_id)},
                    headers={"Cache-Control": "no-store"},
                )
            return JSONResponse(
                {"enabled": True, "items": ocr_review_store.listing(status=status)},
                headers={"Cache-Control": "no-store"},
            )
        except OCR.OcrReviewError as error:
            raise HTTPException(500, f"OCR reviews could not be read: {error}.")

    @app.get("/api/atlas/provenance/ocr-reviews/export.jsonl")
    def provenance_ocr_reviews_export() -> Response:
        store = ocr_store_or_refuse()
        if (problem := store.problem()):
            raise HTTPException(500, f"OCR reviews could not be exported: {problem}.")
        try:
            body = store.export_jsonl()
        except OCR.OcrReviewError as error:
            raise HTTPException(500, f"OCR reviews could not be exported: {error}.")
        return Response(
            body,
            media_type="application/x-ndjson; charset=utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="verso-ocr-reviews.jsonl"',
                "Cache-Control": "no-store",
            },
        )

    @app.post("/api/atlas/provenance/ocr-reviews")
    def provenance_ocr_review_save(request: Request, data: dict[str, Any] = Body(...)) -> JSONResponse:
        store = ocr_store_or_refuse()
        if (problem := store.problem()):
            raise HTTPException(500, f"OCR review could not be saved: {problem}.")
        origin = request.headers.get("origin")
        if (
            not origin
            or urlsplit(origin).netloc != request.headers.get("host", "")
            or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"
        ):
            raise HTTPException(403, "OCR reviews take changes only from Verso's own pages.")
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            raise HTTPException(415, "Send the OCR review as JSON.")
        try:
            saved = store.save(data, record_store if record_store is not None and record_store.available() else None)
        except ValueError as error:
            raise HTTPException(422, str(error))
        except OCR.OcrReviewError as error:
            raise HTTPException(500, f"OCR review could not be saved: {error}.")
        return JSONResponse({"ok": True, "review": saved}, headers={"Cache-Control": "no-store"})

    # -- Provenance Ask (MCP research chat) -------------------------------------------

    def cited_records(ids: list[str]) -> dict[str, dict[str, Any]] | None:
        if record_store is None or not record_store.available():
            return None
        from .chat.provenance_ids import WHOLE, file_candidates, term_of
        candidates = {cited: file_candidates(cited) for cited in ids}
        held = record_store.titles({c for group in candidates.values() for c in group})
        out: dict[str, dict[str, Any]] = {}
        for cited, group in candidates.items():
            file = next((c for c in group if c in held), None)
            if file is not None:
                row = held[file]
                out[cited] = {"file": file, "title": row["title"], "artist": row["artist"], "kind": row["kind"]}
                term = term_of(cited)
                if term is not None and term not in WHOLE:
                    out[cited]["part"] = term
        return out

    if provenance_chat is _FROM_ENV:
        from .chat import routes as chat_routes
        try:
            provenance_cfg = chat_routes.ChatConfig.provenance_from_env()
            if provenance_cfg.generation is None and pg_db is not None and os.environ.get("ATLAS_PROVENANCE_MCP_URL"):
                with pg_db.pool.connection() as conn:
                    mrow = conn.execute(
                        "SELECT value FROM verso_serve.meta WHERE key = 'akmon_generation_id'"
                    ).fetchone()
                    if mrow and mrow["value"]:
                        provenance_cfg = replace(provenance_cfg, generation=str(mrow["value"]))
        except Exception:
            logging.getLogger("uvicorn.error").exception(
                "ask: the Art provenance Ask settings could not be read; it stays off"
            )
            provenance_cfg = replace(chat_routes.ChatConfig.provenance_defaults(), generation=None)
        provenance_chat = chat_routes.chat_router(
            None,
            provenance_cfg,
            proxy=edge.secret is not None,
            profile=chat_routes.provenance_profile(cited_records),
        )
    if provenance_chat is not None:
        app.include_router(provenance_chat)

    # -- Static frontend (built SPA) --------------------------------------------------

    root = static_root or os.environ.get("VERSO_STATIC_ROOT") or os.environ.get("ATLAS_STATIC_ROOT")
    if root:
        dist = Path(root)
        if not (dist / "index.html").is_file():
            raise RuntimeError(f"VERSO_STATIC_ROOT {dist} has no index.html")
        if (dist / "assets").is_dir():
            app.mount("/assets", BrotliStatic(directory=dist / "assets"), name="assets")

        @app.middleware("http")
        async def static_cache(request: Request, call_next):
            response = await call_next(request)
            path = request.url.path
            if path.startswith("/api/") or "cache-control" in response.headers:
                return response
            response.headers["Cache-Control"] = static_cache_control(path)
            return response

        page_cache: dict[str, Any] = {}

        def index_page() -> tuple[str, str]:
            stamp = (dist / "index.html").stat().st_mtime_ns
            if page_cache.get("stamp") != stamp:
                html = (dist / "index.html").read_text(encoding="utf-8")
                page_cache.update(stamp=stamp, html=html, digest=hashlib.sha256(html.encode()).hexdigest()[:16])
            return page_cache["html"], page_cache["digest"]

        def spa_page(request: Request, full_path: str = "") -> Response:
            raw_html, _digest = index_page()
            html = PF.page_shell(raw_html) if PF.is_page(full_path) else raw_html
            guard = edge_of(request)
            policy = guard.page_policy(html, request.scope) if guard else None
            mode_tag = policy[0] if policy else "off"
            etag = f'"{hashlib.sha256(f"{mode_tag}:{html}".encode()).hexdigest()[:16]}"'
            headers = {"Cache-Control": NO_CACHE, "ETag": etag}
            if request.headers.get("if-none-match") == etag:
                return Response(status_code=304, headers=headers)
            if policy:
                headers[policy[0]] = policy[1]
            return Response(html, media_type="text/html", headers=headers)

        @app.get("/", include_in_schema=False)
        def root_page(request: Request) -> Response:
            return spa_page(request, "")

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa_or_file(full_path: str, request: Request) -> Response:
            if full_path.startswith("api/"):
                raise HTTPException(404, "Not found.")
            candidate = (dist / full_path).resolve()
            if candidate.is_file() and candidate.is_relative_to(dist.resolve()):
                return FileResponse(candidate)
            return spa_page(request, full_path)

    return app


app = create_app()
