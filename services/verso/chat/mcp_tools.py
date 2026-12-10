"""The OKG MCP tools, reached over streamable HTTP with the official ``mcp`` SDK.

One MCP session per answer, opened when the answer first reads the graph
server: the tool list and the server's instructions are kept from the last
session, so an answer that needs only Atlas's own tools never opens one. Tool
replies are passed to the model as text, cut at a byte cap with a note (as the
evaluated harness does), and every MCP error comes back as a tool result
rather than an exception.

A session can end under an answer: the server forgets it after a read is
abandoned at the time limit, or restarts (issue 81). Reads are pinned to the
generation by argument, so a new session reads the same graph. After a read
times out the session is retired and the next read opens a new one; a read that
fails for any other transport reason is repeated once on a new session.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator, Callable
from typing import Any, Protocol

import httpx

log = logging.getLogger("uvicorn.error")

#: The tool list and instructions of each graph server, from the last session opened to it.
_KNOWN: dict[tuple[str, tuple[str, ...]], tuple[list[Any], str]] = {}


#: How a read says that the graph server could not be reached at all (``agent.answer`` ends the answer on it).
UNREACHABLE = "tool call failed: the graph server could not be reached"


class McpUnavailable(RuntimeError):
    """The MCP server could not be reached or initialised."""


class Toolbox(Protocol):
    instructions: str
    specs: list[dict[str, Any]]

    async def call(self, name: str, args: dict[str, Any]) -> tuple[str, bool]: ...


def tool_spec(tool: Any) -> dict[str, Any]:
    schema = getattr(tool, "inputSchema", None) or getattr(tool, "input_schema", None)
    return {"type": "function", "function": {
        "name": tool.name, "description": tool.description or "",
        "parameters": schema or {"type": "object", "properties": {}}}}


def result_text(result: Any) -> str:
    parts = []
    for block in result.content or []:
        if getattr(block, "type", None) == "text":
            parts.append(block.text)
        else:
            parts.append(json.dumps(block.model_dump(mode="json"), ensure_ascii=False))
    structured = getattr(result, "structuredContent", None)
    if structured is None:
        structured = getattr(result, "structured_content", None)
    if not parts and structured is not None:
        parts.append(json.dumps(structured, ensure_ascii=False))
    return "\n".join(parts)


def cap_reply(text: str, cap: int) -> str:
    """Cut a tool reply to at most ``cap`` bytes of UTF-8 and say so; 0 cuts nothing."""
    raw = text.encode("utf-8")
    if cap <= 0 or len(raw) <= cap:
        return text
    head = raw[:cap].decode("utf-8", errors="ignore")
    return head + (f"\n\n[tool reply cut: showed the first {len(head.encode()):,} of {len(raw):,} bytes. "
                   "Ask a narrower question (fewer items, a filter, or a smaller page) to see the rest.]")


class _Link:
    """One MCP session, held open by a task of its own.

    The SDK's transport is a task group that must be entered and left by the
    same task, while reads run in tasks the agent starts and ends. So the
    session lives in ``_hold`` and is closed by setting an event.
    """

    def __init__(self, url: str, token: str | None, timeout_s: float):
        self._url, self._token, self._timeout = url, token, timeout_s
        self._stop = asyncio.Event()
        self._ready: asyncio.Future = asyncio.get_running_loop().create_future()
        self._task = asyncio.create_task(self._hold())
        self.session: Any = None
        self.tools: list[Any] = []
        self.instructions = ""
        self.inflight = 0
        self.stale = False

    async def _hold(self) -> None:
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client

        headers = {"Authorization": f"Bearer {self._token}"} if self._token else {}
        try:
            async with contextlib.AsyncExitStack() as stack:
                http = await stack.enter_async_context(
                    httpx.AsyncClient(headers=headers, timeout=httpx.Timeout(self._timeout + 30, connect=10.0)))
                streams = await stack.enter_async_context(streamable_http_client(self._url, http_client=http))
                read, write = streams[0], streams[1]
                session = await stack.enter_async_context(ClientSession(read, write))
                init = await asyncio.wait_for(session.initialize(), 30)
                tools = (await asyncio.wait_for(session.list_tools(), 30)).tools
                self.session, self.tools, self.instructions = session, tools, init.instructions or ""
                self._ready.set_result(None)
                await self._stop.wait()
        except BaseException as e:  # noqa: BLE001 - reported to whoever waits for the session
            if not self._ready.done():
                self._ready.set_exception(McpUnavailable(f"{type(e).__name__}: {e}"))
                self._ready.exception()   # read, so an unawaited failure is not logged as lost
            if isinstance(e, asyncio.CancelledError):
                raise

    async def ready(self) -> None:
        await asyncio.shield(self._ready)

    async def close(self) -> None:
        self._stop.set()
        if self._task.done():
            return
        try:
            await asyncio.wait_for(asyncio.shield(self._task), 5)
        except (TimeoutError, asyncio.CancelledError, Exception):  # noqa: BLE001 - closing must not fail an answer
            self._task.cancel()


class McpToolbox:
    """The graph server's tools. ``connect`` opens a session; without one the first read does."""

    def __init__(self, tools: list[Any], instructions: str, *, timeout_s: float, generation: str | None,
                 session: Any = None, connect: Callable[[], Any] | None = None, forbid: tuple[str, ...] = ()):
        self.instructions = instructions
        self.specs = [tool_spec(t) for t in tools]
        self._names = {t.name for t in tools}
        self._timeout = timeout_s
        self._generation = generation
        self._connect = connect
        self._forbid = frozenset(forbid)
        self._link: Any = None
        self._fixed = session          # a session given by the caller (tests): never reopened
        self._lock = asyncio.Lock()
        self._retired: list[Any] = []
        #: Sessions opened, and reads repeated on a new session, for the service log and the tests.
        self.sessions_opened = 0
        self.reads_repeated = 0

    async def _acquire(self) -> Any:
        """A live session to read on, opened now when there is none or the last one was retired."""
        async with self._lock:
            link = self._link
            if link is None or link.stale:
                if self._connect is None:
                    raise McpUnavailable("the graph session ended and cannot be reopened")
                if link is not None:
                    self._retire(link)
                link = self._connect()
                try:
                    await link.ready()
                except BaseException:
                    await link.close()
                    raise
                if self._forbid and self._forbid & {t.name for t in link.tools}:
                    # The server was restarted with a wider tool list since this one was kept: stop reading.
                    await link.close()
                    raise McpUnavailable("the MCP server now offers a tool this Ask must not be served")
                self._link = link
                self.sessions_opened += 1
            link.inflight += 1
            return link

    def _retire(self, link: Any) -> None:
        link.stale = True
        if self._link is link:
            self._link = None
        if link not in self._retired:
            self._retired.append(link)

    async def _release(self, link: Any) -> None:
        link.inflight -= 1
        if link.stale and link.inflight <= 0 and link in self._retired:
            self._retired.remove(link)
            await link.close()

    async def aclose(self) -> None:
        links = [*self._retired, *([self._link] if self._link is not None else [])]
        self._retired, self._link = [], None
        for link in links:
            await link.close()

    async def call(self, name: str, args: dict[str, Any]) -> tuple[str, bool]:
        if name not in self._names:
            return f"unknown tool: {name}", True
        # Every read is of the pinned generation, whatever the model asked for (a continuation carries its own).
        if self._generation and "next" not in args and "continuation_token" not in args:
            args = {**args, "generation_id": self._generation}
        if self._fixed is not None:
            try:
                res = await asyncio.wait_for(self._fixed.call_tool(name, args), self._timeout)
            except TimeoutError:
                return f"tool call timed out after {self._timeout:g} s", True
            except Exception as e:  # noqa: BLE001 - a transport or protocol failure is a tool result
                return f"tool call failed: {type(e).__name__}: {e}", True
            return result_text(res), bool(getattr(res, "isError", getattr(res, "is_error", False)))
        failure = ""
        for attempt in (1, 2):
            try:
                link = await self._acquire()
            except McpUnavailable as e:
                return f"{UNREACHABLE} ({str(e)[:200]})", True
            try:
                res = await asyncio.wait_for(link.session.call_tool(name, args), self._timeout)
            except TimeoutError:
                # The server may forget a session whose read was abandoned: the next read opens a new one.
                self._retire(link)
                return f"tool call timed out after {self._timeout:g} s", True
            except Exception as e:  # noqa: BLE001 - the session ended or the transport failed
                self._retire(link)
                failure = f"{type(e).__name__}: {e}"
                if attempt == 1:
                    self.reads_repeated += 1
                    log.info("ask: a graph read failed (%s); repeating it once on a new session", failure[:120])
                    continue
                return f"tool call failed: {failure}", True
            finally:
                await self._release(link)
            return result_text(res), bool(getattr(res, "isError", getattr(res, "is_error", False)))
        return f"tool call failed: {failure}", True


