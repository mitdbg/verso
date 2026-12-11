"""HTTP routes for Ask: its configuration, the access code, and one streamed answer per request.

``POST /api/atlas/chat`` takes ``{question, conversation, history, view}`` and
answers with server-sent events (``data: <json>`` lines; event types in
``agent.EVENTS``). The server keeps no conversation state: the browser sends
the earlier turns' text.

A question is checked in this order, and refused with a JSON body
``{"detail": {"code", "message"}}`` at the first check it fails:

1. Ask is configured and allowed to run on this server (503 ``disabled``);
2. the client may use it (401 ``access_required``; see ``access.py``). A reader
   who came through the public front end (``edge.py``) may, and is their own client
   with their own spend cap for the day (``budget_reader`` when it is used up);
3. the request is JSON within the size limits (415, 413 ``too_large``, 422 ``invalid``);
4. the client is under its rate limits (429 ``rate_limited``, with ``Retry-After``);
5. a slot or a place in the queue is free (429 ``queue_full``).

Then the answer streams. If the reader closes the request, the answer's task
is cancelled at once, also in the middle of a model call, and spending stops.

Log lines name the client by a short hash and quote at most the first
``LOG_PREFIX`` characters of the question; they never hold a key, a token, a
cookie, the history or the view.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from ..edge import reader_of
from .access import COOKIE, Access, Refused
from .config import ChatConfig, ConfigError
from .ledger import Ledger
from .memory import Memory
from .limits import Gate, QueueFull, RateLimiter
from .llm import OpenAIModel, OpenRouterModel, Prices, ProviderError, TokenPrices, fetch_prices, provider_client
from .prompt import provenance_prompt
from .mcp_tools import open_toolbox

log = logging.getLogger("uvicorn.error")  # shown in the service log

#: Starter questions for Art provenance: the questions the pages themselves are built to answer.
PROVENANCE_STARTERS = [
    {"id": "pv-dealer", "question": "Which ownership texts name Karl Haberstock, and what does each one say about him?"},
    {"id": "pv-number", "question": "What does the property card for Munich number 10030 record, and which other records state that number?"},
    {"id": "pv-linz", "question": "Which French notices state a Linz number, and what does the sentence that states it say?"},
    {"id": "pv-artist", "question": "Which museum records give Lucas Cranach as the artist, and what do their ownership histories state for the years 1933 to 1945?"},
    {"id": "pv-loss", "question": "Which entries of the French répertoire of losses name Hans Baldung Grien as the artist, and what does each entry say?"},
    {"id": "pv-series", "question": "How many property cards does the graph hold in each series?"},
]
STARTERS = PROVENANCE_STARTERS


@dataclass(frozen=True)
class Profile:
    """What differs between one knowledge base's Ask and another's: its address, prompt, starters and tools."""
    kb: str
    #: The address of the question endpoint; ``/config``, ``/access``, ``/answers/<id>`` and ``/cited`` hang off it.
    base: str
    starters: list[dict[str, str]]
    #: Writes the system prompt from the generation and the graph server's instructions.
    system: Callable[[str, str], str]
    #: Offer Atlas's own index tools and the view tools beside the graph server's. Off: MCP tools only.
    atlas_tools: bool
    #: The session cookie's name; each Ask has its own, so unlocking one does not unlock the other.
    cookie: str
    #: What still works when this Ask does not, said after a refusal.
    elsewhere: str
    #: For each cited id, the page that shows it: ``{id: {"file": address, "title", "kind"}}`` for the ids the
    #: public records hold, nothing for the rest; it returns ``None`` when the records cannot be read.
    #: ``None`` here: this Ask has no such lookup.
    cited: Callable[[list[str]], dict[str, dict[str, Any]] | None] | None = None


#: How much of a question a log line may quote.
LOG_PREFIX = 60
#: How long fetched model prices are trusted.
PRICE_TTL_S = 6 * 3600.0
#: Wrong or right, tries at the access code one address may make in ten minutes.
ACCESS_TRIES = (10, 600.0)

QUEUE_FULL = "Ask is answering other questions and its queue is full. Try again in a minute."
#: After the model provider refused an answer for lack of credit, Ask says it is unavailable for this
#: long instead of letting each reader wait for the same refusal; then the next question tries again.
OUTAGE_RETRY_S = 600.0
#: A provider refusal that means the account has no credit (OpenRouter answers HTTP 402).
NO_CREDIT = re.compile(r"\bHTTP 402\b|insufficient credits?|insufficient (?:funds|balance)|payment required", re.I)
UNAVAILABLE = "The language model behind Ask has run out of credit, so it cannot answer questions for now."
EVERYTHING_ELSE = "The map, the lists, the search and every record page work as usual."
#: Cited ids one request may ask about.
MAX_CITED = 60

def provenance_profile(cited: Callable[[list[str]], dict[str, dict[str, Any]] | None] | None = None) -> Profile:
    """Ask over the provenance graph: the graph server's tools only, its own prompt, starters, cookie and address."""
    return Profile(kb="provenance", base="/api/atlas/provenance/chat", starters=PROVENANCE_STARTERS,
                   system=provenance_prompt, atlas_tools=False, cookie="atlas_access_provenance",
                   elsewhere="Records, Review, Places and Sources work as usual.", cited=cited)


