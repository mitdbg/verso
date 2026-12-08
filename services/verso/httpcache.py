"""Let browsers keep API answers for as long as the generation and the code stay the same.

Atlas reads one pinned generation, so the answer to a GET changes only when
the service is restarted on another generation or with other code. The
service names that pair in a short tag:

* every API response carries ``Atlas-Cache-Tag: <tag>``, and the bootstrap (inlined
  in the page, which is always revalidated) carries it as ``cache_tag``: that is
  where the frontend takes it from, so a returning browser never sends an old tag;
* a request that sends the current tag back as ``g=<tag>`` is answered with
  ``Cache-Control: private, max-age=31536000, immutable``, so the browser
  never asks for that URL again;
* a request with no tag, or with the tag of an earlier deployment, is answered
  as before (the endpoint's own ``Cache-Control``, if it sets one) and learns
  the current tag from the header.

Through a 400 ms link this turns every repeat view, in any later session, into
no request at all, and it cannot serve one generation's data as another's:
the tag is part of the URL. Ask (``/api/atlas/chat``) is never cached.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, Request

IMMUTABLE = "private, max-age=31536000, immutable"
#: Answers that can differ between two tries on the same generation: an exact search
#: count is "refused" when the read times out, and may succeed later.
NOT_FINAL = frozenset({"/api/atlas/search/total"})
HEADER = "Atlas-Cache-Tag"


def code_fingerprint() -> str:
    """A hash of the service's own source: a new deployment gets a new tag."""
    digest = hashlib.sha256()
    here = Path(__file__).parent
    for path in sorted(here.rglob("*.py")):
        digest.update(str(path.relative_to(here)).encode())
        digest.update(path.read_bytes())
    # The epoch is the operator's switch to make every browser ask again
    # (set VERSO_CACHE_EPOCH or ATLAS_CACHE_EPOCH to any new value).
    for name in ("VERSO_CACHE_EPOCH", "ATLAS_CACHE_EPOCH"):
        digest.update(f"|{name}={os.environ.get(name, '')}".encode())
    return digest.hexdigest()


def cache_tag(generation_id: str, code: str) -> str:
    return hashlib.sha256(f"{generation_id}|{code}".encode()).hexdigest()[:16]


def install(app: FastAPI, generation_id: Callable[[], str]) -> Callable[[], str]:
    """Add the tag header and the ``immutable`` answer to ``app``'s API GETs; return the tag's getter."""
    code = code_fingerprint()
    tags: dict[str, str] = {}

    def current() -> str:
        generation = generation_id()
        if generation not in tags:
            tags[generation] = cache_tag(generation, code)
        return tags[generation]

    @app.middleware("http")
    async def api_cache(request: Request, call_next):
        response = await call_next(request)
        path = request.url.path
        # Ask and the labelling page change between two asks on the same generation: never kept.
        if request.method != "GET" or not path.startswith("/api/atlas/") \
                or path.startswith(("/api/atlas/chat", "/api/atlas/labelling")):
            return response
        try:
            tag = current()
        except Exception:  # noqa: BLE001 - the reader is not up yet; answer without a tag
            return response
        response.headers[HEADER] = tag
        if response.status_code == 200 and request.query_params.get("g") == tag and path not in NOT_FINAL:
            response.headers["Cache-Control"] = IMMUTABLE
        return response

    return current
