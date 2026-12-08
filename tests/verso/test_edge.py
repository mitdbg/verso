"""Atlas behind the MIT-network front end: who the reader is, the per-reader Ask cap, and the security headers.

The proxy is not run here (tests/ops/test_access.py covers its files); requests
are made with the headers Caddy sends, from a loopback or another address.
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.verso.app import create_app
from services.verso.chat.access import Access
from services.verso.chat.config import ChatConfig, ConfigError
from services.verso.chat.ledger import BudgetExceeded, Ledger
from services.verso.chat.llm import Turn
from services.verso.chat.routes import chat_router
from services.verso.edge import (Edge, EdgeConfigError, EdgeSettings, Reader, content_security_policy,
                                 inline_script_hashes, reader_from_headers)

SECRET = "0123456789abcdef0123456789abcdef0123456789abcdef"
LOCAL = ("127.0.0.1", 50000)
FAR = ("203.0.113.9", 50000)
PROXIED = {"X-Atlas-Proxy-Secret": f"caddy:{SECRET}"}


ADA, BOB = "198.51.100.10", "203.0.113.20"


def as_reader(address: str = ADA) -> dict[str, str]:
    """The headers Caddy sends for a reader connecting from ``address``."""
    return {**PROXIED, "X-Atlas-Reader-Address": address}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("ATLAS_PROXY_SECRET_FILE", "ATLAS_CSP", "ATLAS_CSP_EXTRA_HOSTS", "ATLAS_PUBLIC",
                 "ATLAS_ACCESS_TOKEN_FILE", "ATLAS_ACCESS_TOKEN", "ATLAS_BIND_HOST", "UVICORN_HOST",
                 "OPENROUTER_KEY_FILE", "OPENROUTER_API_KEY", "ATLAS_CHAT_READER_DAY_CAP_USD"):
        monkeypatch.delenv(name, raising=False)


def page_root(tmp_path):
    """A built frontend with the inline scripts the real build has, and the boot marker."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "index-BN-9vLE8.js").write_text("console.log(1)")
    (tmp_path / "index.html").write_text(
        "<!doctype html><html><head><title>Atlas</title></head><body><div id=root></div>"
        "<script>window.__first=1</script><!-- atlas-boot -->"
        "<script>(function(){window.__prefetch=2})()</script>"
        '<script type="module" crossorigin src="/assets/index-BN-9vLE8.js"></script></body></html>')
    return tmp_path


def app_with(tmp_path, settings: EdgeSettings):
    return create_app(static_root=str(page_root(tmp_path)), provenance_chat=chat_router(
        None, ChatConfig(ledger_path=tmp_path / "l.jsonl")), edge=settings, findings=None)


# --- identity -------------------------------------------------------------------------------------------------

def test_without_a_proxy_secret_identity_headers_are_ignored_and_the_tunnel_is_unchanged(tmp_path):
    with TestClient(app_with(tmp_path, EdgeSettings()), client=LOCAL) as c:
        # Even the right-looking headers name nobody: no secret is configured, so nothing is trusted.
        session = c.get("/api/atlas/session", headers=as_reader()).json()
        assert session == {"proxy": False, "proxied": False, "name": None}
        assert c.get("/api/atlas/config", headers=as_reader()).status_code == 200
        page = c.get("/")
        assert page.status_code == 200 and "content-security-policy" not in page.headers
        # The policy is reported, not enforced, so nothing the page does is blocked on the tunnel.
        assert "script-src 'self' 'sha256-" in page.headers["content-security-policy-report-only"]


def test_the_front_end_reader_is_trusted_only_from_loopback_with_the_secret(tmp_path):
    app = app_with(tmp_path, EdgeSettings(secret=SECRET, csp="enforce"))
    with TestClient(app, client=LOCAL) as c:
        me = c.get("/api/atlas/session", headers=as_reader(ADA))
        assert me.status_code == 200 and me.headers["cache-control"] == "no-store"
        assert me.json() == {"proxy": True, "proxied": True, "name": ADA}
        assert c.get("/api/atlas/config", headers=as_reader()).status_code == 200
        # The SSH tunnel and local processes send no proxy secret: served as before, as nobody.
        assert c.get("/api/atlas/session").json()["proxied"] is False
        assert c.get("/api/atlas/config").status_code == 200
        # A local process that names an address without the secret is not believed.
        spoof = {"X-Atlas-Reader-Address": ADA, "X-Forwarded-For": ADA}
        assert c.get("/api/atlas/session", headers=spoof).json()["proxied"] is False


