"""Tests for hardened OAuth 2.0 (Google / GitHub / ORCID) flows in services/verso/auth.py."""
from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.verso import auth as AUTH


class _FakeResult:
    def __init__(self, row: dict[str, Any] | None = None) -> None:
        self._row = row

    def fetchone(self) -> dict[str, Any] | None:
        return self._row


class _FakeConn:
    def __init__(self, store: dict[str, Any]) -> None:
        self.store = store

    def __enter__(self) -> "_FakeConn":
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> _FakeResult:
        q = " ".join(sql.split()).upper()
        if q.startswith("SELECT USER_ID FROM VERSO_APP.OAUTH_IDENTITIES"):
            prov, puid = params
            uid = self.store["identities"].get((prov, puid))
            return _FakeResult({"user_id": uid} if uid else None)
        if q.startswith("SELECT ID FROM VERSO_APP.USERS WHERE EMAIL"):
            email = params[0]
            for u in self.store["users"].values():
                if u["email"] == email:
                    return _FakeResult({"id": u["id"]})
            return _FakeResult(None)
        if q.startswith("INSERT INTO VERSO_APP.USERS"):
            uid, email, name, avatar = params
            self.store["users"][uid] = {
                "id": uid,
                "email": email,
                "display_name": name,
                "avatar_url": avatar,
                "role": "researcher",
            }
            return _FakeResult(None)
        if q.startswith("INSERT INTO VERSO_APP.OAUTH_IDENTITIES"):
            prov, puid, uid, _email = params
            self.store["identities"][(prov, puid)] = uid
            return _FakeResult(None)
        if q.startswith("INSERT INTO VERSO_APP.SESSIONS"):
            thash, uid, _exp = params
            self.store["sessions"][thash] = uid
            return _FakeResult(None)
        if "FROM VERSO_APP.SESSIONS S JOIN VERSO_APP.USERS U" in q:
            thash = params[0]
            uid = self.store["sessions"].get(thash)
            if uid and uid in self.store["users"]:
                return _FakeResult(self.store["users"][uid])
            return _FakeResult(None)
        return _FakeResult(None)


class _FakePool:
    def __init__(self, store: dict[str, Any]) -> None:
        self.store = store

    def connection(self) -> _FakeConn:
        return _FakeConn(self.store)


class _FakePgDb:
    def __init__(self) -> None:
        self.store: dict[str, Any] = {"users": {}, "identities": {}, "sessions": {}}
        self.pool = _FakePool(self.store)


def _make_client(monkeypatch: Any) -> tuple[TestClient, _FakePgDb]:
    AUTH._SCHEMA_READY = False
    monkeypatch.setenv("VERSO_AUTH_SECRET", "unit-test-secret-key")
    monkeypatch.setenv("VERSO_OAUTH_GITHUB_CLIENT_ID", "gh-cid")
    monkeypatch.setenv("VERSO_OAUTH_GITHUB_CLIENT_SECRET", "gh-sec")
    monkeypatch.setenv("VERSO_OAUTH_ORCID_CLIENT_ID", "or-cid")
    monkeypatch.setenv("VERSO_OAUTH_ORCID_CLIENT_SECRET", "or-sec")
    pg = _FakePgDb()
    app = FastAPI()
    app.include_router(AUTH.auth_router(pg))
    return TestClient(app, follow_redirects=False), pg


def test_oauth_start_bounces_alias_host_to_canonical_public_origin(monkeypatch: Any) -> None:
    monkeypatch.setenv("VERSO_PUBLIC_ORIGIN", "https://verso.example.org")
    client, _ = _make_client(monkeypatch)
    r = client.get(
        "/api/auth/oauth/github/start?next=%2Fprovenance%2Freview",
        headers={"x-forwarded-host": "almagest.example.org", "x-forwarded-proto": "https"},
    )
    assert r.status_code == 302
    assert r.headers["location"] == (
        "https://verso.example.org/api/auth/oauth/github/start?next=%2Fprovenance%2Freview"
    )
    assert AUTH.OAUTH_STATE_COOKIE not in r.cookies


def test_oauth_callback_handles_cancelled_login_gracefully(monkeypatch: Any) -> None:
    monkeypatch.delenv("VERSO_PUBLIC_ORIGIN", raising=False)
    client, _ = _make_client(monkeypatch)
    start = client.get("/api/auth/oauth/github/start?next=%2Fprovenance%2Freview")
    assert start.status_code == 302
    state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]

    client.cookies.set(AUTH.OAUTH_STATE_COOKIE, state)
    cb = client.get(f"/api/auth/oauth/github/callback?error=access_denied&state={state}")
    assert cb.status_code == 302
    loc = urlsplit(cb.headers["location"])
    assert loc.path == "/provenance/review"
    qs = parse_qs(loc.query)
    assert "cancelled" in qs["auth_error"][0].lower()


def test_oauth_github_private_email_and_orcid_given_family_name(monkeypatch: Any) -> None:
    monkeypatch.delenv("VERSO_PUBLIC_ORIGIN", raising=False)
    client, pg = _make_client(monkeypatch)

    class _MockResp:
        def __init__(self, status_code: int, payload: Any) -> None:
            self.status_code = status_code
            self._payload = payload

        def json(self) -> Any:
            return self._payload

    class _MockAsyncClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> "_MockAsyncClient":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def post(self, url: str, **kwargs: Any) -> _MockResp:
            assert "User-Agent" in kwargs.get("headers", {})
            return _MockResp(200, {"access_token": "tok-123"})

        async def get(self, url: str, **kwargs: Any) -> _MockResp:
            assert "User-Agent" in kwargs.get("headers", {})
            if url == "https://api.github.com/user":
                return _MockResp(200, {"id": 42, "login": "curator42", "name": "Curator Ada", "email": None})
            if url == "https://api.github.com/user/emails":
                return _MockResp(200, [{"email": "ada@museum.org", "primary": True, "verified": True}])
            if url == "https://orcid.org/oauth/userinfo":
                return _MockResp(200, {"sub": "0000-0001-2345-6789", "given_name": "Rose", "family_name": "Valland"})
            return _MockResp(404, {})

    monkeypatch.setattr(AUTH.httpx, "AsyncClient", _MockAsyncClient)

    # 1. GitHub flow (with private email fallback)
    s_gh = client.get("/api/auth/oauth/github/start?next=%2Fprovenance%2Fask")
    st_gh = parse_qs(urlsplit(s_gh.headers["location"]).query)["state"][0]
    client.cookies.set(AUTH.OAUTH_STATE_COOKIE, st_gh)
    cb_gh = client.get(f"/api/auth/oauth/github/callback?code=abc&state={st_gh}")
    assert cb_gh.status_code == 302
    assert cb_gh.headers["location"] == "/provenance/ask"
    assert any(u["email"] == "ada@museum.org" and u["display_name"] == "Curator Ada" for u in pg.store["users"].values())

    # 2. ORCID flow (given_name + family_name combined when name is absent)
    s_or = client.get("/api/auth/oauth/orcid/start?next=%2Fprovenance")
    st_or = parse_qs(urlsplit(s_or.headers["location"]).query)["state"][0]
    client.cookies.set(AUTH.OAUTH_STATE_COOKIE, st_or)
    cb_or = client.get(f"/api/auth/oauth/orcid/callback?code=xyz&state={st_or}")
    assert cb_or.status_code == 302
    assert any(u["display_name"] == "Rose Valland" for u in pg.store["users"].values())
