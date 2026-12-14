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
import time
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

from fastapi import Body, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import actor_network as ANET
from . import auth as USER_AUTH
from . import authorities as AUTH
from . import dossier as DOS
from . import findings as PF
from . import leads as LD
from . import network as NET
from . import ocr_review as OCR
from . import ontology_views as ONT
from . import placemap as PM
from . import reader as RD
from . import visual_search as VS
from . import workbench as W
from . import workfilter as WF
from . import works as WK
from . import workspaces as WS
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
        request: Request,
        check: str = Query("", max_length=40),
        q: str = Query("", max_length=200),
        status: str = Query("", max_length=24),
        mine: bool = Query(False),
        offset: int = OFFSET(),
        limit: int = LIMIT(),
    ) -> dict[str, Any]:
        reviewer_uid = ""
        if mine:
            user = USER_AUTH.get_current_user(pg_db, request)
            if not user:
                return {"total": 0, "matched": 0, "by_check": {}, "by_decision": {"unreviewed": 0, "confirmed": 0, "needs_research": 0, "not_applicable": 0}, "items": []}
            reviewer_uid = user["id"]

        def read(s: PF.FindingsStore) -> dict[str, Any]:
            try:
                if pg_db is not None and type(s).__name__ == "PgFindingsStore":
                    return s.findings(check=check, q=q, offset=offset, limit=limit, status=status, reviewer_user_id=reviewer_uid)  # type: ignore[call-arg]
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

    _FINDING_REVIEW_DECISIONS = frozenset({"unreviewed", "confirmed", "needs_research", "not_applicable"})

    @app.post("/api/atlas/provenance/findings/{finding_id:path}/review")
    def provenance_finding_review(
        finding_id: str,
        request: Request,
        data: dict[str, Any] = Body(...),
    ) -> JSONResponse:
        if pg_db is None:
            raise HTTPException(503, "Finding reviews require PostgreSQL.")
        origin = request.headers.get("origin")
        if (
            not origin
            or urlsplit(origin).netloc != request.headers.get("host", "")
            or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"
        ):
            raise HTTPException(403, "Finding reviews take changes only from Verso's own pages.")
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            raise HTTPException(415, "Send the finding review as JSON.")

        user = USER_AUTH.get_current_user(pg_db, request)
        if USER_AUTH.auth_required_for_ai() and user is None:
            raise HTTPException(401, "Sign in with a free Verso account to record curatorial determinations.")

        decision = str(data.get("decision") or "").strip().lower()
        if decision not in _FINDING_REVIEW_DECISIONS:
            raise HTTPException(422, f"Invalid decision {decision!r}; expected one of {sorted(_FINDING_REVIEW_DECISIONS)}.")
        note = str(data.get("note") or "").strip()[:1000]
        reviewer = (user["display_name"] if user else str(data.get("reviewer") or "").strip())[:120]
        user_id = user["id"] if user else ""

        with pg_db.pool.connection() as conn:
            _ensure_triage_tables(conn)
            frow = conn.execute("SELECT id, title FROM verso_serve.findings WHERE id = %s", (finding_id,)).fetchone()
            if not frow:
                raise HTTPException(404, f"Finding {finding_id!r} was not found.")
            saved = conn.execute(
                """
                INSERT INTO verso_app.finding_reviews (finding_id, decision, note, reviewer, user_id, updated_at)
                VALUES (%s, %s, %s, %s, %s, now())
                ON CONFLICT (finding_id) DO UPDATE SET
                    decision = EXCLUDED.decision,
                    note = EXCLUDED.note,
                    reviewer = EXCLUDED.reviewer,
                    user_id = EXCLUDED.user_id,
                    updated_at = now()
                RETURNING finding_id, decision, note, reviewer, user_id, updated_at
                """,
                (finding_id, decision, note, reviewer, user_id),
            ).fetchone()
            _record_triage_event(
                conn,
                queue_kind="finding",
                target_id=finding_id,
                decision=decision,
                note=note,
                user_id=user_id,
                reviewer_name=reviewer,
            )
            conn.commit()
        return JSONResponse(
            {
                "ok": True,
                "review": {
                    "finding_id": str(saved["finding_id"]),
                    "decision": str(saved["decision"]),
                    "note": str(saved["note"] or ""),
                    "reviewer": str(saved["reviewer"] or ""),
                    "user_id": str(saved["user_id"] or ""),
                    "updated_at": saved["updated_at"].isoformat() if saved["updated_at"] is not None else None,
                },
            },
            headers={"Cache-Control": "no-store"},
        )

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

    # Allowlisted same-origin proxy for CC0 open-museum IIIF thumbnails (prevents browser ORB
    # blocks on e.g. Art Institute of Chicago IIIF URLs without exposing an open SSRF proxy).
    _ALLOWED_EXT_IMAGE_HOSTS = frozenset({
        "www.artic.edu",
        "openaccess-cdn.clevelandart.org",
        "images.metmuseum.org",
        "iip.smk.dk",
        "iip-thumb.smk.dk",
        "upload.wikimedia.org",
        "lh3.googleusercontent.com",
        "iiif.micr.io",
        "digi.ub.uni-heidelberg.de",
    })
    _ext_img_cache: dict[str, tuple[bytes, str]] = {}
    _ext_img_lock = threading.Lock()

    @app.get("/api/atlas/provenance/ext-image")
    def provenance_ext_image(url: str = Query(..., max_length=600)) -> Response:
        parts = urlsplit(url.strip())
        if parts.scheme != "https" or (parts.hostname or "").lower() not in _ALLOWED_EXT_IMAGE_HOSTS:
            raise HTTPException(400, "External image host is not on the Verso CC0 museum allowlist.")
        clean_url = parts.geturl()
        with _ext_img_lock:
            cached = _ext_img_cache.get(clean_url)
        if cached is not None:
            return Response(
                cached[0],
                media_type=cached[1],
                headers={"Cache-Control": "public, max-age=604800, immutable", "Cross-Origin-Resource-Policy": "same-origin"},
            )
        try:
            import urllib.request as _urlreq

            req = _urlreq.Request(clean_url, headers={"User-Agent": "VersoMuseumProxy/1.0 (MIT CSAIL; CC0 research)"})
            with _urlreq.urlopen(req, timeout=12) as resp:
                ct = (resp.headers.get("Content-Type") or "image/jpeg").split(";")[0].strip().lower()
                if not ct.startswith("image/"):
                    raise HTTPException(502, "Upstream did not return an image.")
                raw = resp.read(8_000_000)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(502, "Could not fetch open-museum image.")
        with _ext_img_lock:
            if len(_ext_img_cache) >= 256:
                _ext_img_cache.pop(next(iter(_ext_img_cache)))
            _ext_img_cache[clean_url] = (raw, ct)
        return Response(
            raw,
            media_type=ct,
            headers={"Cache-Control": "public, max-age=604800, immutable", "Cross-Origin-Resource-Policy": "same-origin"},
        )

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

    @app.get("/api/atlas/provenance/actors/{actor_id:path}")
    def provenance_actor_dossier(
        actor_id: str,
        limit: int = Query(80, ge=1, le=200),
    ) -> dict[str, Any]:
        if pg_db is None:
            raise HTTPException(503, "Actor dossiers require the PostgreSQL serving backend.")
        dossier = ANET.query_actor_dossier_pg(pg_db.pool, actor_id, limit=limit)
        if dossier is None:
            raise HTTPException(404, f"Actor {actor_id!r} was not found.")
        return dossier

    @app.get("/api/atlas/provenance/graph-context/{record_id:path}")
    def provenance_record_graph_context(record_id: str) -> dict[str, Any]:
        if pg_db is None:
            return ONT.get_record_graph_context(None, record_id)
        return ONT.get_record_graph_context(pg_db.pool, record_id)

    @app.get("/api/atlas/provenance/collections")
    def provenance_collections_list(
        q: str = Query("", max_length=200),
        kind: str = Query("", max_length=60),
        offset: int = Query(0, ge=0, le=100_000),
        limit: int = Query(40, ge=1, le=100),
    ) -> dict[str, Any]:
        return ONT.list_collections(pg_db.pool if pg_db is not None else None, q=q, kind=kind, limit=limit, offset=offset)

    @app.get("/api/atlas/provenance/collections/{collection_id:path}")
    def provenance_collection_dossier(
        collection_id: str,
        offset: int = Query(0, ge=0, le=100_000),
        limit: int = Query(50, ge=1, le=100),
    ) -> dict[str, Any]:
        if pg_db is None:
            raise HTTPException(503, "Collection dossiers require the PostgreSQL serving backend.")
        dossier = ONT.get_collection_dossier(pg_db.pool, collection_id, limit=limit, offset=offset)
        if dossier is None:
            raise HTTPException(404, f"Collection {collection_id!r} was not found.")
        return dossier

    @app.get("/api/atlas/provenance/sales")
    def provenance_sales_list(
        q: str = Query("", max_length=200),
        city: str = Query("", max_length=120),
        year_from: Optional[int] = Query(None, ge=1500, le=2030),
        year_to: Optional[int] = Query(None, ge=1500, le=2030),
        nazi_era: bool = Query(False),
        offset: int = Query(0, ge=0, le=100_000),
        limit: int = Query(40, ge=1, le=100),
    ) -> dict[str, Any]:
        return ONT.list_sales(
            pg_db.pool if pg_db is not None else None,
            q=q,
            city=city,
            year_from=year_from,
            year_to=year_to,
            nazi_era=nazi_era,
            limit=limit,
            offset=offset,
        )

    @app.get("/api/atlas/provenance/sales/{sale_id:path}")
    def provenance_sale_dossier(
        sale_id: str,
        offset: int = Query(0, ge=0, le=100_000),
        limit: int = Query(60, ge=1, le=100),
    ) -> dict[str, Any]:
        if pg_db is None:
            raise HTTPException(503, "Sale dossiers require the PostgreSQL serving backend.")
        dossier = ONT.get_sale_dossier(pg_db.pool, sale_id, limit=limit, offset=offset)
        if dossier is None:
            raise HTTPException(404, f"Auction sale {sale_id!r} was not found.")
        return dossier

    @app.get("/api/atlas/provenance/entities/{entity_type}/{entity_id:path}")
    def provenance_entity_dossier(
        entity_type: str,
        entity_id: str,
        offset: int = Query(0, ge=0, le=100_000),
        limit: int = Query(50, ge=1, le=100),
    ) -> dict[str, Any]:
        if entity_type not in ("person", "organization"):
            raise HTTPException(400, "Entity type must be 'person' or 'organization'.")
        if pg_db is None:
            raise HTTPException(503, "Entity dossiers require the PostgreSQL serving backend.")
        dossier = ONT.get_entity_dossier(pg_db.pool, entity_type, entity_id, limit=limit, offset=offset)
        if dossier is None:
            raise HTTPException(404, f"{entity_type.title()} {entity_id!r} was not found.")
        return dossier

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

    _kb_stats_lock = threading.Lock()
    _kb_stats_cache: dict[str, Any] = {"at": 0.0, "data": None}

    @app.get("/api/atlas/provenance/kb-stats")
    def provenance_kb_stats() -> dict[str, Any]:
        if pg_db is not None:
            now = time.monotonic()
            with _kb_stats_lock:
                if _kb_stats_cache["data"] is not None and now - _kb_stats_cache["at"] < 300.0:
                    return _kb_stats_cache["data"]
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
                live_gen: str | None = None
                has_vgen = conn.execute("SELECT to_regclass('okg.v_generations') AS reg").fetchone()
                if has_vgen and has_vgen["reg"]:
                    grow = conn.execute(
                        """
                        SELECT id FROM okg.v_generations
                        WHERE deployment_name = 'provenance' AND status = 'published'
                        ORDER BY published_at DESC NULLS LAST
                        LIMIT 1
                        """
                    ).fetchone()
                    if grow and grow["id"]:
                        live_gen = str(grow["id"])
            res = {
                "akmon_store": meta_rows.get("akmon_store") or ("chronos" if live_gen else None),
                "akmon_generation_id": live_gen or meta_rows.get("akmon_generation_id") or None,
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
            with _kb_stats_lock:
                _kb_stats_cache["at"] = now
                _kb_stats_cache["data"] = res
            return res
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
        sort: str = Query("featured", max_length=12),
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
        sort: str = Query("featured", max_length=12),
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
        request: Request,
        status: str = Query("unreviewed", pattern="^(unreviewed|all|verified|corrected|flagged)$"),
        q: str = Query("", max_length=200),
        mine: bool = Query(False),
        offset: int = Query(0, ge=0, le=1_000_000),
        limit: int = Query(25, ge=1, le=100),
    ) -> JSONResponse:
        reviewer_uid = ""
        if mine:
            user = USER_AUTH.get_current_user(pg_db, request)
            if not user:
                return JSONResponse(
                    {
                        "enabled": ocr_review_store is not None,
                        "total": 0,
                        "offset": offset,
                        "limit": limit,
                        "summary": {"total_ocr": 0, "unreviewed": 0, "verified": 0, "corrected": 0, "flagged": 0},
                        "items": [],
                    },
                    headers={"Cache-Control": "no-store"},
                )
            reviewer_uid = user["id"]
        if work_index is not None and hasattr(work_index, "ocr_queue"):
            payload = work_answer(
                lambda w: w.ocr_queue(status=status, q=q.strip(), offset=offset, limit=limit, reviewer_user_id=reviewer_uid)
            )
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
        user = USER_AUTH.get_current_user(pg_db, request)
        if pg_db is not None and USER_AUTH.auth_required_for_ai() and user is None:
            raise HTTPException(401, "Sign in with a free Verso account to save OCR verifications.")
        payload = dict(data)
        if user is not None:
            payload["reviewer"] = user["display_name"]
            payload["user_id"] = user["id"]
        try:
            saved = store.save(payload, record_store if record_store is not None and record_store.available() else None)
        except ValueError as error:
            raise HTTPException(422, str(error))
        except OCR.OcrReviewError as error:
            raise HTTPException(500, f"OCR review could not be saved: {error}.")
        if work_index is not None and hasattr(work_index, "_ocr_summary_cache"):
            work_index._ocr_summary_cache = None
        if pg_db is not None:
            try:
                with pg_db.pool.connection() as conn:
                    _ensure_triage_tables(conn)
                    _record_triage_event(
                        conn,
                        queue_kind="ocr",
                        target_id=str(saved.get("record_id") or ""),
                        decision=str(saved.get("status") or ""),
                        note=str(saved.get("note") or ""),
                        user_id=user["id"] if user else "",
                        reviewer_name=str(saved.get("reviewer") or ""),
                    )
                    conn.commit()
            except Exception:
                pass
        return JSONResponse({"ok": True, "review": saved}, headers={"Cache-Control": "no-store"})

    # -- Visual & Candidate Match Review Queue (unmerged leads + Akmon write-back) -----

    _LINK_REVIEW_DECISIONS = frozenset({"unreviewed", "verified", "rejected", "disputed"})
    _MATCH_QUEUE_TYPES = ("visual_candidate", "candidate_match")
    _FORBIDDEN_LINK_ATTRS = frozenset({"match_score", "score", "internal_mv_sim", "persecuted"})
    _triage_schema_ready = False

    def _ensure_triage_tables(conn: Any) -> None:
        nonlocal _triage_schema_ready
        if _triage_schema_ready:
            return
        conn.execute("CREATE SCHEMA IF NOT EXISTS verso_app")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS verso_app.link_reviews (
                link_id TEXT PRIMARY KEY,
                decision TEXT NOT NULL CHECK (decision IN ('unreviewed', 'verified', 'rejected', 'disputed')),
                note TEXT NOT NULL DEFAULT '',
                reviewer TEXT NOT NULL DEFAULT '',
                user_id TEXT NOT NULL DEFAULT '',
                akmon_synced BOOLEAN NOT NULL DEFAULT FALSE,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
        conn.execute("ALTER TABLE verso_app.link_reviews ADD COLUMN IF NOT EXISTS user_id TEXT NOT NULL DEFAULT ''")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS verso_app.finding_reviews (
                finding_id TEXT PRIMARY KEY,
                decision TEXT NOT NULL CHECK (decision IN ('unreviewed', 'confirmed', 'needs_research', 'not_applicable')),
                note TEXT NOT NULL DEFAULT '',
                reviewer TEXT NOT NULL DEFAULT '',
                user_id TEXT NOT NULL DEFAULT '',
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS verso_app.triage_events (
                id BIGSERIAL PRIMARY KEY,
                queue_kind TEXT NOT NULL,
                target_id TEXT NOT NULL,
                decision TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                user_id TEXT NOT NULL DEFAULT '',
                reviewer_name TEXT NOT NULL DEFAULT '',
                created_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_va_triage_events_user ON verso_app.triage_events (user_id, created_at DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_va_triage_events_target ON verso_app.triage_events (queue_kind, target_id, created_at DESC)")
        _triage_schema_ready = True

    def _record_triage_event(
        conn: Any,
        *,
        queue_kind: str,
        target_id: str,
        decision: str,
        note: str,
        user_id: str,
        reviewer_name: str,
    ) -> None:
        conn.execute(
            """
            INSERT INTO verso_app.triage_events (queue_kind, target_id, decision, note, user_id, reviewer_name)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (queue_kind, target_id, decision, note[:1000], user_id, reviewer_name[:120]),
        )

    def _compact_record_side(row_id: str, kind: str, kind_label: str, title: str, artist: str,
                             source: Any, picture_file: str, body: Any) -> dict[str, Any]:
        src = source if isinstance(source, dict) else {}
        body_dict = body if isinstance(body, dict) else {}
        raw_fields = body_dict.get("fields") or []
        fields: list[dict[str, str]] = []
        for f in raw_fields:
            if not isinstance(f, dict):
                continue
            lbl = str(f.get("label") or "").strip()
            val = str(f.get("value") or "").strip()
            if not lbl or not val or lbl.lower() in _FORBIDDEN_LINK_ATTRS:
                continue
            fields.append({"label": lbl, "value": val[:500]})
            if len(fields) >= 8:
                break
        pic = picture_file or ""
        image_url = ""
        for img in (body_dict.get("images") or []):
            if isinstance(img, dict):
                if not pic and img.get("file"):
                    pic = str(img["file"])
                if not image_url and img.get("url"):
                    image_url = str(img["url"])
                if pic or image_url:
                    break
        return {
            "id": row_id,
            "kind": kind or "",
            "kind_label": kind_label or kind or "",
            "title": title or row_id,
            "artist": artist or "",
            "source": {
                "name": str(src.get("name") or ""),
                "ref": str(src.get("ref") or ""),
                "url": str(src.get("url") or ""),
                "licence": str(src.get("licence") or ""),
            },
            "picture_file": pic,
            "image_url": image_url,
            "fields": fields,
        }

    @app.get("/api/atlas/provenance/triage/my-activity")
    def provenance_triage_my_activity(request: Request) -> JSONResponse:
        if pg_db is None:
            return JSONResponse(
                {"signed_in": False, "user": None, "counts": {"visual_candidate": 0, "candidate_match": 0, "finding": 0, "ocr": 0, "total": 0}, "recent": []},
                headers={"Cache-Control": "no-store"},
            )
        user = USER_AUTH.get_current_user(pg_db, request)
        if user is None:
            return JSONResponse(
                {"signed_in": False, "user": None, "counts": {"visual_candidate": 0, "candidate_match": 0, "finding": 0, "ocr": 0, "total": 0}, "recent": []},
                headers={"Cache-Control": "no-store"},
            )
        uid = user["id"]
        with pg_db.pool.connection() as conn:
            _ensure_triage_tables(conn)
            conn.execute("ALTER TABLE verso_app.ocr_reviews ADD COLUMN IF NOT EXISTS user_id TEXT NOT NULL DEFAULT ''")
            conn.commit()
            link_counts = conn.execute(
                """
                SELECT l.link_type, count(*) AS n
                FROM verso_app.link_reviews lr
                JOIN verso_serve.record_links l ON l.id = lr.link_id
                WHERE lr.user_id = %s AND lr.decision <> 'unreviewed'
                GROUP BY l.link_type
                """,
                (uid,),
            ).fetchall()
            vis_n = 0
            cand_n = 0
            for r in link_counts:
                if r["link_type"] == "visual_candidate":
                    vis_n = int(r["n"])
                elif r["link_type"] == "candidate_match":
                    cand_n = int(r["n"])
            find_n = int(
                conn.execute(
                    "SELECT count(*) AS n FROM verso_app.finding_reviews WHERE user_id = %s AND decision <> 'unreviewed'",
                    (uid,),
                ).fetchone()["n"]
            )
            ocr_n = int(
                conn.execute(
                    "SELECT count(*) AS n FROM verso_app.ocr_reviews WHERE user_id = %s",
                    (uid,),
                ).fetchone()["n"]
            )
            ev_rows = conn.execute(
                """
                SELECT e.id, e.queue_kind, e.target_id, e.decision, e.note, e.created_at,
                       coalesce(f.title, r.title, rb.title, ra.title, e.target_id) AS title,
                       coalesce(f.artist, r.artist, rb.artist, ra.artist, '') AS artist
                FROM verso_app.triage_events e
                LEFT JOIN verso_serve.findings f ON e.queue_kind = 'finding' AND f.id = e.target_id
                LEFT JOIN verso_serve.records r ON e.queue_kind = 'ocr' AND r.id = e.target_id
                LEFT JOIN verso_serve.record_links l ON e.queue_kind IN ('visual_candidate', 'candidate_match') AND l.id = e.target_id
                LEFT JOIN verso_serve.records ra ON ra.id = l.a
                LEFT JOIN verso_serve.records rb ON rb.id = l.b
                WHERE e.user_id = %s
                ORDER BY e.created_at DESC
                LIMIT 30
                """,
                (uid,),
            ).fetchall()

        recent = [
            {
                "id": int(r["id"]),
                "queue_kind": str(r["queue_kind"]),
                "target_id": str(r["target_id"]),
                "decision": str(r["decision"]),
                "note": str(r["note"] or ""),
                "title": str(r["title"] or r["target_id"]),
                "artist": str(r["artist"] or ""),
                "created_at": r["created_at"].isoformat() if r["created_at"] is not None else None,
            }
            for r in ev_rows
        ]
        return JSONResponse(
            {
                "signed_in": True,
                "user": user,
                "counts": {
                    "visual_candidate": vis_n,
                    "candidate_match": cand_n,
                    "finding": find_n,
                    "ocr": ocr_n,
                    "total": vis_n + cand_n + find_n + ocr_n,
                },
                "recent": recent,
            },
            headers={"Cache-Control": "no-store"},
        )

    _PAIR_GROUP_SQL = {
        "cross_museum": (
            "(ra.kind IN ('museum','cleveland_open','aic_open','met_open','smk_open') "
            "OR rb.kind IN ('museum','cleveland_open','aic_open','met_open','smk_open')) "
            "AND (ra.kind IN ('photo','card','err_card','notice','belgium_looted') "
            "OR rb.kind IN ('photo','card','err_card','notice','belgium_looted'))"
        ),
        "auction_lot": "(ra.kind = 'sale_lot' OR rb.kind = 'sale_lot')",
        "dealer_museum": "(ra.kind = 'knoedler' OR rb.kind = 'knoedler')",
        "wartime_wikidata": "(ra.kind IN ('wikidata','wikidata_entry') OR rb.kind IN ('wikidata','wikidata_entry'))",
    }

    @app.get("/api/atlas/provenance/match-queue")
    def provenance_match_queue(
        request: Request,
        kind: str = Query("all", max_length=32),
        decision: str = Query("all", max_length=24),
        pair: str = Query("all", max_length=32),
        mine: bool = Query(False),
        q: str = Query("", max_length=200),
        offset: int = Query(0, ge=0),
        limit: int = Query(30, ge=1, le=100),
    ) -> JSONResponse:
        if pg_db is None:
            return JSONResponse(
                {
                    "enabled": False,
                    "total": 0,
                    "offset": offset,
                    "limit": limit,
                    "counts_by_kind": {"visual_candidate": 0, "candidate_match": 0},
                    "counts_by_decision": {"unreviewed": 0, "verified": 0, "rejected": 0, "disputed": 0},
                    "counts_by_pair": {},
                    "items": [],
                },
                headers={"Cache-Control": "no-store"},
            )
        kind_clean = kind.strip().lower()
        if kind_clean not in ("all", "visual_candidate", "candidate_match"):
            kind_clean = "all"
        dec_clean = decision.strip().lower()
        if dec_clean not in ("all", "unreviewed", "verified", "rejected", "disputed"):
            dec_clean = "all"
        pair_clean = pair.strip().lower()
        if pair_clean not in ("all", *_PAIR_GROUP_SQL.keys()):
            pair_clean = "all"
        q_clean = q.strip()
        user = USER_AUTH.get_current_user(pg_db, request) if mine else None
        if mine and user is None:
            return JSONResponse(
                {
                    "enabled": True,
                    "total": 0,
                    "offset": offset,
                    "limit": limit,
                    "counts_by_kind": {"visual_candidate": 0, "candidate_match": 0},
                    "counts_by_decision": {"unreviewed": 0, "verified": 0, "rejected": 0, "disputed": 0},
                    "counts_by_pair": {},
                    "items": [],
                },
                headers={"Cache-Control": "no-store"},
            )

        with pg_db.pool.connection() as conn:
            _ensure_triage_tables(conn)
            conn.commit()

            kind_rows = conn.execute(
                """
                SELECT link_type, count(*) AS n
                FROM verso_serve.record_links
                WHERE link_type = ANY(%s)
                GROUP BY link_type
                """,
                (list(_MATCH_QUEUE_TYPES),),
            ).fetchall()
            counts_by_kind = {"visual_candidate": 0, "candidate_match": 0}
            for kr in kind_rows:
                counts_by_kind[str(kr["link_type"])] = int(kr["n"])

            active_types = list(_MATCH_QUEUE_TYPES) if kind_clean == "all" else [kind_clean]
            dec_sql = """
                SELECT coalesce(lr.decision, CASE WHEN l.disputed THEN 'disputed' ELSE 'unreviewed' END) AS dec,
                       count(*) AS n
                FROM verso_serve.record_links l
                LEFT JOIN verso_serve.records ra ON ra.id = l.a
                LEFT JOIN verso_serve.records rb ON rb.id = l.b
                LEFT JOIN verso_app.link_reviews lr ON lr.link_id = l.id
                WHERE l.link_type = ANY(%s)
            """
            dec_params: list[Any] = [active_types]
            if pair_clean in _PAIR_GROUP_SQL:
                dec_sql += f" AND ({_PAIR_GROUP_SQL[pair_clean]})"
            dec_sql += " GROUP BY dec"
            counts_by_decision = {"unreviewed": 0, "verified": 0, "rejected": 0, "disputed": 0}
            for dr in conn.execute(dec_sql, dec_params).fetchall():
                dkey = str(dr["dec"])
                if dkey in counts_by_decision:
                    counts_by_decision[dkey] = int(dr["n"])

            pair_row = conn.execute(
                f"""
                SELECT
                    count(*) FILTER (WHERE {_PAIR_GROUP_SQL['cross_museum']}) AS cross_museum,
                    count(*) FILTER (WHERE {_PAIR_GROUP_SQL['auction_lot']}) AS auction_lot,
                    count(*) FILTER (WHERE {_PAIR_GROUP_SQL['dealer_museum']}) AS dealer_museum,
                    count(*) FILTER (WHERE {_PAIR_GROUP_SQL['wartime_wikidata']}) AS wartime_wikidata
                FROM verso_serve.record_links l
                LEFT JOIN verso_serve.records ra ON ra.id = l.a
                LEFT JOIN verso_serve.records rb ON rb.id = l.b
                WHERE l.link_type = ANY(%s)
                """,
                (active_types,),
            ).fetchone()
            counts_by_pair = {
                k: int(pair_row[k]) if pair_row and pair_row[k] is not None else 0
                for k in ("cross_museum", "auction_lot", "dealer_museum", "wartime_wikidata")
            }

            where_clauses = ["l.link_type = ANY(%s)"]
            params: list[Any] = [active_types]
            if dec_clean != "all":
                where_clauses.append(
                    "coalesce(lr.decision, CASE WHEN l.disputed THEN 'disputed' ELSE 'unreviewed' END) = %s"
                )
                params.append(dec_clean)
            if pair_clean in _PAIR_GROUP_SQL:
                where_clauses.append(f"({_PAIR_GROUP_SQL[pair_clean]})")
            if mine and user is not None:
                where_clauses.append("lr.user_id = %s")
                params.append(user["id"])
            if q_clean:
                like = f"%{q_clean}%"
                where_clauses.append(
                    "(ra.title ILIKE %s OR ra.artist ILIKE %s OR rb.title ILIKE %s OR rb.artist ILIKE %s "
                    "OR l.a ILIKE %s OR l.b ILIKE %s OR l.why ILIKE %s)"
                )
                params.extend([like] * 7)

            where_sql = " AND ".join(where_clauses)
            total = int(
                conn.execute(
                    f"""
                    SELECT count(*) AS n
                    FROM verso_serve.record_links l
                    LEFT JOIN verso_serve.records ra ON ra.id = l.a
                    LEFT JOIN verso_serve.records rb ON rb.id = l.b
                    LEFT JOIN verso_app.link_reviews lr ON lr.link_id = l.id
                    WHERE {where_sql}
                    """,
                    params,
                ).fetchone()["n"]
            )

            # High-value curatorial ranking:
            # 1. Unreviewed/disputed first
            # 2. Cross-museum / forced-sale / ERR / MNR leads prioritized above generic wikidata-only pairs
            # 3. Highest RootSIFT/MAGSAC geometric keypoint inlier count DESC when present
            rows = conn.execute(
                f"""
                SELECT
                    l.id AS link_id, l.a, l.b, l.link_type, l.tier, l.identifier_kind, l.identifier_value,
                    l.disputed, l.why,
                    coalesce(lr.decision, CASE WHEN l.disputed THEN 'disputed' ELSE 'unreviewed' END) AS decision,
                    coalesce(lr.note, '') AS note,
                    coalesce(lr.reviewer, '') AS reviewer,
                    coalesce(lr.user_id, '') AS user_id,
                    coalesce(lr.akmon_synced, FALSE) AS akmon_synced,
                    lr.updated_at,
                    ra.kind AS a_kind, ra.kind_label AS a_kind_label, ra.title AS a_title,
                    ra.artist AS a_artist, ra.source AS a_source, ra.picture_file AS a_pic, ra.body AS a_body,
                    rb.kind AS b_kind, rb.kind_label AS b_kind_label, rb.title AS b_title,
                    rb.artist AS b_artist, rb.source AS b_source, rb.picture_file AS b_pic, rb.body AS b_body
                FROM verso_serve.record_links l
                LEFT JOIN verso_serve.records ra ON ra.id = l.a
                LEFT JOIN verso_serve.records rb ON rb.id = l.b
                LEFT JOIN verso_app.link_reviews lr ON lr.link_id = l.id
                WHERE {where_sql}
                ORDER BY
                    CASE coalesce(lr.decision, CASE WHEN l.disputed THEN 'disputed' ELSE 'unreviewed' END)
                        WHEN 'unreviewed' THEN 0 WHEN 'disputed' THEN 1 WHEN 'verified' THEN 2 ELSE 3 END,
                    CASE
                        WHEN l.link_type = 'visual_candidate' AND (
                            ra.kind IN ('museum','cleveland_open','aic_open','met_open','smk_open')
                            OR rb.kind IN ('museum','cleveland_open','aic_open','met_open','smk_open')
                        ) THEN 0
                        WHEN l.link_type = 'candidate_match' AND (
                            ra.kind IN ('sale_lot','err_card','belgium_looted','notice')
                            OR rb.kind IN ('sale_lot','err_card','belgium_looted','notice')
                        ) THEN 0
                        ELSE 1
                    END,
                    CASE
                        WHEN l.identifier_value ~ '^inliers:[0-9]+$'
                        THEN -substring(l.identifier_value FROM '^inliers:([0-9]+)$')::int
                        WHEN l.why ~ '([0-9]+) RootSIFT/MAGSAC'
                        THEN -substring(l.why FROM '([0-9]+) RootSIFT/MAGSAC')::int
                        ELSE 0
                    END,
                    l.id
                OFFSET %s LIMIT %s
                """,
                [*params, offset, limit],
            ).fetchall()

        items = [
            {
                "link_id": str(r["link_id"]),
                "link_type": str(r["link_type"]),
                "tier": str(r["tier"]),
                "identifier_kind": str(r["identifier_kind"]),
                "identifier_value": str(r["identifier_value"]),
                "disputed": bool(r["disputed"]) or str(r["decision"]) == "disputed",
                "why": str(r["why"] or ""),
                "decision": str(r["decision"]),
                "note": str(r["note"] or ""),
                "reviewer": str(r["reviewer"] or ""),
                "user_id": str(r["user_id"] or ""),
                "akmon_synced": bool(r["akmon_synced"]),
                "updated_at": r["updated_at"].isoformat() if r["updated_at"] is not None else None,
                "a": _compact_record_side(
                    str(r["a"]), str(r["a_kind"] or ""), str(r["a_kind_label"] or ""),
                    str(r["a_title"] or r["a"]), str(r["a_artist"] or ""),
                    r["a_source"], str(r["a_pic"] or ""), r["a_body"],
                ),
                "b": _compact_record_side(
                    str(r["b"]), str(r["b_kind"] or ""), str(r["b_kind_label"] or ""),
                    str(r["b_title"] or r["b"]), str(r["b_artist"] or ""),
                    r["b_source"], str(r["b_pic"] or ""), r["b_body"],
                ),
            }
            for r in rows
        ]
        return JSONResponse(
            {
                "enabled": True,
                "total": total,
                "offset": offset,
                "limit": limit,
                "counts_by_kind": counts_by_kind,
                "counts_by_decision": counts_by_decision,
                "counts_by_pair": counts_by_pair,
                "items": items,
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/atlas/provenance/match-queue/{link_id:path}/decision")
    def provenance_match_queue_decision(
        link_id: str,
        request: Request,
        data: dict[str, Any] = Body(...),
    ) -> JSONResponse:
        if pg_db is None:
            raise HTTPException(503, "Match review queue requires PostgreSQL.")
        origin = request.headers.get("origin")
        if (
            not origin
            or urlsplit(origin).netloc != request.headers.get("host", "")
            or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"
        ):
            raise HTTPException(403, "Match review decisions take changes only from Verso's own pages.")
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            raise HTTPException(415, "Send the match review decision as JSON.")

        user = USER_AUTH.get_current_user(pg_db, request)
        if USER_AUTH.auth_required_for_ai() and user is None:
            raise HTTPException(401, "Sign in with a free Verso account to record curatorial determinations.")

        decision = str(data.get("decision") or "").strip().lower()
        if decision not in _LINK_REVIEW_DECISIONS:
            raise HTTPException(422, f"Invalid decision {decision!r}; expected one of {sorted(_LINK_REVIEW_DECISIONS)}.")
        note = str(data.get("note") or "").strip()[:1000]
        reviewer = (user["display_name"] if user else str(data.get("reviewer") or "").strip())[:120]
        user_id = user["id"] if user else ""

        akmon_synced = False
        with pg_db.pool.connection() as conn:
            _ensure_triage_tables(conn)
            link_row = conn.execute(
                "SELECT id, a, b, link_type FROM verso_serve.record_links WHERE id = %s",
                (link_id,),
            ).fetchone()
            if not link_row:
                raise HTTPException(404, f"Candidate link {link_id!r} was not found.")

            # Write back to canonical Akmon Chronos edge table when present in the same database
            try:
                edge_tbl_row = conn.execute(
                    """
                    SELECT tablename FROM pg_tables
                    WHERE schemaname = 'public'
                      AND tablename ~ '^_chronos_.*_okg_graph_edges_[0-9a-f]+$'
                    ORDER BY tablename DESC LIMIT 1
                    """
                ).fetchone()
                if edge_tbl_row and edge_tbl_row["tablename"]:
                    etbl = str(edge_tbl_row["tablename"])
                    src_a, dst_b = f"provrec:{link_row['a']}", f"provrec:{link_row['b']}"
                    patch = json.dumps(
                        {
                            "review_state": decision,
                            "disputed": "true" if decision == "disputed" else "false",
                            "review_note": note,
                            "reviewed_by": reviewer,
                            "reviewed_by_user_id": user_id,
                        },
                        ensure_ascii=False,
                    )
                    cur = conn.execute(
                        f"""
                        UPDATE public.{etbl}
                        SET attrs = coalesce(attrs, '{{}}'::jsonb) || %s::jsonb
                        WHERE deleted = FALSE
                          AND edge_type = %s
                          AND ((src = %s AND dst = %s) OR (src = %s AND dst = %s))
                        """,
                        (patch, str(link_row["link_type"]), src_a, dst_b, dst_b, src_a),
                    )
                    akmon_synced = (cur.rowcount or 0) > 0
            except Exception:
                # Non-fatal if running against a test DB without Akmon physical tables
                akmon_synced = False

            conn.execute(
                "UPDATE verso_serve.record_links SET disputed = %s WHERE id = %s",
                (decision == "disputed", link_id),
            )
            saved = conn.execute(
                """
                INSERT INTO verso_app.link_reviews (link_id, decision, note, reviewer, user_id, akmon_synced, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, now())
                ON CONFLICT (link_id) DO UPDATE SET
                    decision = EXCLUDED.decision,
                    note = EXCLUDED.note,
                    reviewer = EXCLUDED.reviewer,
                    user_id = EXCLUDED.user_id,
                    akmon_synced = EXCLUDED.akmon_synced,
                    updated_at = now()
                RETURNING link_id, decision, note, reviewer, user_id, akmon_synced, updated_at
                """,
                (link_id, decision, note, reviewer, user_id, akmon_synced),
            ).fetchone()
            _record_triage_event(
                conn,
                queue_kind=str(link_row["link_type"]),
                target_id=link_id,
                decision=decision,
                note=note,
                user_id=user_id,
                reviewer_name=reviewer,
            )
            conn.commit()

        return JSONResponse(
            {
                "ok": True,
                "review": {
                    "link_id": str(saved["link_id"]),
                    "decision": str(saved["decision"]),
                    "note": str(saved["note"] or ""),
                    "reviewer": str(saved["reviewer"] or ""),
                    "user_id": str(saved["user_id"] or ""),
                    "akmon_synced": bool(saved["akmon_synced"]),
                    "updated_at": saved["updated_at"].isoformat() if saved["updated_at"] is not None else None,
                },
            },
            headers={"Cache-Control": "no-store"},
        )

    # -- Reverse Image Search ("Search by Photo") --------------------------------------

    vis_images_dir = (finding_settings.root / "images") if finding_settings is not None else None
    visual_engine = VS.VisualSearchEngine(images_dir=vis_images_dir)

    @app.get("/api/atlas/provenance/visual-search/status")
    def provenance_visual_search_status() -> JSONResponse:
        return JSONResponse(visual_engine.status(), headers={"Cache-Control": "no-store"})

    @app.post("/api/atlas/provenance/visual-search")
    async def provenance_visual_search(
        request: Request,
        file: UploadFile = File(...),
        limit: int = Query(18, ge=1, le=40),
        verify: bool = Query(True),
    ) -> JSONResponse:
        if USER_AUTH.auth_required_for_ai() and pg_db is not None:
            if USER_AUTH.get_current_user(pg_db, request) is None:
                raise HTTPException(status_code=401, detail="Sign in with a free Verso account to upload photos for AI visual search.")
        USER_AUTH._enforce_rate_limit(request, "visual_upload", limit=12, window_s=60.0)
        st = visual_engine.status()
        if not st["available"]:
            raise HTTPException(status_code=503, detail=st.get("reason") or "Visual search is not enabled on this server.")
        raw = await file.read(VS.MAX_UPLOAD_BYTES + 1)
        if not raw:
            raise HTTPException(status_code=400, detail="Uploaded image is empty.")
        if len(raw) > VS.MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Uploaded image exceeds the 12 MB size limit.")
        import anyio

        try:
            res = await anyio.to_thread.run_sync(lambda: visual_engine.search_image(raw, limit=limit, verify_geometry=verify))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception as exc:
            logging.getLogger("uvicorn.error").exception("visual-search failed")
            raise HTTPException(status_code=500, detail=f"Visual search failed ({type(exc).__name__}).") from exc

        # Enrich with live record metadata (kind_label, canonical title/artist) when available
        if record_store is not None and record_store.available() and res.get("items"):
            rids = [it["record_id"] for it in res["items"]]
            held = await anyio.to_thread.run_sync(lambda: record_store.titles(rids))
            for it in res["items"]:
                row = held.get(it["record_id"])
                if row:
                    it["kind"] = row.get("kind") or it["kind"]
                    it["kind_label"] = row.get("kind_label") or it["kind"]
                    it["title"] = row.get("title") or it["title"]
                    it["artist"] = row.get("artist") or it["artist"]
        return JSONResponse(res, headers={"Cache-Control": "no-store"})

    @app.get("/api/atlas/provenance/visual-search/by-record/{record_id:path}")
    def provenance_visual_search_by_record(
        record_id: str,
        limit: int = Query(18, ge=1, le=40),
        verify: bool = Query(True),
    ) -> JSONResponse:
        st = visual_engine.status()
        if not st["available"]:
            raise HTTPException(status_code=503, detail=st.get("reason") or "Visual search is not enabled on this server.")
        pic_file: str | None = None
        if pg_db is not None:
            with pg_db.pool.connection() as conn:
                prow = conn.execute(
                    "SELECT picture_file FROM verso_serve.records WHERE id = %s",
                    (record_id,),
                ).fetchone()
                if prow and prow.get("picture_file"):
                    pic_file = str(prow["picture_file"])
        try:
            res = visual_engine.search_by_record(record_id, picture_file=pic_file, limit=limit, verify_geometry=verify)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            logging.getLogger("uvicorn.error").exception("visual-search/by-record failed")
            raise HTTPException(status_code=500, detail=f"Visual search failed ({type(exc).__name__}).") from exc

        if record_store is not None and record_store.available() and res.get("items"):
            rids = [it["record_id"] for it in res["items"]]
            held = record_store.titles(rids)
            for it in res["items"]:
                row = held.get(it["record_id"])
                if row:
                    it["kind"] = row.get("kind") or it["kind"]
                    it["kind_label"] = row.get("kind_label") or it["kind"]
                    it["title"] = row.get("title") or it["title"]
                    it["artist"] = row.get("artist") or it["artist"]
        return JSONResponse(res, headers={"Cache-Control": "no-store"})

    # -- Provenance Ask (MCP research chat) -------------------------------------------

    def cited_records(ids: list[str]) -> dict[str, dict[str, Any]] | None:
        if record_store is None or not record_store.available():
            return None
        from .chat.provenance_ids import WHOLE, file_candidates, term_of
        candidates: dict[str, list[str]] = {}
        extra_parts: dict[str, str] = {}
        stop_ids: list[int] = []
        claim_ids: list[str] = []
        for cited in ids:
            cands = list(file_candidates(cited))
            if cited.startswith("provrec:"):
                cands.insert(0, cited.removeprefix("provrec:"))
            elif cited.startswith("provwork:"):
                cands.insert(0, cited.removeprefix("provwork:"))
            elif cited.startswith("provstop:"):
                raw_s = cited.removeprefix("provstop:")
                if raw_s.isdigit():
                    stop_ids.append(int(raw_s))
                    extra_parts[cited] = "provenance stop"
            elif cited.startswith("evclaim:"):
                claim_ids.append(cited.removeprefix("evclaim:"))
                extra_parts[cited] = "event claim"
            candidates[cited] = cands

        # Resolve provstop:<id> and evclaim:<id> citations to their parent record dossier page!
        if pg_db is not None and (stop_ids or claim_ids):
            with pg_db.pool.connection() as conn:
                if stop_ids:
                    for sr in conn.execute(
                        "SELECT id, record_id FROM verso_serve.stops WHERE id = ANY(%s)",
                        (stop_ids,),
                    ).fetchall():
                        key = f"provstop:{sr['id']}"
                        if sr["record_id"] and key in candidates:
                            candidates[key].insert(0, str(sr["record_id"]))
                if claim_ids:
                    for cr in conn.execute(
                        "SELECT id, evidence_id FROM verso_serve.event_claims WHERE id = ANY(%s)",
                        (claim_ids,),
                    ).fetchall():
                        key = f"evclaim:{cr['id']}"
                        if cr["evidence_id"] and key in candidates:
                            candidates[key].insert(0, str(cr["evidence_id"]))

        held = record_store.titles({c for group in candidates.values() for c in group})
        out: dict[str, dict[str, Any]] = {}
        for cited, group in candidates.items():
            file = next((c for c in group if c in held), None)
            if file is not None:
                row = held[file]
                out[cited] = {"file": file, "title": row["title"], "artist": row["artist"], "kind": row["kind"]}
                term = term_of(cited)
                if cited in extra_parts:
                    out[cited]["part"] = extra_parts[cited]
                elif term is not None and term not in WHOLE:
                    out[cited]["part"] = term
        # Resolve ontology entity citations (collection:*, sale_event:*, person:*, org:*, archival_unit:*)
        missing = [c for c in ids if c not in out]
        if pg_db is not None and missing:
            try:
                out.update(ONT.resolve_ontology_citations_pg(pg_db.pool, missing))
            except Exception:
                pass
        # Resolve remaining actor/collector authority citations (e.g. actor:*, provrec:rkd_collector:2534)
        missing = [c for c in ids if c not in out]
        if pg_db is not None and missing:
            try:
                out.update(ANET.resolve_actor_citations_pg(pg_db.pool, missing))
            except Exception:
                pass
        return out

    # -- User Accounts (OAuth2 + Email/Password) & Per-User Workspaces / Briefs --------
    app.include_router(USER_AUTH.auth_router(pg_db))
    app.include_router(WS.workspaces_router(pg_db))

    # -- Built-in upgraded Ask agent tools (trace_work_gaps + visual_leads_for_record) --
    def _build_extra_ask_tools() -> dict[str, tuple[dict[str, Any], Any]]:
        tools: dict[str, tuple[dict[str, Any], Any]] = {}
        if pg_db is not None:
            def _trace_work_gaps(args: dict[str, Any]) -> tuple[str, bool]:
                wid = str(args.get("work_id") or args.get("record_id") or "").strip()
                if wid.startswith("provrec:"):
                    wid = wid.removeprefix("provrec:")
                elif wid.startswith("provwork:"):
                    wid = wid.removeprefix("provwork:")
                if not wid:
                    return "Provide a work_id or record_id (e.g. notice:MNR00234).", True
                with pg_db.pool.connection() as conn:
                    wrow = conn.execute(
                        "SELECT id, title, artist, record_ids, source_kinds, min_year, max_year, has_differs "
                        "FROM verso_serve.works WHERE id = %s",
                        (wid,),
                    ).fetchone()
                    if wrow is None:
                        wrow = conn.execute(
                            "SELECT id, title, artist, record_ids, source_kinds, min_year, max_year, has_differs "
                            "FROM verso_serve.works WHERE record_ids @> ARRAY[%s]::text[]",
                            (wid,),
                        ).fetchone()
                    member_ids = list(wrow["record_ids"]) if wrow and wrow.get("record_ids") else [wid]
                    recs = conn.execute(
                        "SELECT id, kind, kind_label, title, artist FROM verso_serve.records WHERE id = ANY(%s)",
                        (member_ids,),
                    ).fetchall()
                    if not recs:
                        return f"No work or record found for {wid!r}.", True
                    stops = conn.execute(
                        """
                        SELECT s.record_id, s.y0, s.y1, s.layer, s.status, s.place_id, p.name AS place_name
                        FROM verso_serve.stops s
                        LEFT JOIN verso_serve.places p ON p.id = s.place_id
                        WHERE s.record_id = ANY(%s)
                        ORDER BY s.y0 NULLS LAST, s.step
                        LIMIT 40
                        """,
                        (member_ids,),
                    ).fetchall()
                    events = conn.execute(
                        """
                        SELECT ec.kind, ec.duress, ec.date_words, ec.y0, ec.y1,
                               ce.record_id, a.id AS actor_id, a.label AS actor_label, ep.role
                        FROM verso_serve.claim_evidence ce
                        JOIN verso_serve.event_claims ec ON ec.evidence_id = ce.id
                        LEFT JOIN verso_serve.event_parties ep ON ep.event_id = ec.id AND ep.actor_id IS NOT NULL
                        LEFT JOIN verso_serve.actors a ON a.id = ep.actor_id
                        WHERE ce.record_id = ANY(%s)
                        ORDER BY ec.y0 NULLS LAST, ec.source_order
                        LIMIT 40
                        """,
                        (member_ids,),
                    ).fetchall()
                    cand_links = conn.execute(
                        """
                        SELECT id, a, b, link_type, label, review_state
                        FROM verso_serve.record_links
                        WHERE a = ANY(%s) OR b = ANY(%s)
                        LIMIT 20
                        """,
                        (member_ids, member_ids),
                    ).fetchall()

                # Detect explicit undocumented wartime intervals (1933-1945) without bridging them
                documented_years = sorted({
                    y for s in stops for y in (s.get("y0"), s.get("y1")) if isinstance(y, int)
                } | {
                    y for e in events for y in (e.get("y0"), e.get("y1")) if isinstance(y, int)
                })
                wartime_years = [y for y in documented_years if 1933 <= y <= 1945]
                gaps: list[str] = []
                if not wartime_years:
                    gaps.append("No documented provenance stop or event dated between 1933 and 1945 in linked records.")
                else:
                    if min(wartime_years) > 1933:
                        gaps.append(f"Undocumented interval from 1933 to {min(wartime_years)}.")
                    for y_a, y_b in zip(wartime_years, wartime_years[1:]):
                        if y_b - y_a >= 3:
                            gaps.append(f"Undocumented multi-year gap between {y_a} and {y_b}.")
                    if max(wartime_years) < 1945:
                        gaps.append(f"Undocumented interval from {max(wartime_years)} to 1945.")

                payload = {
                    "work_id": str(wrow["id"]) if wrow else wid,
                    "title": str(wrow["title"]) if wrow else str(recs[0]["title"] or wid),
                    "artist": str(wrow["artist"]) if wrow else str(recs[0]["artist"] or ""),
                    "linked_records": [
                        {"node_id": f"provrec:{r['id']}", "kind": r["kind_label"] or r["kind"], "title": r["title"]}
                        for r in recs
                    ],
                    "documented_wartime_gaps": gaps,
                    "stops": [
                        {
                            "record": f"provrec:{s['record_id']}",
                            "place": s["place_name"] or s["place_id"] or "Unplaced",
                            "y0": s["y0"],
                            "y1": s["y1"],
                            "layer": s["layer"],
                        }
                        for s in stops[:25]
                    ],
                    "event_claims": [
                        {
                            "record": f"provrec:{e['record_id']}",
                            "kind": e["kind"],
                            "duress": e["duress"],
                            "date": e["date_words"] or e["y0"],
                            "actor": e["actor_label"],
                            "actor_id": e["actor_id"],
                            "role": e["role"],
                        }
                        for e in events[:25]
                    ],
                    "unmerged_candidate_links": [
                        {
                            "link_id": l["id"],
                            "a": f"provrec:{l['a']}",
                            "b": f"provrec:{l['b']}",
                            "type": l["link_type"],
                            "label": l["label"],
                            "review_state": l["review_state"],
                        }
                        for l in cand_links
                    ],
                }
                return json.dumps(payload, ensure_ascii=False), False

            tools["trace_work_gaps"] = (
                {
                    "type": "function",
                    "function": {
                        "name": "trace_work_gaps",
                        "description": (
                            "Trace a work or record's full linked archival dossier, chronological stops, "
                            "source-attributed event claims, undocumented 1933-1945 gaps (never bridged), "
                            "and unmerged candidate/visual links."
                        ),
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "work_id": {
                                    "type": "string",
                                    "description": "Work or record ID, e.g. 'notice:MNR00234' or 'card:167367408'.",
                                }
                            },
                            "required": ["work_id"],
                        },
                    },
                },
                _trace_work_gaps,
            )

        if visual_engine.status().get("available"):
            def _visual_leads(args: dict[str, Any]) -> tuple[str, bool]:
                rid = str(args.get("record_id") or "").strip()
                if rid.startswith("provrec:"):
                    rid = rid.removeprefix("provrec:")
                if not rid:
                    return "Provide a record_id (e.g. 'museum:barberini:MB-Ren-01' or 'photo:naid-167756148').", True
                pic_file = None
                if pg_db is not None:
                    with pg_db.pool.connection() as conn:
                        prow = conn.execute("SELECT picture_file FROM verso_serve.records WHERE id = %s", (rid,)).fetchone()
                        if prow and prow.get("picture_file"):
                            pic_file = str(prow["picture_file"])
                res = visual_engine.search_by_record(rid, picture_file=pic_file, limit=8, verify_geometry=True)
                clean_leads = [
                    {
                        "rank": it["rank"],
                        "node_id": f"provrec:{it['record_id']}",
                        "title": it["title"],
                        "artist": it["artist"],
                        "match_band": it["match_band"],
                        "geometric_verified": it["geometric_verified"],
                        "inliers": it["inliers"],
                        "note": it["note"],
                    }
                    for it in res.get("items", [])
                ]
                return json.dumps({
                    "query_record": f"provrec:{rid}",
                    "total_indexed_images": res.get("total_indexed"),
                    "leads": clean_leads,
                    "epistemic_note": "Ordered unmerged visual leads only; never treat as automated identifications.",
                }, ensure_ascii=False), False

            tools["visual_leads_for_record"] = (
                {
                    "type": "function",
                    "function": {
                        "name": "visual_leads_for_record",
                        "description": (
                            "Look up ordered multi-vector visual leads and RootSIFT/MAGSAC geometric keypoint "
                            "matches for an illustrated Verso record across 100,000+ indexed artwork photos."
                        ),
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "record_id": {
                                    "type": "string",
                                    "description": "Record ID of an illustrated artwork, e.g. 'museum:barberini:MB-Ren-01'.",
                                }
                            },
                            "required": ["record_id"],
                        },
                    },
                },
                _visual_leads,
            )
        return tools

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
            user_resolver=(lambda req: USER_AUTH.get_current_user(pg_db, req)) if pg_db is not None else None,
            require_login=USER_AUTH.auth_required_for_ai() and pg_db is not None,
            extra_tools=_build_extra_ask_tools(),
        )
    if provenance_chat is not None:
        app.include_router(provenance_chat)

    # -- Lightweight structured request telemetry + /ops/metrics ----------------------

    _metrics_lock = threading.Lock()
    _metrics_started = time.time()
    _metrics_total = 0
    _metrics_errors = 0
    _metrics_slow = 0
    _metrics_latencies: deque[float] = deque(maxlen=500)

    @app.get("/api/atlas/provenance/ops/metrics")
    def provenance_ops_metrics() -> JSONResponse:
        with _metrics_lock:
            lats = sorted(_metrics_latencies)
            n = len(lats)
            p50 = round(lats[int(n * 0.50)], 1) if n else 0.0
            p95 = round(lats[min(n - 1, int(n * 0.95))], 1) if n else 0.0
            snap = {
                "uptime_s": round(time.time() - _metrics_started, 1),
                "requests_total": _metrics_total,
                "errors_5xx": _metrics_errors,
                "slow_over_1s": _metrics_slow,
                "recent_sample_n": n,
                "latency_ms_p50": p50,
                "latency_ms_p95": p95,
            }
        pool_info: dict[str, Any] | None = None
        if pg_db is not None:
            try:
                st = pg_db.pool.get_stats()
                pool_info = {
                    "pool_size": st.get("pool_size"),
                    "pool_available": st.get("pool_available"),
                    "requests_waiting": st.get("requests_waiting"),
                }
            except Exception:
                pool_info = None
        return JSONResponse(
            {"ok": True, "pid": os.getpid(), "http": snap, "pg_pool": pool_info},
            headers={"Cache-Control": "no-store"},
        )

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

    # HTTP Cache-Control headers for immutable read-only provenance API endpoints
    _PUBLIC_CACHE_PREFIXES = (
        "/api/atlas/provenance/works/work/",
        "/api/atlas/provenance/works/config",
        "/api/atlas/provenance/kb-stats",
        "/api/atlas/provenance/network",
        "/api/atlas/provenance/actors/",
        "/api/atlas/provenance/collections",
        "/api/atlas/provenance/sales",
        "/api/atlas/provenance/entities/",
        "/api/atlas/provenance/graph-context/",
        "/api/atlas/provenance/frameworks",
    )

    @app.middleware("http")
    async def api_cache_headers(request: Request, call_next):
        nonlocal _metrics_total, _metrics_errors, _metrics_slow
        t0 = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
        finally:
            dt_ms = (time.perf_counter() - t0) * 1000.0
            path = request.url.path
            if path.startswith("/api/"):
                with _metrics_lock:
                    _metrics_total += 1
                    if status_code >= 500:
                        _metrics_errors += 1
                    if dt_ms >= 1000.0:
                        _metrics_slow += 1
                    _metrics_latencies.append(dt_ms)
                if dt_ms >= 1000.0:
                    logging.getLogger("uvicorn.error").warning(
                        "slow_api_request method=%s path=%s status=%d ms=%.1f", request.method, path, status_code, dt_ms
                    )
        if request.method == "GET" and response.status_code == 200 and "cache-control" not in response.headers:
            path = request.url.path
            if path.startswith("/api/atlas/provenance/images/"):
                response.headers["Cache-Control"] = "public, max-age=86400, immutable"
            elif any(path.startswith(p) for p in _PUBLIC_CACHE_PREFIXES):
                response.headers["Cache-Control"] = "public, max-age=60, stale-while-revalidate=300"
        return response

    # Pre-warm static read caches in background on boot so first visitors never see cold latencies
    if pg_db is not None and os.environ.get("VERSO_SKIP_PREWARM", "") != "1":
        def _prewarm_caches() -> None:
            try:
                provenance_kb_stats()
                if work_index is not None:
                    work_index.finder().config()
                if place_store is not None and getattr(place_store, "is_pg", False):
                    place_store.network(y0=1933, y1=1945, limit=80)  # type: ignore[attr-defined]
                ANET.query_actor_network_pg(pg_db.pool, source="err_card", limit=60)
                ONT.list_collections(pg_db.pool, limit=1)
                ONT.list_sales(pg_db.pool, limit=1)
            except Exception:
                pass

        threading.Thread(target=_prewarm_caches, daemon=True, name="verso-prewarm").start()

    return app


app = create_app()