@pytest.mark.parametrize("headers, status, code", [
    ({"X-Atlas-Proxy-Secret": "caddy:wrong", "X-Atlas-Reader-Address": ADA}, 403, "proxy_refused"),
    # Caddy could not read its copy of the secret: the header is "caddy:" alone, refused, not taken as the tunnel.
    ({"X-Atlas-Proxy-Secret": "caddy:", "X-Atlas-Reader-Address": ADA}, 403, "proxy_refused"),
    ({"X-Atlas-Proxy-Secret": SECRET, "X-Atlas-Reader-Address": ADA}, 403, "proxy_refused"),   # no prefix
    # The right secret but no valid reader address: a front-end route that forgot to name the reader.
    (PROXIED, 401, "reader_unknown"),
    ({**PROXIED, "X-Atlas-Reader-Address": ""}, 401, "reader_unknown"),
    ({**PROXIED, "X-Atlas-Reader-Address": "example.org"}, 401, "reader_unknown"),
    ({**PROXIED, "X-Atlas-Reader-Address": "198.51.100.10, 1.2.3.4"}, 401, "reader_unknown"),
    ({**PROXIED, "X-Atlas-Reader-Address": "198.51.100.10<script>"}, 401, "reader_unknown"),
])
def test_proxied_requests_fail_closed(tmp_path, headers, status, code):
    with TestClient(app_with(tmp_path, EdgeSettings(secret=SECRET, csp="enforce")), client=LOCAL) as c:
        for path in ("/api/atlas/config", "/api/atlas/session", "/", "/api/atlas/provenance/chat/config"):
            r = c.get(path, headers=headers)
            assert r.status_code == status and r.json()["detail"]["code"] == code, path
            assert r.headers["x-frame-options"] == "DENY"


def test_the_right_secret_from_another_machine_is_refused(tmp_path):
    with TestClient(app_with(tmp_path, EdgeSettings(secret=SECRET, csp="enforce")), client=FAR) as c:
        r = c.get("/api/atlas/session", headers=as_reader())
        assert r.status_code == 403 and r.json()["detail"]["code"] == "proxy_refused"


def test_the_reader_is_the_address_caddy_names_in_one_spelling():
    def h(address):
        return {b"x-atlas-reader-address": address.encode()}
    assert reader_from_headers(h(ADA)) == Reader(ADA)
    assert reader_from_headers(h(ADA)).key == f"ip:{ADA}"
    # One IPv6 reader has one key however the address is written ({remote_host} may bracket it).
    assert reader_from_headers(h("[2001:DB8:0:0::1]")).key == reader_from_headers(h("2001:db8::1")).key == "ip:2001:db8::1"
    assert reader_from_headers(h("")) is None and reader_from_headers({}) is None
    assert reader_from_headers(h("198.51.100")) is None
    # Other headers a client might send name nobody.
    assert reader_from_headers({b"x-forwarded-for": ADA.encode(), b"x-auth-request-user": b"ada"}) is None


def test_a_named_but_unusable_secret_stops_the_service(tmp_path, monkeypatch):
    monkeypatch.setenv("ATLAS_PROXY_SECRET_FILE", str(tmp_path / "missing"))
    with pytest.raises(EdgeConfigError, match="does not exist"):
        create_app(provenance_chat=FastAPI().router, findings=None)
    short = tmp_path / "short"
    short.write_text("too-short\n")
    monkeypatch.setenv("ATLAS_PROXY_SECRET_FILE", str(short))
    with pytest.raises(EdgeConfigError, match="at least 32"):
        create_app(provenance_chat=FastAPI().router, findings=None)
    good = tmp_path / "good"
    good.write_text(SECRET + "\n")
    monkeypatch.setenv("ATLAS_PROXY_SECRET_FILE", str(good))
    assert EdgeSettings.from_env().secret == SECRET and EdgeSettings.from_env().csp == "auto"
    monkeypatch.setenv("ATLAS_CSP", "sometimes")
    with pytest.raises(EdgeConfigError, match="ATLAS_CSP"):
        EdgeSettings.from_env()
    monkeypatch.setenv("ATLAS_CSP", "off")
    monkeypatch.setenv("ATLAS_CSP_EXTRA_HOSTS", "http://insecure.example")
    with pytest.raises(EdgeConfigError, match="https"):
        EdgeSettings.from_env()