@contextlib.asynccontextmanager
async def open_toolbox(url: str, token: str | None, *, allow: tuple[str, ...], timeout_s: float,
                       generation: str | None, lazy: bool = True,
                       forbid: tuple[str, ...] = ()) -> AsyncIterator[McpToolbox]:
    """The graph server's tools for one answer.

    With ``lazy`` and a tool list kept from an earlier session, nothing is
    opened until the answer reads the graph server. Otherwise a session is
    opened now, and ``McpUnavailable`` says why it could not be.
    """
    key = (url, tuple(allow))

    def connect() -> _Link:
        return _Link(url, token, timeout_s)

    known = _KNOWN.get(key) if lazy else None
    first: _Link | None = None
    if known is None:
        first = connect()
        try:
            await first.ready()
        except BaseException:
            await first.close()
            raise
        banned = sorted(t.name for t in first.tools if t.name in forbid)
        if banned:
            # Not hidden here and used anyway: a server that offers it can be asked for it by anyone with the token.
            await first.close()
            raise McpUnavailable(f"the MCP server offers {banned}, which this Ask must not be served; "
                                 "start it with a tool list that leaves them out")
        offered = [t for t in first.tools if t.name in allow]
        if not offered:
            await first.close()
            raise McpUnavailable(f"the MCP server offers none of the allowed tools {list(allow)}")
        known = _KNOWN[key] = (offered, first.instructions)
    box = McpToolbox(known[0], known[1], timeout_s=timeout_s, generation=generation, connect=connect, forbid=forbid)
    if first is not None:
        box._link, box.sessions_opened = first, 1
    try:
        yield box
    finally:
        await box.aclose()


def forget_known() -> None:
    """Drop the kept tool lists (tests, or after the graph server was replaced)."""
    _KNOWN.clear()