def is_out_of_credit(event: dict[str, Any]) -> bool:
    """An answer that ended because the model provider has no credit for this account."""
    if event.get("type") != "error":
        return False
    return event.get("code") == "no_credit" or (
        event.get("code") == "provider" and bool(NO_CREDIT.search(str(event.get("detail") or ""))))


def short(text: str, limit: int = LOG_PREFIX) -> str:
    """The start of a reader's text, for a log line."""
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[:limit] + "…"


def _span(seconds: float) -> str:
    if seconds < 90:
        return "a minute"
    if seconds < 5400:
        return f"{round(seconds / 60)} minutes"
    return f"{round(seconds / 3600)} hours"


def parse_ask(raw: bytes, cfg: ChatConfig) -> dict[str, Any]:
    """Validate a question against the configured limits. Too much of anything is an error, never cut."""
    try:
        body = json.loads(raw)
    except ValueError:
        raise Refused(422, "invalid", "The request is not valid JSON.") from None
    if not isinstance(body, dict):
        raise Refused(422, "invalid", "The request must be a JSON object.")
    question = body.get("question")
    if not isinstance(question, str) or not question.strip():
        raise Refused(422, "invalid", "The question is empty.")
    question = question.strip()
    if len(question) > cfg.max_question_chars:
        raise Refused(422, "invalid", f"The question is {len(question):,} characters long; the limit is "
                                      f"{cfg.max_question_chars:,}. Shorten it and ask again.")
    history = body.get("history") or []
    if not isinstance(history, list) or not all(
            isinstance(t, dict) and t.get("role") in ("user", "assistant") and isinstance(t.get("content"), str)
            for t in history):
        raise Refused(422, "invalid", "The conversation history must be a list of user and assistant turns with text.")
    if len(history) > cfg.max_history_turns:
        raise Refused(422, "invalid", f"The conversation history has {len(history)} turns; the limit is "
                                      f"{cfg.max_history_turns}. Start a new conversation.")
    chars = sum(len(t["content"]) for t in history)
    if chars > cfg.max_history_chars:
        raise Refused(422, "invalid", f"The conversation history is {chars:,} characters long; the limit is "
                                      f"{cfg.max_history_chars:,}. Start a new conversation.")
    view = body.get("view")
    if view is not None:
        if not isinstance(view, dict):
            raise Refused(422, "invalid", "The view context must be a JSON object.")
        size = len(json.dumps(view, ensure_ascii=False, separators=(",", ":")).encode())
        if size > cfg.max_view_bytes:
            raise Refused(422, "invalid", f"The view context is {size:,} bytes; the limit is {cfg.max_view_bytes:,}.")
    conversation = body.get("conversation")
    if not (isinstance(conversation, str) and re.match(r"^[A-Za-z0-9_-]{1,64}$", conversation)):
        conversation = uuid.uuid4().hex[:16]
    return {"question": question, "conversation": conversation, "view": view,
            "history": [{"role": t["role"], "content": t["content"]} for t in history]}