# --- security headers -----------------------------------------------------------------------------------------

def sha(body: str) -> str:
    return base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()


def test_the_page_policy_lists_exactly_its_inline_scripts_and_a_304_keeps_it(tmp_path):
    with TestClient(app_with(tmp_path, EdgeSettings(secret=SECRET, csp="enforce")), client=LOCAL) as c:
        page = c.get("/?from=-300&to=-100", headers=as_reader())
        policy = page.headers["content-security-policy"]
        scripts = re.findall(r"<script>(.*?)</script>", page.text, re.S)
        assert len(scripts) == 2
        assert sorted(re.findall(r"'sha256-([^']+)'", policy)) == sorted(sha(s) for s in scripts)
        for directive in ("default-src 'self'", "frame-ancestors 'none'", "object-src 'none'", "base-uri 'none'",
                          "worker-src 'self' blob:", "connect-src 'self' https://tiles.openfreemap.org"):
            assert directive in policy
        assert "unsafe-eval" not in policy and "'unsafe-inline'" not in policy.split("script-src", 1)[1].split(";")[0]
        assert page.headers["referrer-policy"] == "strict-origin-when-cross-origin"
        assert "geolocation=()" in page.headers["permissions-policy"]
        assert page.headers["x-content-type-options"] == "nosniff"
        # Revalidation: the 304 carries no policy, so the browser keeps the stored page's hashes.
        again = c.get("/?from=-300&to=-100", headers={**as_reader(), "If-None-Match": page.headers["etag"]})
        assert again.status_code == 304
        assert "content-security-policy" not in again.headers
        # Other responses get the policy without inline scripts.
        api = c.get("/api/atlas/config", headers=as_reader())
        assert "'sha256-" not in api.headers["content-security-policy"]
        asset = c.get("/assets/index-BN-9vLE8.js", headers=as_reader())
        assert asset.headers["content-security-policy"] == content_security_policy()


def test_csp_off_sends_no_policy_but_keeps_the_other_headers(tmp_path):
    with TestClient(app_with(tmp_path, EdgeSettings(csp="off")), client=LOCAL) as c:
        page = c.get("/")
        assert not any(k.startswith("content-security-policy") for k in page.headers)
        assert page.headers["x-frame-options"] == "DENY"


def test_inline_script_hashes_skip_external_scripts():
    html = '<script src="/a.js"></script><script>x()</script><SCRIPT type="module">y()</script ><script>x()</script>'
    assert inline_script_hashes(html) == (sha("x()"), sha("y()"))


# --- the per-reader Ask cap ---------------------------------------------------------------------------------

def hold(ledger, reader=None, amount_tokens=1000, conversation="c"):
    """Reserve a call costing $0.001 per token of output (prompt free)."""
    return ledger.reserve(answer_spent=0.0, input_usd=0.0, output_usd_per_token=0.001, max_tokens=amount_tokens,
                          min_tokens=1, conversation=conversation, reader=reader)


