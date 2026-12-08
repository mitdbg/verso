"""What Atlas does at its edge: who the reader is when the front end sends them, and the security headers.

Atlas listens on loopback only. Two kinds of client reach it:

- the operator through the SSH tunnel, or any process on the host: no proxy
  headers. Nothing changes for them; they have no reader identity.
- the public front end (Caddy, see ``ops/access/``): Caddy lets in only
  requests with the shared reader login and forwards each with the reader's
  network address in ``X-Atlas-Reader-Address`` and a shared secret in
  ``X-Atlas-Proxy-Secret``. Everyone shares one login, so the address is the
  reader: Ask's spend cap and rate limit are kept per address.

The reader header is believed only when ``ATLAS_PROXY_SECRET_FILE`` names the
secret, the request comes from a loopback address, and it carries the secret.
The secret is compared in constant time and never logged.

A request that carries ``X-Atlas-Proxy-Secret`` is a request from the front
end, so it fails closed:

- a wrong or empty secret (a spoof, or Caddy could not read its copy) is 403;
- the right secret from a non-loopback address is 403;
- the right secret without a valid reader address is 401: the front end
  forwarded a request without naming its reader, which only a misconfigured
  route does.

``GET /api/atlas/session`` tells the page whether it came through the front
end and as which reader. It is answered here, never cached.

Every response gets the security headers. The content security policy is
enforced on requests that came through the front end and sent as
report-only on every other request (the SSH tunnel), so the tunnel keeps
working exactly as before while a policy violation still shows in the
browser console. ``ATLAS_CSP`` set to one mode applies it to every request. The app page sets its own
policy with the hashes of its inline scripts (``csp_for_page``); a 304 gets
no policy, so the browser keeps the one stored with the page.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger("uvicorn.error")

SECRET_HEADER = "x-atlas-proxy-secret"
#: Caddy sends ``caddy:<secret>``: when it cannot read its copy the header is ``caddy:``, wrong, not absent.
SECRET_PREFIX = "caddy:"
#: The shortest secret Atlas accepts (``openssl rand -hex 32`` gives 64).
MIN_SECRET_CHARS = 32
SESSION_PATH = "/api/atlas/session"
#: The reader's network address, as Caddy saw the connection (``{remote_host}``).
READER_HEADER = "x-atlas-reader-address"

#: Hosts the built frontend loads map data from (frontend/src: AtlasMap, historicalStyle, mapRendering).
MAP_HOSTS = ("https://tiles.openfreemap.org", "https://s3.amazonaws.com", "https://tiles.maps.eox.at",
             "https://tile.opentopomap.org")
#: Where card images load from (services/atlas/workbench.py). An image only, so it is not in connect-src.
IMAGE_HOST = "https://catalog.archives.gov"
PERMISSIONS_POLICY = ", ".join(f"{feature}=()" for feature in (
    "accelerometer", "autoplay", "camera", "display-capture", "encrypted-media", "geolocation", "gyroscope",
    "hid", "magnetometer", "microphone", "midi", "payment", "publickey-credentials-get", "serial", "usb",
    "xr-spatial-tracking"))
_INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc\s*=)[^>]*>(.*?)</script\s*>", re.S | re.I)


class EdgeConfigError(RuntimeError):
    """The proxy secret is named but cannot be used; the message never holds the secret."""


@dataclass(frozen=True)
class Reader:
    """A reader the front end let in, known by their network address."""
    address: str

    @property
    def key(self) -> str:
        """A stable name for the reader: per-reader limits and spend are kept under it."""
        return f"ip:{self.address}"

    @property
    def name(self) -> str:
        return self.address


def is_loopback(host: str | None) -> bool:
    if not host:
        return False
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def read_secret(env: dict[str, str] | None = None) -> str | None:
    """The shared proxy secret, or ``None`` when no proxy is configured. A named but unusable file is an error."""
    env = os.environ if env is None else env
    name = env.get("ATLAS_PROXY_SECRET_FILE", "").strip()
    if not name:
        return None
    path = Path(name).expanduser()
    if not path.is_file():
        raise EdgeConfigError("ATLAS_PROXY_SECRET_FILE names a file that does not exist")
    secret = path.read_text().strip()
    if len(secret) < MIN_SECRET_CHARS or any(c.isspace() for c in secret):
        raise EdgeConfigError(f"the proxy secret must be one word of at least {MIN_SECRET_CHARS} characters")
    return secret


def csp_mode(env: dict[str, str] | None = None, *, proxied: bool) -> str:
    """``enforce``, ``report-only`` or ``off`` for every request (``ATLAS_CSP``); by default, with a
    front end, ``auto``: enforced on requests that came through it, report-only on the rest."""
    env = os.environ if env is None else env
    raw = env.get("ATLAS_CSP", "").strip().lower()
    if raw and raw not in ("enforce", "report-only", "off"):
        raise EdgeConfigError("ATLAS_CSP must be enforce, report-only or off")
    return raw or ("auto" if proxied else "report-only")


def content_security_policy(script_hashes: tuple[str, ...] = (), extra_hosts: tuple[str, ...] = ()) -> str:
    """The policy for Atlas pages. Inline scripts run only when their hash is listed."""
    hosts = " ".join((*MAP_HOSTS, *extra_hosts))
    scripts = " ".join(["'self'", *(f"'sha256-{h}'" for h in script_hashes)])
    return "; ".join((
        "default-src 'self'",
        f"script-src {scripts}",
        # The page shell and React set inline styles; scripts are what the policy guards.
        "style-src 'self' 'unsafe-inline'",
        # National Archives card images are shown from the National Archives, at full size.
        f"img-src 'self' data: blob: {hosts} {IMAGE_HOST}",
        f"connect-src 'self' {hosts}",
        # MapLibre starts its tile worker from a blob URL.
        "worker-src 'self' blob:",
        "child-src 'self' blob:",
        "font-src 'self' data:",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ))


def inline_script_hashes(html: str) -> tuple[str, ...]:
    """The base64 SHA-256 of every inline script in ``html``, in order, without repeats."""
    seen: dict[str, None] = {}
    for body in _INLINE_SCRIPT.findall(html):
        seen[base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()] = None
    return tuple(seen)


def _extra_hosts(env: dict[str, str] | None = None) -> tuple[str, ...]:
    """More origins the page may load from (``ATLAS_CSP_EXTRA_HOSTS``, space or comma separated)."""
    env = os.environ if env is None else env
    hosts = tuple(h for h in re.split(r"[\s,]+", env.get("ATLAS_CSP_EXTRA_HOSTS", "")) if h)
    bad = [h for h in hosts if not re.fullmatch(r"https://[A-Za-z0-9.-]+(:\d{1,5})?", h)]
    if bad:
        raise EdgeConfigError("ATLAS_CSP_EXTRA_HOSTS takes https:// origins only")
    return hosts


def _header(headers: dict[bytes, bytes], name: str) -> str | None:
    raw = headers.get(name.encode())
    if raw is None:
        return None
    value = raw.decode("latin-1").strip()
    return value if value and value.isprintable() else None


def reader_from_headers(headers: dict[bytes, bytes]) -> Reader | None:
    """The reader the trusted proxy names, or ``None`` when it names no valid IP address."""
    raw = _header(headers, READER_HEADER)
    try:
        address = ipaddress.ip_address((raw or "").strip("[]"))
    except ValueError:
        return None
    return Reader(address=address.compressed)


def reader_of(request: Any) -> Reader | None:
    """The reader of a request, as the edge middleware found it (``None``: not through the front end)."""
    return request.scope.get("state", {}).get("atlas_reader")


@dataclass(frozen=True)
class EdgeSettings:
    """``secret``: the proxy secret (``None``: no front end); ``csp``: enforce, report-only, off or auto."""
    secret: str | None = None
    csp: str = "report-only"
    extra_hosts: tuple[str, ...] = ()

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> EdgeSettings:
        env = os.environ if env is None else env
        secret = read_secret(env)
        return cls(secret=secret, csp=csp_mode(env, proxied=secret is not None), extra_hosts=_extra_hosts(env))


class Edge:
    """ASGI middleware: the reader the front end names, the session endpoint, and the security headers."""

    def __init__(self, app, settings: EdgeSettings):
        self.app = app
        self.secret = settings.secret
        self.csp = settings.csp
        self.extra_hosts = settings.extra_hosts
        self.default_csp = content_security_policy((), self.extra_hosts)

    def mode_for(self, scope) -> str:
        """The policy mode of one request: ``auto`` enforces it only on requests through the front end."""
        if self.csp != "auto":
            return self.csp
        return "enforce" if scope.get("state", {}).get("atlas_reader") is not None else "report-only"

    def csp_header(self, scope) -> str | None:
        return {"enforce": "content-security-policy",
                "report-only": "content-security-policy-report-only"}.get(self.mode_for(scope))

    def page_policy(self, html: str, scope) -> tuple[str, str] | None:
        """The (header, value) of the policy for an HTML page with inline scripts; ``None`` when off."""
        name = self.csp_header(scope)
        if not name:
            return None
        return name, content_security_policy(inline_script_hashes(html), self.extra_hosts)

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        scope.setdefault("state", {})["atlas_reader"] = None
        scope["state"]["atlas_edge"] = self
        headers = dict(scope.get("headers") or ())
        if self.secret is not None and SECRET_HEADER.encode() in headers:
            refusal = self._check_proxied(scope, headers)
            if refusal:
                await self._send_json(send, scope, *refusal)
                return
        if scope.get("path") == SESSION_PATH and scope.get("method") in ("GET", "HEAD"):
            reader = scope["state"]["atlas_reader"]
            await self._send_json(send, scope, 200, {
                "proxy": self.secret is not None, "proxied": reader is not None,
                "name": reader.name if reader else None})
            return
        await self.app(scope, receive, self._with_headers(send, scope))

    def _check_proxied(self, scope, headers: dict[bytes, bytes]) -> tuple[int, dict] | None:
        given = headers[SECRET_HEADER.encode()]
        expected = (SECRET_PREFIX + (self.secret or "")).encode()
        client = scope.get("client") or ("", 0)
        if not hmac.compare_digest(given, expected):
            log.warning("atlas edge: refused a request with a wrong proxy secret from %s", client[0] or "-")
            return 403, {"detail": {"code": "proxy_refused", "message": "This request is not allowed."}}
        if not is_loopback(client[0]):
            log.warning("atlas edge: refused a proxied request from a non-loopback address")
            return 403, {"detail": {"code": "proxy_refused", "message": "This request is not allowed."}}
        reader = reader_from_headers(headers)
        if reader is None:
            log.warning("atlas edge: the front end forwarded a request without a reader address (path %s)",
                        scope.get("path", "")[:80])
            return 401, {"detail": {"code": "reader_unknown", "message": "This request is not allowed."}}
        scope["state"]["atlas_reader"] = reader
        return None

    def _security_headers(self, status: int, existing: set[bytes], scope) -> list[tuple[bytes, bytes]]:
        out = [(b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"strict-origin-when-cross-origin"),
               (b"permissions-policy", PERMISSIONS_POLICY.encode()), (b"x-frame-options", b"DENY"),
               (b"cross-origin-opener-policy", b"same-origin")]
        name = self.csp_header(scope)
        # A 304 keeps the policy stored with the page (with that page's script hashes).
        if name and status != 304 and b"content-security-policy" not in existing \
                and b"content-security-policy-report-only" not in existing:
            out.append((name.encode(), self.default_csp.encode()))
        return [(k, v) for k, v in out if k not in existing]

    def _with_headers(self, send, scope):
        async def wrapped(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or ())
                existing = {k.lower() for k, _ in headers}
                message = {**message, "headers": headers + self._security_headers(message["status"], existing, scope)}
            await send(message)
        return wrapped

    async def _send_json(self, send, scope, status: int, body: dict) -> None:
        payload = json.dumps(body, separators=(",", ":")).encode()
        headers = [(b"content-type", b"application/json"), (b"content-length", str(len(payload)).encode()),
                   (b"cache-control", b"no-store")]
        await self._with_headers(send, scope)({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": payload})


def edge_of(request: Any) -> Edge | None:
    return request.scope.get("state", {}).get("atlas_edge")