def _refusal(e: Refused) -> JSONResponse:
    detail: dict[str, Any] = {"code": e.code, "message": e.message}
    headers = {"Cache-Control": "no-store"}
    if e.retry_after_s is not None:
        detail["retry_after_s"] = e.retry_after_s
        headers["Retry-After"] = str(e.retry_after_s)
    return JSONResponse({"detail": detail}, status_code=e.status, headers=headers)


async def _body(request: Request, limit: int) -> bytes:
    """The request body, refused as soon as it passes ``limit`` bytes."""
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        # Also keeps other websites from posting here through a reader's browser.
        raise Refused(415, "invalid", "The request must be sent as application/json.")
    too_large = Refused(413, "too_large", "The request is larger than Ask accepts.")
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise too_large
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise too_large
        chunks.append(chunk)
    return b"".join(chunks)


async def _disconnected(request: Request) -> None:
    """Return when the client has closed the request."""
    while True:
        message = await request.receive()
        if message["type"] == "http.disconnect":
            return


def preload() -> None:
    """Import what an answer needs (the agent graph and the MCP client), ahead of the first one.

    Together they take about 1.7 s to import on the host. Atlas calls this
    once its own start-up is done, so neither the first page nor the first
    answer waits for it.
    """
    with contextlib.suppress(Exception):   # a missing package is reported by the first answer, as before
        from . import agent  # noqa: F401
        import mcp.client.streamable_http  # noqa: F401
        from mcp import ClientSession  # noqa: F401


class _AugmentedToolbox:
    """Wraps an MCP toolbox with built-in read-only Verso provenance research tools."""

    def __init__(self, inner: Any, extra: dict[str, tuple[dict[str, Any], Callable[[dict[str, Any]], Any]]]):
        self._inner = inner
        self._extra = extra
        self.instructions = getattr(inner, "instructions", "")
        self.specs = list(getattr(inner, "specs", [])) + [spec for spec, _fn in extra.values()]

    async def call(self, name: str, args: dict[str, Any]) -> tuple[str, bool]:
        if name in self._extra:
            _spec, fn = self._extra[name]
            try:
                res = fn(args)
                if asyncio.iscoroutine(res):
                    res = await res
                return res
            except Exception as exc:  # noqa: BLE001
                return f"tool call failed: {type(exc).__name__}: {exc}", True
        return await self._inner.call(name, args)

    async def aclose(self) -> None:
        if hasattr(self._inner, "aclose"):
            await self._inner.aclose()


