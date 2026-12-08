"""Who may use Ask: an optional shared access token, required once Atlas is reachable from other machines.

This is a stop-gap until the researcher login (issues #48 and #57). There is
one token for everyone, read from the file named by ``ATLAS_ACCESS_TOKEN_FILE``.

- No token set: Ask answers only clients on this machine (loopback), and is
  switched off altogether when the service binds a non-loopback address or
  ``ATLAS_PUBLIC`` says a proxy or tunnel publishes it.
- Token set: every question must carry it, either as
  ``Authorization: Bearer <token>`` or as the session cookie the browser gets
  from ``POST /api/atlas/chat/access``. The cookie is signed with a key derived
  from the token, so changing the token ends every session; it holds no secret.

A reader who came through the public front end (``services/atlas/edge.py``)
needs no token: the front end let in only readers with the shared login, and each address is
its own client (``reader:ip:<address>``), with its own rate limits and spend
cap. With the front end configured (``proxy=True``), a reachable server may
run Ask without a token, because readers arrive through it; anonymous clients
other than this machine are still refused.

The token and cookie values are never logged.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import secrets
import sys
import time

from .config import ChatConfig, ConfigError

COOKIE = "atlas_access"


class Refused(Exception):
    """A request Ask will not serve. ``code`` is machine-readable; ``message`` is shown to the reader."""

    def __init__(self, status: int, code: str, message: str, *, retry_after_s: int | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.retry_after_s = status, code, message, retry_after_s


def is_loopback(host: str | None) -> bool:
    if not host:
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def bind_host(argv: list[str] | None = None, env: dict[str, str] | None = None) -> str | None:
    """The address the server listens on, when it can be known: ``ATLAS_BIND_HOST``, else uvicorn's ``--host``.

    ``None`` means unknown (a socket handed over by a supervisor, a Unix socket, another server).
    """
    env = os.environ if env is None else env
    argv = sys.argv if argv is None else argv
    declared = env.get("ATLAS_BIND_HOST", "").strip()
    if declared:
        return declared
    for i, arg in enumerate(argv):
        if arg == "--host" and i + 1 < len(argv):
            return argv[i + 1]
        if arg.startswith("--host="):
            return arg.split("=", 1)[1]
    return env.get("UVICORN_HOST", "").strip() or None


def _session_key(token: str) -> bytes:
    return hashlib.sha256(b"atlas-access-session\0" + token.encode()).digest()


def _sign(key: bytes, body: str) -> str:
    return hmac.new(key, body.encode(), hashlib.sha256).hexdigest()


class Access:
    def __init__(self, cfg: ChatConfig, *, host: str | None = None, clock=time.time, proxy: bool = False):
        self.cfg = cfg
        self._clock = clock
        host = host if host is not None else bind_host()
        #: Other machines can reach the service, as far as its configuration says.
        self.exposed = cfg.public or (host is not None and not is_loopback(host))
        #: The public front end names readers (its shared secret is configured; see edge.py).
        self.proxy = proxy

    def token(self) -> str | None:
        return self.cfg.access_token()

    def startup_problem(self) -> str | None:
        """Why Ask must stay off on this server, or ``None``. Never names a secret."""
        try:
            token = self.token()
        except ConfigError as e:
            return str(e)
        if self.exposed and not token and not self.proxy:
            return f"the service is reachable from other machines and {self.cfg.access_token_vars[0]} is not set"
        return None

    def new_session(self) -> tuple[str, int]:
        """A signed session cookie value and its lifetime in seconds. Call only after ``matches``."""
        token = self.token()
        assert token
        ttl = int(self.cfg.session_ttl_s)
        body = f"{int(self._clock()) + ttl}.{secrets.token_hex(8)}"
        return f"{body}.{_sign(_session_key(token), body)}", ttl

    def matches(self, candidate: str) -> bool:
        token = self.token()
        return bool(token) and hmac.compare_digest(candidate.encode(), token.encode())

    def _session_id(self, cookie: str | None, token: str) -> str | None:
        parts = (cookie or "").split(".")
        if len(parts) != 3 or not parts[0].isdigit():
            return None
        body = f"{parts[0]}.{parts[1]}"
        if not hmac.compare_digest(_sign(_session_key(token), body), parts[2]) or int(parts[0]) <= self._clock():
            return None
        return parts[1]

    def state(self, *, authorization: str | None, cookie: str | None, reader: str | None = None) -> str:
        """``open`` (no token is set), ``granted`` or ``required``. A front-end reader is ``granted``."""
        if reader:
            return "granted"
        token = self.token()
        if not token:
            return "open"
        return "granted" if self._client(token, authorization, cookie, "") else "required"

    def _client(self, token: str, authorization: str | None, cookie: str | None, address: str) -> str | None:
        scheme, _, value = (authorization or "").partition(" ")
        if scheme.lower() == "bearer" and value and hmac.compare_digest(value.strip().encode(), token.encode()):
            return f"ip:{address}"
        session = self._session_id(cookie, token)
        return f"session:{session}" if session else None

    def client(self, *, authorization: str | None, cookie: str | None, address: str | None,
               reader: str | None = None) -> str:
        """The client's key for rate limiting, or ``Refused`` when it may not ask.

        A front-end reader is their own client, as is a browser session; anything else is counted by address.
        """
        if reader:
            return f"reader:{reader}"
        token = self.token()
        if not token:
            if self.exposed or not is_loopback(address):
                raise Refused(503, "disabled", "Ask is switched off on this server.")
            return f"ip:{address}"
        key = self._client(token, authorization, cookie, address or "")
        if key is None:
            raise Refused(401, "access_required", "This server asks for an access code before it answers questions.")
        return key