def test_each_reader_has_a_daily_cap_beside_the_total(tmp_path):
    ledger = Ledger(tmp_path / "l.jsonl", day_cap_usd=5.0, answer_cap_usd=10.0, reader_cap_usd=1.0)
    first = hold(ledger, "ip:ada")                 # the reader's whole dollar
    assert first.max_tokens == 1000 and first.reader == "ip:ada"
    ledger.settle(first, 0.6, conversation="c", model="m")
    second = hold(ledger, "ip:ada")                # 40 cents left for this reader
    assert second.max_tokens == 400
    ledger.settle(second, 0.4, conversation="c", model="m")
    with pytest.raises(BudgetExceeded) as refused:
        hold(ledger, "ip:ada")
    assert refused.value.scope == "reader"
    with pytest.raises(BudgetExceeded) as refused:
        ledger.check_day("ip:ada")
    assert refused.value.scope == "reader"
    # Another reader, and the tunnel (no reader), are not held back by Ada's cap.
    assert hold(ledger, "ip:bob").max_tokens == 1000
    ledger.check_day()
    assert hold(ledger, None).max_tokens == 1000
    # The rows name the reader; a fresh ledger on the same file counts the same.
    rows = [json.loads(line) for line in (tmp_path / "l.jsonl").read_text().splitlines()]
    assert {r.get("reader") for r in rows} == {"ip:ada", "ip:bob", None}
    again = Ledger(tmp_path / "l.jsonl", day_cap_usd=5.0, answer_cap_usd=10.0, reader_cap_usd=1.0)
    assert again.reader_total("ip:ada") == pytest.approx(1.0)
    assert again.reader_total("ip:bob") == pytest.approx(1.0)       # an open hold counts in full
    assert again.day_total() == pytest.approx(3.0)
    status = again.status("ip:ada")
    assert status["reader_cap_usd"] == 1.0 and status["available"] is False
    assert again.status()["available"] is True and "reader_cap_usd" not in again.status()


def test_the_total_still_holds_over_all_readers(tmp_path):
    ledger = Ledger(tmp_path / "l.jsonl", day_cap_usd=2.0, answer_cap_usd=10.0, reader_cap_usd=1.0)
    for who in ("ip:a", "ip:b"):
        h = hold(ledger, who)
        ledger.settle(h, 1.0, conversation="c", model="m")
    with pytest.raises(BudgetExceeded) as refused:
        hold(ledger, "ip:c")
    assert refused.value.scope == "day"


def test_reader_cap_is_configured_and_zero_turns_it_off(tmp_path, monkeypatch):
    assert ChatConfig.from_env().reader_day_cap_usd == 1.0 and ChatConfig.from_env().day_cap_usd == 5.0
    monkeypatch.setenv("ATLAS_CHAT_READER_DAY_CAP_USD", "0.25")
    assert ChatConfig.from_env().reader_day_cap_usd == 0.25
    monkeypatch.setenv("ATLAS_CHAT_READER_DAY_CAP_USD", "-1")
    with pytest.raises(ConfigError, match="READER_DAY_CAP"):
        ChatConfig.from_env()
    off = Ledger(tmp_path / "l.jsonl", day_cap_usd=5.0, answer_cap_usd=10.0, reader_cap_usd=0)
    h = hold(off, "ip:ada", amount_tokens=3000)
    assert h.max_tokens == 3000


# --- Ask through the proxy ----------------------------------------------------------------------------------

class OneAnswer:
    model = "fake/model"

    def __init__(self, cost: float = 0.3):
        self.cost = cost

    async def stream(self, messages, tools, *, max_tokens, tool_choice="auto"):
        yield "Here."
        yield Turn(content="Here.", tool_calls=[], finish_reason="stop", usage={"cost": self.cost})


class NoTools:
    instructions = ""
    specs: list = []

    async def call(self, name, args):
        return "", False


@contextlib.asynccontextmanager
async def no_tools():
    yield NoTools()


class MapReader:
    generation_id = "gen"

    def map_places(self, f=None):
        return []

    def periods(self):
        return []


def ask_app(tmp_path, *, public=False, reader_cap=1.0, rate_limit=10, cost=0.3):
    cfg = ChatConfig(generation="gen", ledger_path=tmp_path / "l.jsonl", price_input_usd_per_mtok=1.0,
                     price_output_usd_per_mtok=10.0, public=public, reader_day_cap_usd=reader_cap,
                     rate_limit=rate_limit, min_output_tokens=100, max_output_tokens=1000, grounding=False)
    app = FastAPI()
    app.include_router(chat_router(None, cfg, model_factory=lambda: OneAnswer(cost),
                                   toolbox_factory=no_tools, access=Access(cfg, proxy=True, host="127.0.0.1")))
    app.add_middleware(Edge, settings=EdgeSettings(secret=SECRET, csp="enforce"))
    return app


