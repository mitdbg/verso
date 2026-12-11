"""Per-user persistent Workspaces and shareable Investigation Briefs (PostgreSQL ``verso_app``).

Signed-in researchers can maintain multiple named workspaces (cases), attach notes
to pinned archival records, migrate browser-local Case items seamlessly on login,
and publish read-only shareable Investigation Brief permalinks (``/provenance/brief/<slug>``).
"""
from __future__ import annotations

import secrets
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import JSONResponse

from . import auth as AUTH

_WS_SCHEMA_READY = False


def ensure_workspaces_schema(conn: Any) -> None:
    global _WS_SCHEMA_READY
    if _WS_SCHEMA_READY:
        return
    AUTH.ensure_auth_schema(conn)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS verso_app.workspaces (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES verso_app.users(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            share_slug TEXT UNIQUE,
            is_public BOOLEAN NOT NULL DEFAULT FALSE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_va_ws_user ON verso_app.workspaces (user_id, updated_at DESC)")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS verso_app.workspace_items (
            workspace_id TEXT NOT NULL REFERENCES verso_app.workspaces(id) ON DELETE CASCADE,
            record_id TEXT NOT NULL,
            title TEXT NOT NULL DEFAULT '',
            artist TEXT NOT NULL DEFAULT '',
            kind TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            added_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (workspace_id, record_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS verso_app.ask_conversations (
            user_id TEXT NOT NULL REFERENCES verso_app.users(id) ON DELETE CASCADE,
            id TEXT NOT NULL,
            title TEXT NOT NULL DEFAULT '',
            answers INTEGER NOT NULL DEFAULT 0,
            messages JSONB NOT NULL DEFAULT '[]'::jsonb,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (user_id, id)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_va_ask_conv_user ON verso_app.ask_conversations (user_id, updated_at DESC)"
    )
    _WS_SCHEMA_READY = True


def _serialize_ws(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "name": str(row["name"]),
        "description": str(row.get("description") or ""),
        "share_slug": str(row["share_slug"]) if row.get("share_slug") else None,
        "is_public": bool(row.get("is_public")),
        "item_count": int(row.get("item_count") or 0),
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
        "updated_at": row["updated_at"].isoformat() if row.get("updated_at") else None,
    }


def _require_user(pg_db: Any, request: Request) -> dict[str, Any]:
    if pg_db is None:
        raise HTTPException(503, "Workspaces require PostgreSQL.")
    user = AUTH.get_current_user(pg_db, request)
    if user is None:
        raise HTTPException(401, "Sign in to access your workspaces.")
    return user


def _ensure_default_workspace(conn: Any, user_id: str) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT w.*, (SELECT count(*) FROM verso_app.workspace_items wi WHERE wi.workspace_id = w.id) AS item_count
        FROM verso_app.workspaces w
        WHERE w.user_id = %s
        ORDER BY w.created_at ASC
        LIMIT 1
        """,
        (user_id,),
    ).fetchone()
    if row:
        return row
    ws_id = f"ws_{secrets.token_hex(8)}"
    conn.execute(
        "INSERT INTO verso_app.workspaces (id, user_id, name, description) VALUES (%s, %s, %s, %s)",
        (ws_id, user_id, "My Research Case", "Default provenance workspace"),
    )
    return conn.execute(
        "SELECT w.*, 0 AS item_count FROM verso_app.workspaces w WHERE w.id = %s",
        (ws_id,),
    ).fetchone()


def workspaces_router(pg_db: Any) -> APIRouter:
    router = APIRouter(prefix="/api/atlas/provenance", tags=["workspaces"])

    @router.get("/workspaces")
    def list_workspaces(request: Request) -> JSONResponse:
        user = _require_user(pg_db, request)
        with pg_db.pool.connection() as conn:
            ensure_workspaces_schema(conn)
            _ensure_default_workspace(conn, user["id"])
            rows = conn.execute(
                """
                SELECT w.*, count(wi.record_id) AS item_count
                FROM verso_app.workspaces w
                LEFT JOIN verso_app.workspace_items wi ON wi.workspace_id = w.id
                WHERE w.user_id = %s
                GROUP BY w.id
                ORDER BY w.updated_at DESC, w.created_at ASC
                """,
                (user["id"],),
            ).fetchall()
        return JSONResponse(
            {"workspaces": [_serialize_ws(r) for r in rows]},
            headers={"Cache-Control": "no-store"},
        )

    @router.post("/workspaces")
    def create_workspace(request: Request, data: dict[str, Any] = Body(...)) -> JSONResponse:
        user = _require_user(pg_db, request)
        name = str(data.get("name") or "").strip()[:120]
        if not name:
            raise HTTPException(422, "Workspace name is required.")
        description = str(data.get("description") or "").strip()[:1000]
        ws_id = f"ws_{secrets.token_hex(8)}"
        with pg_db.pool.connection() as conn:
            ensure_workspaces_schema(conn)
            conn.execute(
                "INSERT INTO verso_app.workspaces (id, user_id, name, description) VALUES (%s, %s, %s, %s)",
                (ws_id, user["id"], name, description),
            )
            row = conn.execute(
                "SELECT w.*, 0 AS item_count FROM verso_app.workspaces w WHERE w.id = %s",
                (ws_id,),
            ).fetchone()
        return JSONResponse({"workspace": _serialize_ws(row)}, status_code=201, headers={"Cache-Control": "no-store"})

    @router.patch("/workspaces/{ws_id}")
    def update_workspace(ws_id: str, request: Request, data: dict[str, Any] = Body(...)) -> JSONResponse:
        user = _require_user(pg_db, request)
        with pg_db.pool.connection() as conn:
            ensure_workspaces_schema(conn)
            cur = conn.execute(
                "SELECT * FROM verso_app.workspaces WHERE id = %s AND user_id = %s",
                (ws_id, user["id"]),
            ).fetchone()
            if not cur:
                raise HTTPException(404, "Workspace not found.")
            name = str(data.get("name", cur["name"])).strip()[:120] or str(cur["name"])
            description = str(data.get("description", cur["description"])).strip()[:1000]
            is_public = bool(data.get("is_public", cur["is_public"]))
            share_slug = cur["share_slug"]
            if is_public and not share_slug:
                share_slug = secrets.token_urlsafe(9)
            conn.execute(
                """
                UPDATE verso_app.workspaces
                SET name = %s, description = %s, is_public = %s, share_slug = %s, updated_at = now()
                WHERE id = %s AND user_id = %s
                """,
                (name, description, is_public, share_slug, ws_id, user["id"]),
            )
            row = conn.execute(
                """
                SELECT w.*, (SELECT count(*) FROM verso_app.workspace_items wi WHERE wi.workspace_id = w.id) AS item_count
                FROM verso_app.workspaces w WHERE w.id = %s
                """,
                (ws_id,),
            ).fetchone()
        return JSONResponse({"workspace": _serialize_ws(row)}, headers={"Cache-Control": "no-store"})

    @router.delete("/workspaces/{ws_id}")
    def delete_workspace(ws_id: str, request: Request) -> JSONResponse:
        user = _require_user(pg_db, request)
        with pg_db.pool.connection() as conn:
            ensure_workspaces_schema(conn)
            cur = conn.execute(
                "DELETE FROM verso_app.workspaces WHERE id = %s AND user_id = %s",
                (ws_id, user["id"]),
            )
            if not cur.rowcount:
                raise HTTPException(404, "Workspace not found.")
        return JSONResponse({"deleted": True}, headers={"Cache-Control": "no-store"})

    @router.get("/workspaces/{ws_id}/items")
    def list_workspace_items(ws_id: str, request: Request) -> JSONResponse:
        user = _require_user(pg_db, request)
        with pg_db.pool.connection() as conn:
            ensure_workspaces_schema(conn)
            ws = conn.execute(
                "SELECT * FROM verso_app.workspaces WHERE id = %s AND user_id = %s",
                (ws_id, user["id"]),
            ).fetchone()
            if not ws:
                raise HTTPException(404, "Workspace not found.")
            rows = conn.execute(
                """
                SELECT wi.record_id, wi.title, wi.artist, wi.kind, wi.note, wi.added_at,
                       r.picture_file, r.kind_label, r.source, r.thumb,
                       wv.primary_place_name, wv.min_year, wv.max_year
                FROM verso_app.workspace_items wi
                LEFT JOIN verso_serve.records r ON r.id = wi.record_id
                LEFT JOIN verso_serve.works wv ON wv.id = wi.record_id
                WHERE wi.workspace_id = %s
                ORDER BY wi.added_at DESC
                """,
                (ws_id,),
            ).fetchall()
        items = []
        for r in rows:
            src = r.get("source") if isinstance(r.get("source"), dict) else {}
            th = r.get("thumb") if isinstance(r.get("thumb"), dict) else {}
            items.append(
                {
                    "id": str(r["record_id"]),
                    "title": str(r["title"] or r["record_id"]),
                    "artist": str(r["artist"] or ""),
                    "kind": str(r["kind"] or ""),
                    "kind_label": str(r.get("kind_label") or r["kind"] or ""),
                    "note": str(r["note"] or ""),
                    "picture": str(r.get("picture_file") or "") or None,
                    "image_url": str(th.get("url") or "") or None,
                    "source": {
                        "name": str(src.get("name") or ""),
                        "ref": str(src.get("ref") or ""),
                        "url": str(src.get("url") or ""),
                        "licence": str(src.get("licence") or ""),
                    }
                    if src
                    else None,
                    "place": str(r.get("primary_place_name") or "") or None,
                    "first": r.get("min_year"),
                    "last": r.get("max_year"),
                    "addedAt": int(r["added_at"].timestamp() * 1000) if r.get("added_at") else 0,
                }
            )
        return JSONResponse(
            {"workspace": _serialize_ws({**ws, "item_count": len(items)}), "items": items},
            headers={"Cache-Control": "no-store"},
        )

    @router.post("/workspaces/{ws_id}/items")
    def upsert_workspace_items(ws_id: str, request: Request, data: dict[str, Any] = Body(...)) -> JSONResponse:
        user = _require_user(pg_db, request)
        batch = data.get("items")
        entries = batch if isinstance(batch, list) else [data]
        with pg_db.pool.connection() as conn:
            ensure_workspaces_schema(conn)
            ws = conn.execute(
                "SELECT id FROM verso_app.workspaces WHERE id = %s AND user_id = %s",
                (ws_id, user["id"]),
            ).fetchone()
            if not ws:
                raise HTTPException(404, "Workspace not found.")
            saved = 0
            for ent in entries[:200]:
                if not isinstance(ent, dict):
                    continue
                rid = str(ent.get("id") or ent.get("record_id") or "").strip()[:200]
                if not rid:
                    continue
                title = str(ent.get("title") or rid).strip()[:300]
                artist = str(ent.get("artist") or "").strip()[:200]
                kind = str(ent.get("kind") or "").strip()[:60]
                note = str(ent.get("note") or "").strip()[:2000]
                conn.execute(
                    """
                    INSERT INTO verso_app.workspace_items (workspace_id, record_id, title, artist, kind, note)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (workspace_id, record_id) DO UPDATE
                    SET title = CASE WHEN EXCLUDED.title <> '' THEN EXCLUDED.title ELSE verso_app.workspace_items.title END,
                        artist = CASE WHEN EXCLUDED.artist <> '' THEN EXCLUDED.artist ELSE verso_app.workspace_items.artist END,
                        kind = CASE WHEN EXCLUDED.kind <> '' THEN EXCLUDED.kind ELSE verso_app.workspace_items.kind END,
                        note = EXCLUDED.note
                    """,
                    (ws_id, rid, title, artist, kind, note),
                )
                saved += 1
            conn.execute("UPDATE verso_app.workspaces SET updated_at = now() WHERE id = %s", (ws_id,))
        return JSONResponse({"saved": saved}, headers={"Cache-Control": "no-store"})

    @router.delete("/workspaces/{ws_id}/items/{record_id:path}")
    def remove_workspace_item(ws_id: str, record_id: str, request: Request) -> JSONResponse:
        user = _require_user(pg_db, request)
        with pg_db.pool.connection() as conn:
            ensure_workspaces_schema(conn)
            ws = conn.execute(
                "SELECT id FROM verso_app.workspaces WHERE id = %s AND user_id = %s",
                (ws_id, user["id"]),
            ).fetchone()
            if not ws:
                raise HTTPException(404, "Workspace not found.")
            conn.execute(
                "DELETE FROM verso_app.workspace_items WHERE workspace_id = %s AND record_id = %s",
                (ws_id, record_id),
            )
            conn.execute("UPDATE verso_app.workspaces SET updated_at = now() WHERE id = %s", (ws_id,))
        return JSONResponse({"deleted": True}, headers={"Cache-Control": "no-store"})

    @router.get("/briefs/{slug}")
    def get_public_brief(slug: str) -> JSONResponse:
        """Public read-only view of a shared Investigation Brief (no login required)."""
        if pg_db is None:
            raise HTTPException(503, "Investigation Briefs require PostgreSQL.")
        with pg_db.pool.connection() as conn:
            ensure_workspaces_schema(conn)
            ws = conn.execute(
                """
                SELECT w.*, u.display_name AS author_name
                FROM verso_app.workspaces w
                JOIN verso_app.users u ON u.id = w.user_id
                WHERE w.share_slug = %s AND w.is_public = TRUE
                """,
                (slug,),
            ).fetchone()
            if not ws:
                raise HTTPException(404, "Shared investigation brief not found or no longer public.")
            rows = conn.execute(
                """
                SELECT wi.record_id, wi.title, wi.artist, wi.kind, wi.note, wi.added_at,
                       r.picture_file, r.kind_label, r.source, r.thumb,
                       wv.primary_place_name, wv.min_year, wv.max_year
                FROM verso_app.workspace_items wi
                LEFT JOIN verso_serve.records r ON r.id = wi.record_id
                LEFT JOIN verso_serve.works wv ON wv.id = wi.record_id
                WHERE wi.workspace_id = %s
                ORDER BY wi.added_at ASC
                """,
                (ws["id"],),
            ).fetchall()
        items = []
        for r in rows:
            src = r.get("source") if isinstance(r.get("source"), dict) else {}
            th = r.get("thumb") if isinstance(r.get("thumb"), dict) else {}
            items.append(
                {
                    "id": str(r["record_id"]),
                    "title": str(r["title"] or r["record_id"]),
                    "artist": str(r["artist"] or ""),
                    "kind": str(r["kind"] or ""),
                    "kind_label": str(r.get("kind_label") or r["kind"] or ""),
                    "note": str(r["note"] or ""),
                    "picture": str(r.get("picture_file") or "") or None,
                    "image_url": str(th.get("url") or "") or None,
                    "source": {
                        "name": str(src.get("name") or ""),
                        "ref": str(src.get("ref") or ""),
                        "url": str(src.get("url") or ""),
                        "licence": str(src.get("licence") or ""),
                    }
                    if src
                    else None,
                    "place": str(r.get("primary_place_name") or "") or None,
                    "first": r.get("min_year"),
                    "last": r.get("max_year"),
                    "added_at": r["added_at"].isoformat() if r.get("added_at") else None,
                }
            )
        return JSONResponse(
            {
                "brief": {
                    "slug": str(ws["share_slug"]),
                    "name": str(ws["name"]),
                    "description": str(ws.get("description") or ""),
                    "author": str(ws.get("author_name") or "Verso Researcher"),
                    "updated_at": ws["updated_at"].isoformat() if ws.get("updated_at") else None,
                    "item_count": len(items),
                },
                "items": items,
                "disclaimer": (
                    "Researcher-curated investigation brief compiled from Verso archival records. "
                    "Records and leads represent source-attributed historical evidence, not legal determinations."
                ),
            },
            headers={"Cache-Control": "no-store"},
        )

    # -- Per-user synced Ask conversation history ----------------------------------

    @router.get("/ask/conversations")
    def list_ask_conversations(request: Request) -> JSONResponse:
        user = _require_user(pg_db, request)
        with pg_db.pool.connection() as conn:
            ensure_workspaces_schema(conn)
            rows = conn.execute(
                """
                SELECT id, title, answers, updated_at
                FROM verso_app.ask_conversations
                WHERE user_id = %s
                ORDER BY updated_at DESC
                LIMIT 40
                """,
                (user["id"],),
            ).fetchall()
        items = [
            {
                "id": str(r["id"]),
                "title": str(r["title"] or ""),
                "answers": int(r["answers"] or 0),
                "at": int(r["updated_at"].timestamp() * 1000) if r.get("updated_at") else 0,
            }
            for r in rows
        ]
        return JSONResponse({"conversations": items}, headers={"Cache-Control": "no-store"})

    @router.get("/ask/conversations/{conv_id}")
    def get_ask_conversation(conv_id: str, request: Request) -> JSONResponse:
        user = _require_user(pg_db, request)
        cid = conv_id.strip()[:64]
        with pg_db.pool.connection() as conn:
            ensure_workspaces_schema(conn)
            row = conn.execute(
                """
                SELECT id, title, answers, messages, updated_at
                FROM verso_app.ask_conversations
                WHERE user_id = %s AND id = %s
                """,
                (user["id"], cid),
            ).fetchone()
        if not row:
            raise HTTPException(404, "Conversation not found.")
        msgs = row["messages"] if isinstance(row["messages"], list) else []
        return JSONResponse(
            {
                "id": str(row["id"]),
                "title": str(row["title"] or ""),
                "answers": int(row["answers"] or 0),
                "at": int(row["updated_at"].timestamp() * 1000) if row.get("updated_at") else 0,
                "messages": msgs,
            },
            headers={"Cache-Control": "no-store"},
        )

    @router.put("/ask/conversations/{conv_id}")
    def save_ask_conversation(conv_id: str, request: Request, data: dict[str, Any] = Body(...)) -> JSONResponse:
        user = _require_user(pg_db, request)
        cid = conv_id.strip()[:64]
        if not cid:
            raise HTTPException(422, "Conversation id is required.")
        msgs = data.get("messages")
        if not isinstance(msgs, list) or len(msgs) > 100:
            raise HTTPException(422, "Invalid conversation messages.")
        import json as _json

        raw_json = _json.dumps(msgs, ensure_ascii=False)
        if len(raw_json.encode("utf-8")) > 512 * 1024:
            raise HTTPException(413, "Conversation payload exceeds 512 KB.")
        title = str(data.get("title") or "").strip()[:240]
        if not title:
            first_user = next((m for m in msgs if isinstance(m, dict) and m.get("role") == "user"), None)
            title = str((first_user or {}).get("text") or cid).strip()[:240]
        answers = sum(1 for m in msgs if isinstance(m, dict) and m.get("role") == "assistant" and m.get("status") == "done")
        with pg_db.pool.connection() as conn:
            ensure_workspaces_schema(conn)
            conn.execute(
                """
                INSERT INTO verso_app.ask_conversations (user_id, id, title, answers, messages, updated_at)
                VALUES (%s, %s, %s, %s, %s::jsonb, now())
                ON CONFLICT (user_id, id) DO UPDATE SET
                    title = EXCLUDED.title,
                    answers = EXCLUDED.answers,
                    messages = EXCLUDED.messages,
                    updated_at = now()
                """,
                (user["id"], cid, title, answers, raw_json),
            )
        return JSONResponse({"saved": True, "id": cid, "answers": answers}, headers={"Cache-Control": "no-store"})

    @router.delete("/ask/conversations/{conv_id}")
    def delete_ask_conversation(conv_id: str, request: Request) -> JSONResponse:
        user = _require_user(pg_db, request)
        cid = conv_id.strip()[:64]
        with pg_db.pool.connection() as conn:
            ensure_workspaces_schema(conn)
            conn.execute(
                "DELETE FROM verso_app.ask_conversations WHERE user_id = %s AND id = %s",
                (user["id"], cid),
            )
        return JSONResponse({"deleted": True}, headers={"Cache-Control": "no-store"})

    return router
