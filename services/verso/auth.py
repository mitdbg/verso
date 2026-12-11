"""Optional user accounts (OAuth 2.0 + Email/Password) for Verso.

Design principles:
- Browsing, search, dossiers, maps, networks, and shared briefs remain 100% open
  without login.
- Signing in unlocks persistent per-user Workspaces (saved cases + shareable
  Investigation Briefs) and AI research features (Ask) when ``VERSO_AUTH_REQUIRED_FOR_AI=1``.
- Supports Google, GitHub, and ORCID OAuth 2.0 whenever client credentials are set in
  environment variables, alongside built-in scrypt Email + Password registration so
  accounts work immediately out of the box.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Body, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse

SESSION_COOKIE = "verso_session"
OAUTH_STATE_COOKIE = "verso_oauth_state"
SESSION_TTL_DAYS = 30
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_SCHEMA_READY = False
_RL_LOCK = threading.Lock()
_RL_BUCKETS: dict[tuple[str, str], deque[float]] = {}


def _client_ip(request: Request) -> str:
    fwd = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if fwd:
        return fwd
    return request.client.host if request.client else "unknown"


def _enforce_rate_limit(request: Request, action: str, *, limit: int, window_s: float) -> None:
    ip = _client_ip(request)
    now = time.monotonic()
    cutoff = now - window_s
    with _RL_LOCK:
        dq = _RL_BUCKETS.get((action, ip))
        if dq is None:
            if len(_RL_BUCKETS) > 4096:
                _RL_BUCKETS.clear()
            dq = deque()
            _RL_BUCKETS[(action, ip)] = dq
        while dq and dq[0] <= cutoff:
            dq.popleft()
        if len(dq) >= limit:
            retry_after = max(1, int(window_s - (now - dq[0])))
            raise HTTPException(
                429,
                f"Too many attempts. Please wait {retry_after} seconds and try again.",
                headers={"Retry-After": str(retry_after)},
            )
        dq.append(now)


def auth_required_for_ai() -> bool:
    raw = os.environ.get("VERSO_AUTH_REQUIRED_FOR_AI", "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _signing_secret() -> bytes:
    raw = (
        os.environ.get("VERSO_AUTH_SECRET", "").strip()
        or os.environ.get("ATLAS_PROXY_SECRET", "").strip()
    )
    if not raw:
        p = os.environ.get("ATLAS_PROXY_SECRET_FILE", "").strip()
        if p and os.path.isfile(p):
            try:
                raw = open(p, encoding="utf-8").read().strip()
            except Exception:
                raw = ""
    if not raw:
        raw = "verso-local-dev-ephemeral-secret"
    return raw.encode("utf-8")


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    parts = (stored or "").split("$")
    if len(parts) != 3 or parts[0] != "scrypt":
        return False
    try:
        salt = bytes.fromhex(parts[1])
        expected = bytes.fromhex(parts[2])
    except ValueError:
        return False
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return hmac.compare_digest(dk, expected)


def _is_https(request: Request) -> bool:
    if request.url.scheme == "https":
        return True
    proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    return proto == "https"


def _base_url(request: Request) -> str:
    explicit = os.environ.get("VERSO_PUBLIC_ORIGIN", "").strip().rstrip("/")
    if explicit:
        return explicit
    scheme = "https" if _is_https(request) else request.url.scheme
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    return f"{scheme}://{host}"


def configured_oauth_providers() -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    defs = [
        ("google", "Google", "VERSO_OAUTH_GOOGLE_CLIENT_ID", "VERSO_OAUTH_GOOGLE_CLIENT_SECRET"),
        ("github", "GitHub", "VERSO_OAUTH_GITHUB_CLIENT_ID", "VERSO_OAUTH_GITHUB_CLIENT_SECRET"),
        ("orcid", "ORCID", "VERSO_OAUTH_ORCID_CLIENT_ID", "VERSO_OAUTH_ORCID_CLIENT_SECRET"),
    ]
    for key, label, cid_env, sec_env in defs:
        if os.environ.get(cid_env, "").strip() and os.environ.get(sec_env, "").strip():
            out.append({"id": key, "label": label})
    return out


def ensure_auth_schema(conn: Any) -> None:
    global _SCHEMA_READY
    if _SCHEMA_READY:
        return
    conn.execute("CREATE SCHEMA IF NOT EXISTS verso_app")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS verso_app.users (
            id TEXT PRIMARY KEY,
            email TEXT NOT NULL UNIQUE,
            display_name TEXT NOT NULL,
            avatar_url TEXT NOT NULL DEFAULT '',
            password_hash TEXT NOT NULL DEFAULT '',
            role TEXT NOT NULL DEFAULT 'researcher',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            last_login_at TIMESTAMPTZ
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS verso_app.oauth_identities (
            provider TEXT NOT NULL,
            provider_user_id TEXT NOT NULL,
            user_id TEXT NOT NULL REFERENCES verso_app.users(id) ON DELETE CASCADE,
            email TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (provider, provider_user_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS verso_app.sessions (
            token_hash TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES verso_app.users(id) ON DELETE CASCADE,
            expires_at TIMESTAMPTZ NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_va_sessions_user ON verso_app.sessions (user_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_va_sessions_exp ON verso_app.sessions (expires_at)")
    _SCHEMA_READY = True


def _public_user(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "email": str(row["email"]),
        "display_name": str(row["display_name"]),
        "avatar_url": str(row.get("avatar_url") or ""),
        "role": str(row.get("role") or "researcher"),
    }


def _create_session(conn: Any, user_id: str) -> str:
    token = secrets.token_urlsafe(32)
    thash = _hash_token(token)
    exp = datetime.now(timezone.utc) + timedelta(days=SESSION_TTL_DAYS)
    conn.execute(
        "INSERT INTO verso_app.sessions (token_hash, user_id, expires_at) VALUES (%s, %s, %s)",
        (thash, user_id, exp),
    )
    conn.execute("UPDATE verso_app.users SET last_login_at = now() WHERE id = %s", (user_id,))
    return token


def _set_session_cookie(resp: Response, request: Request, token: str) -> None:
    resp.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        max_age=SESSION_TTL_DAYS * 86400,
        httponly=True,
        samesite="lax",
        secure=_is_https(request),
        path="/",
    )


def get_current_user(pg_db: Any, request: Request) -> dict[str, Any] | None:
    """Return the authenticated user dict from the signed session cookie, or None."""
    if pg_db is None:
        return None
    token = request.cookies.get(SESSION_COOKIE)
    if not token or len(token) < 16:
        return None
    thash = _hash_token(token)
    try:
        with pg_db.pool.connection() as conn:
            ensure_auth_schema(conn)
            row = conn.execute(
                """
                SELECT u.id, u.email, u.display_name, u.avatar_url, u.role
                FROM verso_app.sessions s
                JOIN verso_app.users u ON u.id = s.user_id
                WHERE s.token_hash = %s AND s.expires_at > now()
                """,
                (thash,),
            ).fetchone()
            return _public_user(row) if row else None
    except Exception:
        return None


def _sign_state(payload: dict[str, Any]) -> str:
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    sig = hmac.new(_signing_secret(), body, hashlib.sha256).hexdigest()[:32]
    return f"{body.hex()}.{sig}"


def _verify_state(raw: str) -> dict[str, Any] | None:
    if not raw or "." not in raw:
        return None
    hex_body, sig = raw.rsplit(".", 1)
    try:
        body = bytes.fromhex(hex_body)
    except ValueError:
        return None
    expected = hmac.new(_signing_secret(), body, hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        data = json.loads(body.decode("utf-8"))
        if time.time() - float(data.get("ts", 0)) > 600:
            return None
        return data
    except Exception:
        return None


def _safe_next(path: str) -> str:
    p = (path or "/provenance").strip()
    if not p.startswith("/") or p.startswith("//"):
        return "/provenance"
    return p


_OAUTH_CONFIGS: dict[str, dict[str, str]] = {
    "google": {
        "cid_env": "VERSO_OAUTH_GOOGLE_CLIENT_ID",
        "sec_env": "VERSO_OAUTH_GOOGLE_CLIENT_SECRET",
        "auth_url": "https://accounts.google.com/o/oauth2/v2/auth",
        "token_url": "https://oauth2.googleapis.com/token",
        "userinfo_url": "https://openidconnect.googleapis.com/v1/userinfo",
        "scope": "openid email profile",
    },
    "github": {
        "cid_env": "VERSO_OAUTH_GITHUB_CLIENT_ID",
        "sec_env": "VERSO_OAUTH_GITHUB_CLIENT_SECRET",
        "auth_url": "https://github.com/login/oauth/authorize",
        "token_url": "https://github.com/login/oauth/access_token",
        "userinfo_url": "https://api.github.com/user",
        "scope": "read:user user:email",
    },
    "orcid": {
        "cid_env": "VERSO_OAUTH_ORCID_CLIENT_ID",
        "sec_env": "VERSO_OAUTH_ORCID_CLIENT_SECRET",
        "auth_url": "https://orcid.org/oauth/authorize",
        "token_url": "https://orcid.org/oauth/token",
        "userinfo_url": "https://orcid.org/oauth/userinfo",
        "scope": "openid",
    },
}


def auth_router(pg_db: Any) -> APIRouter:
    router = APIRouter(prefix="/api/auth", tags=["auth"])

    @router.get("/me")
    def auth_me(request: Request) -> JSONResponse:
        user = get_current_user(pg_db, request)
        return JSONResponse(
            {
                "enabled": pg_db is not None,
                "authenticated": user is not None,
                "user": user,
                "providers": configured_oauth_providers(),
                "password_enabled": pg_db is not None,
                "ai_requires_login": auth_required_for_ai() and pg_db is not None,
            },
            headers={"Cache-Control": "no-store"},
        )

    @router.post("/register")
    def auth_register(request: Request, data: dict[str, Any] = Body(...)) -> JSONResponse:
        if pg_db is None:
            raise HTTPException(503, "Accounts require the PostgreSQL backend.")
        _enforce_rate_limit(request, "register", limit=6, window_s=600.0)
        email = str(data.get("email") or "").strip().lower()
        password = str(data.get("password") or "")
        display_name = str(data.get("display_name") or "").strip()[:80]
        if not _EMAIL_RE.match(email) or len(email) > 200:
            raise HTTPException(422, "Enter a valid email address.")
        if len(password) < 8 or len(password) > 200:
            raise HTTPException(422, "Password must be at least 8 characters.")
        if not display_name:
            display_name = email.split("@", 1)[0][:60]

        uid = f"usr_{secrets.token_hex(10)}"
        pw_hash = hash_password(password)
        with pg_db.pool.connection() as conn:
            ensure_auth_schema(conn)
            existing = conn.execute("SELECT id FROM verso_app.users WHERE email = %s", (email,)).fetchone()
            if existing:
                raise HTTPException(409, "An account with that email already exists. Try signing in instead.")
            conn.execute(
                """
                INSERT INTO verso_app.users (id, email, display_name, password_hash)
                VALUES (%s, %s, %s, %s)
                """,
                (uid, email, display_name, pw_hash),
            )
            token = _create_session(conn, uid)
            user_row = conn.execute(
                "SELECT id, email, display_name, avatar_url, role FROM verso_app.users WHERE id = %s",
                (uid,),
            ).fetchone()
        resp = JSONResponse({"authenticated": True, "user": _public_user(user_row)}, headers={"Cache-Control": "no-store"})
        _set_session_cookie(resp, request, token)
        return resp

    @router.post("/login")
    def auth_login(request: Request, data: dict[str, Any] = Body(...)) -> JSONResponse:
        if pg_db is None:
            raise HTTPException(503, "Accounts require the PostgreSQL backend.")
        _enforce_rate_limit(request, "login", limit=20, window_s=600.0)
        email = str(data.get("email") or "").strip().lower()
        password = str(data.get("password") or "")
        if not email or not password:
            raise HTTPException(422, "Enter both email and password.")
        with pg_db.pool.connection() as conn:
            ensure_auth_schema(conn)
            row = conn.execute(
                "SELECT id, email, display_name, avatar_url, role, password_hash FROM verso_app.users WHERE email = %s",
                (email,),
            ).fetchone()
            if not row or not row["password_hash"] or not verify_password(password, str(row["password_hash"])):
                raise HTTPException(401, "Email or password did not match.")
            token = _create_session(conn, str(row["id"]))
        resp = JSONResponse({"authenticated": True, "user": _public_user(row)}, headers={"Cache-Control": "no-store"})
        _set_session_cookie(resp, request, token)
        return resp

    @router.post("/logout")
    def auth_logout(request: Request) -> JSONResponse:
        token = request.cookies.get(SESSION_COOKIE)
        if pg_db is not None and token:
            try:
                with pg_db.pool.connection() as conn:
                    ensure_auth_schema(conn)
                    conn.execute("DELETE FROM verso_app.sessions WHERE token_hash = %s", (_hash_token(token),))
            except Exception:
                pass
        resp = JSONResponse({"authenticated": False, "user": None}, headers={"Cache-Control": "no-store"})
        resp.delete_cookie(SESSION_COOKIE, path="/")
        return resp

    @router.get("/oauth/{provider}/start")
    def auth_oauth_start(provider: str, request: Request, next: str = Query("/provenance")) -> RedirectResponse:
        if pg_db is None:
            raise HTTPException(503, "OAuth sign-in requires PostgreSQL.")
        cfg = _OAUTH_CONFIGS.get(provider)
        if not cfg:
            raise HTTPException(404, f"Unknown OAuth provider {provider!r}.")
        cid = os.environ.get(cfg["cid_env"], "").strip()
        sec = os.environ.get(cfg["sec_env"], "").strip()
        if not cid or not sec:
            raise HTTPException(503, f"{provider.title()} OAuth is not configured on this server.")
        safe_next = _safe_next(next)
        # If VERSO_PUBLIC_ORIGIN is pinned and the request arrived via an alias host
        # (e.g. almagest.* instead of verso.*), bounce to the canonical origin BEFORE
        # issuing the state cookie so the callback receives the same-host cookie.
        explicit_origin = os.environ.get("VERSO_PUBLIC_ORIGIN", "").strip().rstrip("/")
        req_host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc).strip().lower()
        if explicit_origin:
            from urllib.parse import urlsplit

            canon_host = (urlsplit(explicit_origin).netloc or "").strip().lower()
            if canon_host and req_host and canon_host != req_host:
                return RedirectResponse(
                    url=f"{explicit_origin}/api/auth/oauth/{provider}/start?{urlencode({'next': safe_next})}",
                    status_code=302,
                )
        redirect_uri = f"{_base_url(request)}/api/auth/oauth/{provider}/callback"
        state_val = _sign_state({"p": provider, "n": safe_next, "nonce": secrets.token_hex(8), "ts": time.time()})
        params = {
            "client_id": cid,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": cfg["scope"],
            "state": state_val,
        }
        resp = RedirectResponse(url=f"{cfg['auth_url']}?{urlencode(params)}", status_code=302)
        resp.set_cookie(
            key=OAUTH_STATE_COOKIE,
            value=state_val,
            max_age=600,
            httponly=True,
            samesite="lax",
            secure=_is_https(request),
            path="/api/auth/oauth",
        )
        return resp

    @router.get("/oauth/{provider}/callback")
    async def auth_oauth_callback(
        provider: str,
        request: Request,
        code: str = Query(""),
        state: str = Query(""),
        error: str = Query(""),
        error_description: str = Query(""),
    ) -> RedirectResponse:
        if pg_db is None:
            raise HTTPException(503, "OAuth sign-in requires PostgreSQL.")
        cfg = _OAUTH_CONFIGS.get(provider)
        if not cfg:
            raise HTTPException(404, f"Unknown OAuth provider {provider!r}.")
        cid = os.environ.get(cfg["cid_env"], "").strip()
        sec = os.environ.get(cfg["sec_env"], "").strip()
        if not cid or not sec:
            raise HTTPException(503, f"{provider.title()} OAuth is not configured on this server.")

        parsed = _verify_state(state) if state else None
        fallback_next = _safe_next(str((parsed or {}).get("n") or "/provenance"))
        if error:
            sep = "&" if "?" in fallback_next else "?"
            msg = error_description.strip() or (
                f"{provider.title()} sign-in was cancelled." if error == "access_denied" else f"{provider.title()} sign-in failed ({error})."
            )
            resp = RedirectResponse(url=f"{fallback_next}{sep}{urlencode({'auth_error': msg[:200]})}", status_code=302)
            resp.delete_cookie(OAUTH_STATE_COOKIE, path="/api/auth/oauth")
            return resp

        cookie_state = request.cookies.get(OAUTH_STATE_COOKIE) or ""
        if not code or not parsed or parsed.get("p") != provider or not hmac.compare_digest(state, cookie_state):
            raise HTTPException(400, "OAuth state check failed; please try signing in again.")

        redirect_uri = f"{_base_url(request)}/api/auth/oauth/{provider}/callback"
        oauth_headers = {"Accept": "application/json", "User-Agent": "VersoProvenanceAtlas/1.0"}
        async with httpx.AsyncClient(timeout=15.0) as client:
            tok_r = await client.post(
                cfg["token_url"],
                data={
                    "client_id": cid,
                    "client_secret": sec,
                    "code": code,
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                },
                headers=oauth_headers,
            )
            if tok_r.status_code >= 400:
                raise HTTPException(502, "OAuth token exchange failed.")
            access_token = (tok_r.json() or {}).get("access_token")
            if not access_token:
                raise HTTPException(502, "OAuth provider returned no access token.")

            info_r = await client.get(
                cfg["userinfo_url"],
                headers={"Authorization": f"Bearer {access_token}", **oauth_headers},
            )
            if info_r.status_code >= 400:
                raise HTTPException(502, "Failed to read user profile from OAuth provider.")
            info = info_r.json() or {}
            email = str(info.get("email") or "").strip().lower()
            if provider == "github" and not email:
                em_r = await client.get(
                    "https://api.github.com/user/emails",
                    headers={"Authorization": f"Bearer {access_token}", **oauth_headers},
                )
                if em_r.status_code == 200:
                    emails = em_r.json() or []
                    prim = next((e for e in emails if e.get("primary") and e.get("verified")), None) or (emails[0] if emails else None)
                    if prim:
                        email = str(prim.get("email") or "").strip().lower()

        prov_uid = str(info.get("sub") or info.get("id") or "").strip()
        if not prov_uid:
            raise HTTPException(502, "OAuth profile had no user identifier.")
        if not email:
            email = f"{provider}-{prov_uid}@users.verso.local"
        full_orcid_name = " ".join(
            p for p in (str(info.get("given_name") or "").strip(), str(info.get("family_name") or "").strip()) if p
        )
        display_name = str(info.get("name") or full_orcid_name or info.get("login") or email.split("@", 1)[0]).strip()[:80]
        avatar_url = str(info.get("picture") or info.get("avatar_url") or "").strip()[:400]

        with pg_db.pool.connection() as conn:
            ensure_auth_schema(conn)
            ident = conn.execute(
                "SELECT user_id FROM verso_app.oauth_identities WHERE provider = %s AND provider_user_id = %s",
                (provider, prov_uid),
            ).fetchone()
            if ident:
                uid = str(ident["user_id"])
            else:
                existing = conn.execute("SELECT id FROM verso_app.users WHERE email = %s", (email,)).fetchone()
                if existing:
                    uid = str(existing["id"])
                else:
                    uid = f"usr_{secrets.token_hex(10)}"
                    conn.execute(
                        """
                        INSERT INTO verso_app.users (id, email, display_name, avatar_url)
                        VALUES (%s, %s, %s, %s)
                        """,
                        (uid, email, display_name, avatar_url),
                    )
                conn.execute(
                    """
                    INSERT INTO verso_app.oauth_identities (provider, provider_user_id, user_id, email)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (provider, provider_user_id) DO NOTHING
                    """,
                    (provider, prov_uid, uid, email),
                )
            token = _create_session(conn, uid)

        resp = RedirectResponse(url=_safe_next(str(parsed.get("n") or "/provenance")), status_code=302)
        resp.delete_cookie(OAUTH_STATE_COOKIE, path="/api/auth/oauth")
        _set_session_cookie(resp, request, token)
        return resp

    return router