def events(response) -> list[dict]:
    return [json.loads(line[5:]) for line in response.text.splitlines() if line.startswith("data:")]


def test_ask_counts_each_reader_on_their_own(tmp_path):
    app = ask_app(tmp_path, rate_limit=1, cost=0.001)
    c = TestClient(app, client=LOCAL)
    conf = c.get("/api/atlas/provenance/chat/config", headers=as_reader(ADA)).json()
    assert conf["access"] == "granted" and conf["reader"] == {"name": ADA}
    assert conf["budget"]["reader_cap_usd"] == 1.0 and conf["budget"]["day_cap_usd"] == 5.0
    assert c.get("/api/atlas/provenance/chat/config").json()["reader"] is None
    assert c.post("/api/atlas/provenance/chat", json={"question": "x"}, headers=as_reader(ADA)).status_code == 200
    # Ada's second question is over her rate limit; Bob's first is not, nor is the tunnel's.
    assert c.post("/api/atlas/provenance/chat", json={"question": "x"}, headers=as_reader(ADA)).status_code == 429
    assert c.post("/api/atlas/provenance/chat", json={"question": "x"}, headers=as_reader(BOB)).status_code == 200
    assert c.post("/api/atlas/provenance/chat", json={"question": "x"}).status_code == 200
    rows = [json.loads(line) for line in (tmp_path / "l.jsonl").read_text().splitlines()]
    assert [r.get("reader") for r in rows if r["kind"] == "call"] == [f"ip:{ADA}", f"ip:{BOB}", None]


def test_a_reader_over_their_cap_is_told_so_and_others_still_get_answers(tmp_path):
    c = TestClient(ask_app(tmp_path, reader_cap=0.5, cost=0.5), client=LOCAL)
    first = events(c.post("/api/atlas/provenance/chat", json={"question": "x"}, headers=as_reader(ADA)))
    assert first[-1]["type"] == "done"
    over = events(c.post("/api/atlas/provenance/chat", json={"question": "x"}, headers=as_reader(ADA)))
    assert over[-1]["type"] == "error" and over[-1]["code"] == "budget_reader"
    assert "your own spending limit" in over[-1]["message"]
    assert events(c.post("/api/atlas/provenance/chat", json={"question": "x"}, headers=as_reader(BOB)))[-1]["type"] == "done"


def test_a_published_server_with_the_proxy_serves_front_end_readers_only(tmp_path):
    # ATLAS_PUBLIC without an access token used to switch Ask off; with the front end, readers arrive through it.
    c = TestClient(ask_app(tmp_path, public=True, cost=0.001), client=LOCAL)
    assert c.get("/api/atlas/provenance/chat/config", headers=as_reader()).json()["enabled"] is True
    assert c.post("/api/atlas/provenance/chat", json={"question": "x"}, headers=as_reader()).status_code == 200
    anonymous = c.post("/api/atlas/provenance/chat", json={"question": "x"})
    assert anonymous.status_code == 503 and anonymous.json()["detail"]["code"] == "disabled"


def test_with_the_front_end_installed_the_policy_is_enforced_behind_it_and_only_reported_on_the_tunnel(tmp_path):
    # The drop-in configures the secret for the whole process: the tunnel must still see report-only.
    with TestClient(app_with(tmp_path, EdgeSettings(secret=SECRET, csp="auto")), client=LOCAL) as c:
        tunnel = c.get("/")
        assert "content-security-policy" not in tunnel.headers
        assert "script-src 'self' 'sha256-" in tunnel.headers["content-security-policy-report-only"]
        assert "content-security-policy" not in c.get("/api/atlas/config").headers
        front = c.get("/", headers=as_reader())
        assert "script-src 'self' 'sha256-" in front.headers["content-security-policy"]
        assert "content-security-policy-report-only" not in front.headers
        assert "content-security-policy" in c.get("/api/atlas/config", headers=as_reader()).headers
        # The page's ETag differs, so a cached tunnel copy is never served with the front end's policy.
        assert tunnel.headers["etag"] != front.headers["etag"]