def chat_router(reader: Callable[[], Any] | None = None, cfg: ChatConfig | None = None, *, model_factory=None,
                toolbox_factory=None, access: Access | None = None, limiter: RateLimiter | None = None,
                proxy: bool = False, profile: Profile | None = None,
                user_resolver: Callable[[Request], dict[str, Any] | None] | None = None,
                require_login: bool = False,
                extra_tools: dict[str, tuple[dict[str, Any], Callable[[dict[str, Any]], Any]]] | None = None) -> APIRouter:
    """``proxy``: the public front end names readers (Verso has its shared secret; see ``edge.py``)."""
    profile = profile or provenance_profile()
    base = profile.base
    cfg = cfg or ChatConfig.provenance_from_env()
    # Operators only: a reader the public front end named is not let in on that alone.
    proxy = proxy and not cfg.operators_only
    ledger = Ledger(cfg.ledger_path, day_cap_usd=cfg.day_cap_usd, answer_cap_usd=cfg.answer_cap_usd,
                    reader_cap_usd=cfg.reader_day_cap_usd)
    access = access or Access(cfg, proxy=proxy)
    limiter = limiter or RateLimiter([(cfg.rate_limit, cfg.rate_window_s), (cfg.rate_day_limit, 86400.0)])
    access_tries = RateLimiter([ACCESS_TRIES])
    gate = Gate(cfg.max_concurrent, cfg.max_queued)
    # What each conversation has read, so a follow-up does not repeat the lookups (memory.py).
    memory = Memory(ttl_s=cfg.memory_ttl_s) if cfg.memory_ttl_s > 0 else None
    router = APIRouter()
    cache: dict[str, Any] = {}
    closing: set[asyncio.Future] = set()
    max_body = 4 * (cfg.max_question_chars + cfg.max_history_chars) + 2 * cfg.max_view_bytes + 16384

    refused_to_start = access.startup_problem()
    if refused_to_start:
        log.error("ask: not started: %s", refused_to_start)

    def generation() -> str:
        return cfg.generation or ""

    def known() -> Any:
        return None

    def provider_http():
        """One connection pool to the model provider for the process, so answers reuse the connection."""
        http = cache.get("http")
        if http is None or http.is_closed:
            http = cache["http"] = provider_client()
        return http

    def make_model():
        if model_factory:
            return model_factory()
        if cfg.provider == "openai":
            return OpenAIModel(cfg.model_key(), model=cfg.model, reasoning_effort=cfg.reasoning_effort,
                               max_tokens=cfg.max_output_tokens, prices=cfg.token_prices, http=provider_http())
        return OpenRouterModel(cfg.model_key(), model=cfg.model, reasoning_effort=cfg.reasoning_effort,
                               max_tokens=cfg.max_output_tokens, http=provider_http())

    @contextlib.asynccontextmanager
    async def make_toolbox():
        ctx = toolbox_factory() if toolbox_factory else open_toolbox(
            cfg.mcp_url, cfg.mcp_token(), allow=cfg.mcp_tools, timeout_s=cfg.tool_timeout_s,
            generation=cfg.generation, lazy=cfg.mcp_lazy, forbid=cfg.forbidden_tools,
        )
        async with ctx as inner:
            if extra_tools:
                yield _AugmentedToolbox(inner, extra_tools)
            else:
                yield inner

    async def prices() -> Prices:
        """Worst-case prices for the model: the configured ones, else OpenRouter's list (kept for a few hours)."""
        if cfg.provider == "openai":
            # OpenAI publishes no price list to read: the configured list prices, at their dearest tier.
            return (cfg.token_prices or TokenPrices()).worst_case()
        given_in, given_out = cfg.price_input_usd_per_mtok, cfg.price_output_usd_per_mtok
        if given_in is not None and given_out is not None:
            return Prices(given_in / 1e6, given_out / 1e6)
        got = cache.get("prices")
        if not got or got[0] < time.monotonic() - PRICE_TTL_S:
            got = cache["prices"] = (time.monotonic(), await fetch_prices(cfg.model))
        listed: Prices = got[1]
        return Prices(listed.input_per_token if given_in is None else given_in / 1e6,
                      listed.output_per_token if given_out is None else given_out / 1e6, listed.per_call)

    def problem() -> str | None:
        """Why Ask cannot run here, for the service log; the reader is told only that it is off."""
        if access.startup_problem():
            return access.startup_problem()
        if not profile.atlas_tools and not cfg.generation:
            return "no published generation is named for this Ask"
        if model_factory:
            return None
        try:
            cfg.model_key()
        except ConfigError as e:
            return str(e)
        return None

    def unavailable() -> str | None:
        """Why Ask cannot answer just now although it is set up: the operator paused it
        (``ATLAS_ASK_PAUSED`` holds the reason readers see), or the model provider refused the last
        answer for lack of credit, within ``OUTAGE_RETRY_S``. Readers are told before they ask."""
        paused = os.environ.get(cfg.paused_var, "").strip()
        if paused:
            return paused
        outage = cache.get("outage")
        if outage and time.monotonic() - outage < OUTAGE_RETRY_S:
            return UNAVAILABLE
        return None
    def current_user(request: Request) -> dict[str, Any] | None:
        return user_resolver(request) if user_resolver is not None else None

    def reader_key(request: Request) -> str | None:
        u = current_user(request)
        if u is not None:
            return f"user:{u['id']}"
        signed_in = None if cfg.operators_only else reader_of(request)
        return signed_in.key if signed_in else None

    def through_front_end(request: Request) -> bool:
        """An operators-only Ask asked by a reader the public front end let in.

        The front end forwards every reader from this machine, so a loopback address proves nothing
        about them: only the access code does.
        """
        return cfg.operators_only and reader_of(request) is not None

    def who(request: Request) -> str:
        u = current_user(request)
        if require_login and u is None:
            raise Refused(401, "login_required", "Sign in with a free Verso account to use Ask.")
        if u is not None:
            return f"user:{u['id']}"
        if through_front_end(request):
            token = access.token()
            if not token:
                raise Refused(503, "disabled", "Ask is switched off on this server.")
            key = access._client(token, request.headers.get("authorization"), request.cookies.get(profile.cookie),
                                 request.client.host if request.client else "")
            if key is None:
                raise Refused(401, "access_required", "This server asks for an access code before it answers questions.")
            return key
        return access.client(authorization=request.headers.get("authorization"), cookie=request.cookies.get(profile.cookie),
                             address=request.client.host if request.client else None, reader=reader_key(request))

    @router.get(f"{base}/config")
    def chat_config(request: Request) -> dict[str, Any]:
        off = problem()
        u = current_user(request)
        signed_in = None if cfg.operators_only else reader_of(request)
        try:
            state = access.state(authorization=request.headers.get("authorization"), cookie=request.cookies.get(profile.cookie),
                                 reader=signed_in.key if signed_in else None)
        except ConfigError:
            state = "open"  # reported as not configured below
        if off is None and through_front_end(request) and state == "open":
            # No access code is set, so nothing tells an operator from any other reader of the front end.
            off = "operators only, and no access code is set"
        rkey = f"user:{u['id']}" if u is not None else (signed_in.key if signed_in else None)
        return {"generation": generation(), "enabled": off is None,
                "reason": "Ask is not configured on this server." if off else None,
                "access": "login_required" if (require_login and u is None) else state,
                "auth_required": require_login,
                "authenticated": u is not None,
                # Set up, but not answering for now (no model credit, or paused): said before anyone asks.
                "available": off is None and unavailable() is None, "unavailable_reason": None if off else unavailable(),
                # The reader the front end named (their network address), or None (the SSH tunnel, or no proxy).
                "reader": {"name": u["display_name"]} if u is not None else ({"name": signed_in.name} if signed_in else None),
                "model": cfg.model, "reasoning_effort": cfg.reasoning_effort, "strategy": cfg.strategy,
                "starters": profile.starters, "kb": profile.kb, "operators_only": cfg.operators_only,
                "limits": {"tool_calls": cfg.max_calls, "answer_seconds": cfg.answer_timeout_s,
                           "question_chars": cfg.max_question_chars, "history_turns": cfg.max_history_turns,
                           "history_chars": cfg.max_history_chars, "view_bytes": cfg.max_view_bytes,
                           "questions": cfg.rate_limit, "questions_window_seconds": cfg.rate_window_s,
                           "questions_per_day": cfg.rate_day_limit},
                "budget": ledger.status(rkey)}

    @router.post(f"{base}/access")
    async def unlock(request: Request) -> Response:
        """Trade the access token for a session cookie, so the browser need not keep the token."""
        address = request.client.host if request.client else ""
        try:
            if problem():
                raise Refused(503, "disabled", "Ask is not configured on this server.")
            if not access.token():
                raise Refused(400, "invalid", "This server does not use an access code.")
            raw = await _body(request, 4096)
            # A reader of the front end is counted on their own, so their tries cannot lock out this machine.
            named = reader_of(request)
            waited = access_tries.hit(f"reader:{named.key}" if named else f"ip:{address}")
            if waited:
                log.warning("ask: access code tries limited client=%s", _tag(f"ip:{address}"))
                raise Refused(429, "rate_limited", f"Too many tries. Try again in {_span(waited[2])}.",
                              retry_after_s=max(1, round(waited[2])))
            try:
                code = json.loads(raw).get("code")
            except (ValueError, AttributeError):
                code = None
            if not isinstance(code, str) or not access.matches(code.strip()):
                log.warning("ask: wrong access code client=%s", _tag(f"ip:{address}"))
                raise Refused(401, "access_denied", "That access code is not right.")
        except Refused as e:
            return _refusal(e)
        value, ttl = access.new_session()
        response = Response(status_code=204, headers={"Cache-Control": "no-store"})
        response.set_cookie(profile.cookie, value, max_age=ttl, httponly=True, samesite="strict",
                            secure=request.url.scheme == "https", path=base)
        return response

    @router.post(base)
    async def ask(request: Request) -> Response:
        client = ""
        try:
            if problem():
                raise Refused(503, "disabled", "Ask is not configured on this server.")
            why = unavailable()
            if why:
                raise Refused(503, "unavailable", f"{why} {profile.elsewhere}")
            client = who(request)
            spend = ledger.for_reader(reader_key(request))
            req = parse_ask(await _body(request, max_body), cfg)
            limited = limiter.hit(client)
            if limited:
                limit, window, wait = limited
                raise Refused(429, "rate_limited",
                              f"You have asked {limit} questions in the last {_span(window)}, which is the limit. "
                              f"You can ask again in {_span(wait)}.", retry_after_s=max(1, round(wait)))
            if gate.full:
                raise Refused(429, "queue_full", QUEUE_FULL, retry_after_s=60)
        except Refused as e:
            log.info("ask: refused code=%s client=%s", e.code, _tag(client) if client else "-")
            return _refusal(e)

        conversation = req["conversation"]
        tag = _tag(client)
        log.info("ask: accepted client=%s conversation=%s question=%r", tag, conversation, short(req["question"]))

        async def work(out: asyncio.Queue) -> None:
            """Run the answer in one task, so cancelling it stops everything the answer is doing."""
            from . import agent     # the agent graph (LangGraph): 0.6 s to import, so not at start-up
            last: dict[str, Any] = {}
            try:
                async with gate.slot(on_wait=lambda ahead: out.put_nowait({"type": "queued", "position": ahead})):
                    try:
                        rates = await prices()
                    except ProviderError as e:
                        last = {"type": "error", "code": "provider", "detail": str(e)[:300],
                                "message": "Ask could not read the model's price, so it did not start. Try again shortly."}
                        out.put_nowait(last)
                        return
                    model = make_model()
                    try:
                        async for ev in agent.answer(req["question"], history=req["history"], view=req["view"],
                                                     conversation=conversation, model=model,
                                                     toolbox_factory=make_toolbox, ledger=spend, cfg=cfg,
                                                     known=known(), generation=generation(), prices=rates,
                                                     memory=memory, memory_key=f"{client}|{conversation}",
                                                     system=profile.system, view_tools=profile.atlas_tools):
                            if is_out_of_credit(ev):
                                # Said plainly, and remembered so the next reader is told before asking.
                                cache["outage"] = time.monotonic()
                                log.warning("ask: the model provider has no credit: %s", ev.get("detail"))
                                # The provider's own words (its account page, its wording) stay in the log.
                                ev = {**{k: v for k, v in ev.items() if k != "detail"}, "code": "unavailable", "message": f"{UNAVAILABLE} {profile.elsewhere}"}
                            elif ev["type"] == "done":
                                cache.pop("outage", None)
                            if ev["type"] in ("done", "error"):
                                last = ev
                            out.put_nowait(ev)
                    finally:
                        close = getattr(model, "aclose", None)
                        if close:
                            with contextlib.suppress(Exception):
                                await close()
            except QueueFull:
                last = {"type": "error", "code": "queue_full", "message": QUEUE_FULL}
                out.put_nowait(last)
            except asyncio.CancelledError:
                last = {"type": "cancelled"}
                raise
            except Exception as e:  # noqa: BLE001 - the reader gets an error event, the log gets the type
                last = {"type": "error", "code": "internal", "message": "Ask failed.", "detail": type(e).__name__}
                out.put_nowait(last)
            finally:
                log.info("ask: finished client=%s conversation=%s outcome=%s cost=%s calls=%s ms=%s", tag, conversation,
                         last.get("code") or last.get("type") or "none", last.get("cost"), last.get("calls"),
                         last.get("ms"))
                out.put_nowait(None)

        async def events():
            out: asyncio.Queue = asyncio.Queue()
            worker = asyncio.create_task(work(out))
            gone = asyncio.create_task(_disconnected(request))
            get: asyncio.Future | None = None
            try:
                while True:
                    get = asyncio.ensure_future(out.get())
                    await asyncio.wait({get, gone}, return_when=asyncio.FIRST_COMPLETED)
                    if not get.done():  # the reader left: stop the answer now, not at its next event
                        return
                    ev = get.result()
                    if ev is None:
                        return
                    yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
            finally:
                # Cancel once and do not wait here: the server may be cancelling this generator too, and a
                # second cancellation would cut short the answer's own clean-up (stopping the model call,
                # reconciling its reservation). The tasks finish on their own; ``closing`` keeps them alive.
                for task in (worker, gone, get):
                    if task is not None and not task.done():
                        closing.add(task)
                        task.add_done_callback(closing.discard)
                        task.cancel()

        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    def admitted(request: Request) -> JSONResponse | None:
        """A refusal for a client that may not ask here, or ``None``."""
        try:
            if problem():
                raise Refused(503, "disabled", "Ask is not configured on this server.")
            who(request)
        except Refused as e:
            return _refusal(e)
        return None

    @router.get(f"{base}/answers/{{answer_id}}")
    def answer_spend(answer_id: str, request: Request) -> Response:
        """What one answer cost, call by call, as the ledger holds it."""
        refused = admitted(request)
        if refused:
            return refused
        if not re.fullmatch(r"[0-9a-f]{16}", answer_id):
            return _refusal(Refused(404, "not_found", "No answer has that id."))
        calls = ledger.calls_of(answer_id)
        if not calls:
            return _refusal(Refused(404, "not_found", "The ledger holds no model call for that answer."))
        return JSONResponse({"answer": answer_id, "calls": calls, "cost": round(sum(c["cost"] for c in calls), 6),
                             "tokens_in": sum(c["tokens_in"] or 0 for c in calls),
                             "tokens_out": sum(c["tokens_out"] or 0 for c in calls)},
                            headers={"Cache-Control": "no-store"})

    if profile.cited is not None:
        cited = profile.cited

        @router.get(f"{base}/cited")
        def cited_records(request: Request, id: list[str] = Query(default=[])) -> Response:  # noqa: A002
            """The page of each cited record the public records hold. An id they do not hold gets no page."""
            refused = admitted(request)
            if refused:
                return refused
            wanted = list(dict.fromkeys(i.strip() for i in id if i.strip()))[:MAX_CITED]
            found = cited(wanted)
            if found is None:    # not knowing is not the same as not holding
                return _refusal(Refused(503, "unavailable", "The public records cannot be read on this server just now."))
            return JSONResponse({"records": found, "asked": wanted}, headers={"Cache-Control": "no-store"})

    return router


def _tag(client: str) -> str:
    """A short, stable stand-in for a client in the log: not the address, not the session."""
    return hashlib.sha256(client.encode()).hexdigest()[:8]
