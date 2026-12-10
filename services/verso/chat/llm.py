"""Streaming chat clients with spend accounting: OpenRouter, and OpenAI's own API.

Adapted from the evaluated harness (okg-deployments ``eval/golden-bench/llm.py``):
reasoning effort as ``reasoning: {effort}``, ``usage: {include: true}`` so each
response reports its cost, retries on 408/429/5xx and on a failed connection
(never once the request has gone out), and a response without a cost raises ``SpendUnknown``. The key is
passed in by the caller and never logged.

Each call is given its own output-token limit by the caller, sized from the
budget that is left (see ``ledger.py``); the reasoning effort steps down when
that limit is small, so the call still has room to write an answer.

``OpenAIModel`` speaks OpenAI's Chat Completions dialect for the Art provenance
Ask. OpenAI reports tokens and no cost, so the cost of a call is worked out
here from list prices (``TokenPrices``) and put in ``usage["cost"]``, where the
agent reads it. An account with no credit answers HTTP 429 with a billing
code; that is ``NoCredit``, raised at once and never retried.
"""
from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

URL = "https://openrouter.ai/api/v1/chat/completions"
MODELS_URL = "https://openrouter.ai/api/v1/models"
RETRY_STATUS = frozenset({408, 429, 500, 502, 503, 504})

#: Reasoning efforts from least to most, and the output-token limit each needs.
EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max")
EFFORT_NEEDS = {"medium": 6000, "high": 12000, "xhigh": 24000, "max": 24000}


class ProviderError(RuntimeError):
    """The model provider refused or failed the call.

    ``started`` is true when the provider had begun to answer, so the call may
    have cost money although no cost was reported.
    """

    def __init__(self, message: str, *, started: bool = False):
        super().__init__(message)
        self.started = started


@dataclass(frozen=True)
class Prices:
    """Worst-case prices of one model, in US dollars."""
    input_per_token: float
    output_per_token: float
    per_call: float = 0.0

    def prompt_usd(self, messages: list[dict], tools: list[dict]) -> float:
        """The most this prompt can cost."""
        return self.per_call + prompt_token_bound(messages, tools) * self.input_per_token


def prompt_token_bound(messages: list[dict], tools: list[dict]) -> int:
    """An upper bound on the prompt's tokens, without a tokenizer.

    A token is at least one byte of text, so the request's UTF-8 size bounds
    its token count; a few tokens per message cover the provider's framing.
    The bound is loose (English text runs near four bytes a token), which
    errs toward reserving too much.
    """
    size = len(json.dumps(messages, ensure_ascii=False).encode())
    if tools:
        size += len(json.dumps(tools, ensure_ascii=False).encode())
    return size + 16 * len(messages) + 64


def worst_case_prices(pricing: dict[str, Any]) -> Prices:
    """The highest rates in an OpenRouter ``pricing`` object, across its tiers.

    A prompt token is charged at most the dearer of the plain and the
    cache-write rate; tiers for long prompts (``overrides``) can raise both.
    """
    tiers = [pricing, *(pricing.get("overrides") or [])]

    def top(*keys: str) -> float:
        return max(float(t[k]) for t in tiers for k in keys if t.get(k) not in (None, ""))

    return Prices(input_per_token=top("prompt", "input_cache_write"), output_per_token=top("completion"),
                  per_call=float(pricing.get("request") or 0.0))


async def fetch_prices(model: str, http: httpx.AsyncClient | None = None) -> Prices:
    """Read a model's prices from OpenRouter's public model list (no key needed)."""
    client = http or httpx.AsyncClient(timeout=httpx.Timeout(20.0))
    try:
        r = await client.get(MODELS_URL)
        if r.status_code != 200:
            raise ProviderError(f"the model price list answered HTTP {r.status_code}")
        for row in r.json().get("data") or []:
            if row.get("id") == model:
                return worst_case_prices(row.get("pricing") or {})
        raise ProviderError(f"the model price list has no entry for {model}")
    except (httpx.TransportError, ValueError, KeyError, TypeError) as e:
        raise ProviderError(f"the model price list could not be read ({type(e).__name__})") from e
    finally:
        if http is None:
            await client.aclose()


class NoCredit(ProviderError):
    """The provider refused the call because the account has no credit or is over a spend limit it set.

    Asking again cannot change it, so the call is not retried; it was never run, so it cost nothing.
    """


@dataclass(frozen=True)
class TokenPrices:
    """List prices of one model in US dollars per million tokens, for working out what a call cost.

    A prompt longer than ``long_over`` tokens is charged the ``long_*`` rates for the whole request.
    The defaults are OpenAI's list prices for ``gpt-6-luna`` (Standard tier), read on 2026-11-11 from
    https://developers.openai.com/api/docs/pricing and https://developers.openai.com/api/docs/models/gpt-6-luna:
    input $0.10, cached input $0.01, cache write (30 minutes) $0.125, output $0.50; above 272,000 input
    tokens "2x input and cache rates and 1.5x output for the full request". Reasoning tokens are billed
    as output tokens and are already counted in ``completion_tokens``.
    """
    input: float = 0.10
    cached_input: float = 0.01
    cache_write: float = 0.125
    output: float = 0.50
    long_over: int = 272_000
    long_input: float = 0.20
    long_cached_input: float = 0.02
    long_cache_write: float = 0.25
    long_output: float = 0.75

    def cost(self, usage: dict[str, Any]) -> float | None:
        """What the call cost, from the tokens the provider reported; ``None`` when it reported none.

        Cached prompt tokens are charged the cached rate, tokens written to the cache (when the
        provider counts them) the write rate, the rest of the prompt the input rate.
        """
        prompt, completion = usage.get("prompt_tokens"), usage.get("completion_tokens")
        if not _count(prompt) or not _count(completion, zero=True):
            return None
        details = usage.get("prompt_tokens_details") or {}
        cached = details.get("cached_tokens") if _count(details.get("cached_tokens"), zero=True) else 0
        written = details.get("cache_write_tokens") if _count(details.get("cache_write_tokens"), zero=True) else 0
        cached, written = min(cached, prompt), min(written, max(prompt - cached, 0))
        long = prompt > self.long_over
        rate_in, rate_cached, rate_write, rate_out = (
            (self.long_input, self.long_cached_input, self.long_cache_write, self.long_output) if long
            else (self.input, self.cached_input, self.cache_write, self.output))
        return ((prompt - cached - written) * rate_in + cached * rate_cached + written * rate_write
                + completion * rate_out) / 1e6

    def worst_case(self) -> Prices:
        """The dearest rate a prompt token and an output token can be charged, for sizing a reservation."""
        return Prices(max(self.input, self.cache_write, self.long_input, self.long_cache_write) / 1e6,
                      max(self.output, self.long_output) / 1e6)


def _count(value: Any, *, zero: bool = False) -> bool:
    """A token count: a whole number, above zero unless ``zero`` allows it."""
    return isinstance(value, int) and not isinstance(value, bool) and (value >= 0 if zero else value > 0)


@dataclass
class Turn:
    """One finished model call: the assistant message to send back, and its usage."""
    content: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    reasoning_details: list[dict[str, Any]] = field(default_factory=list)
    finish_reason: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)

    def message(self) -> dict[str, Any]:
        msg: dict[str, Any] = {"role": "assistant", "content": self.content}
        if self.tool_calls:
            msg["tool_calls"] = self.tool_calls
        if self.reasoning_details:
            msg["reasoning_details"] = self.reasoning_details
        return msg


class ChatModel(Protocol):
    """What the agent needs from a model: stream one turn, yielding text deltas, then the Turn."""
    model: str

    def stream(self, messages: list[dict], tools: list[dict], *, max_tokens: int,
               tool_choice: str = "auto") -> AsyncIterator[str | Turn]: ...


def _merge_reasoning(acc: dict[tuple, dict], items: list[dict]) -> None:
    for item in items or []:
        key = (item.get("index", len(acc)), item.get("type"))
        if key not in acc:
            acc[key] = dict(item)
            continue
        cur = acc[key]
        for k in ("text", "summary", "data", "signature"):
            if isinstance(item.get(k), str):
                cur[k] = (cur.get(k) or "") + item[k]


def provider_client() -> httpx.AsyncClient:
    """An HTTP client for the model provider that keeps its connection between calls.

    httpx drops an idle connection after 5 s by default, so every answer began
    with a new TCP and TLS handshake to the provider (110 to 120 ms from the
    host, against 55 ms on a kept connection). Kept for two minutes, the
    connection made for one answer serves the next.
    """
    return httpx.AsyncClient(timeout=httpx.Timeout(900.0, connect=20.0),
                             limits=httpx.Limits(max_keepalive_connections=8, keepalive_expiry=120.0))


class OpenRouterModel:
    url = URL

    def __init__(self, key: str, *, model: str, reasoning_effort: str | None, max_tokens: int,
                 http: httpx.AsyncClient | None = None, title: str = "Almagest Atlas Ask"):
        self.model = model
        self.reasoning_effort = reasoning_effort
        self.max_tokens = max_tokens
        self._headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "X-Title": title}
        self._owns_http = http is None
        self._http = http or provider_client()

    async def aclose(self) -> None:
        """Close the connection pool, unless the caller lent a shared one."""
        if self._owns_http:
            await self._http.aclose()

    def with_effort(self, effort: str | None) -> "OpenRouterModel":
        """The same model and connection at another reasoning effort (see ``routing.py``)."""
        if effort == self.reasoning_effort:
            return self
        other = OpenRouterModel.__new__(OpenRouterModel)
        other.__dict__.update(self.__dict__)
        other.reasoning_effort = effort
        other._owns_http = False
        return other

    def _body(self, messages: list[dict], tools: list[dict], max_tokens: int,
              tool_choice: str = "auto") -> dict[str, Any]:
        limit = min(self.max_tokens, max_tokens)
        # ``max_tokens`` bounds reasoning and answer together. Only providers that honour it may serve the call.
        body: dict[str, Any] = {"model": self.model, "messages": messages, "max_tokens": limit,
                                "usage": {"include": True}, "stream": True,
                                "provider": {"require_parameters": True}}
        effort = effort_for(self.reasoning_effort, limit)
        if effort:
            body["reasoning"] = {"effort": effort}
        if tools:
            body["tools"] = tools
            body["tool_choice"] = tool_choice
        return body

    async def stream(self, messages: list[dict], tools: list[dict], *, max_tokens: int,
                     tool_choice: str = "auto") -> AsyncIterator[str | Turn]:
        """``tool_choice`` "none" makes this turn an answer: the model may not ask for another read."""
        body = self._body(messages, tools, max_tokens, tool_choice)
        last = ""
        for attempt in range(3):
            try:
                async with self._http.stream("POST", self.url, headers=self._headers, json=body) as r:
                    if r.status_code != 200:
                        text = (await r.aread()).decode("utf-8", "replace")[:2000]
                        last = f"HTTP {r.status_code}: {_provider_message(text)}"
                        self._refuse(r.status_code, text, last)
                        if r.status_code in RETRY_STATUS:
                            await asyncio.sleep(2 * (attempt + 1))
                            continue
                        raise ProviderError(last)
                    turn = Turn()
                    calls: dict[int, dict[str, Any]] = {}
                    reasoning: dict[tuple, dict] = {}
                    async for line in r.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        chunk = json.loads(data)
                        if "error" in chunk:
                            self._refuse_in_stream(chunk["error"])
                            raise ProviderError(_provider_message(json.dumps(chunk["error"])), started=True)
                        if chunk.get("usage"):
                            turn.usage = chunk["usage"]
                        for choice in chunk.get("choices") or []:
                            delta = choice.get("delta") or {}
                            if delta.get("content"):
                                turn.content += delta["content"]
                                yield delta["content"]
                            _merge_reasoning(reasoning, delta.get("reasoning_details") or [])
                            for tc in delta.get("tool_calls") or []:
                                slot = calls.setdefault(tc.get("index", 0), {"id": "", "type": "function",
                                                                            "function": {"name": "", "arguments": ""}})
                                if tc.get("id"):
                                    slot["id"] = tc["id"]
                                fn = tc.get("function") or {}
                                slot["function"]["name"] += fn.get("name") or ""
                                slot["function"]["arguments"] += fn.get("arguments") or ""
                            if choice.get("finish_reason"):
                                turn.finish_reason = choice["finish_reason"]
                    turn.tool_calls = [calls[i] for i in sorted(calls)]
                    turn.reasoning_details = list(reasoning.values())
                    self._finish(turn)
                    yield turn
                    return
            except (httpx.ConnectError, httpx.ConnectTimeout) as e:  # nothing was sent: safe to try again
                last = f"transport: {type(e).__name__}"
                await asyncio.sleep(2 * (attempt + 1))
            except httpx.TransportError as e:
                # The request went out, so the provider may have worked on it. A second attempt could be
                # charged twice against one reservation: stop, and let the caller count this call in full.
                raise ProviderError(f"the connection to the model dropped: {type(e).__name__}", started=True) from e
        raise ProviderError(f"the model provider did not answer after retries ({last})")


    def _refuse(self, status: int, text: str, summary: str) -> None:
        """Raise for a refusal that must not be retried; return to let the usual rules decide."""

    def _refuse_in_stream(self, error: Any) -> None:
        """Raise for an error sent inside the stream that has a meaning of its own; return otherwise."""

    def _finish(self, turn: Turn) -> None:
        """Complete a turn's usage before it is handed back (OpenRouter reports the cost itself)."""


#: OpenAI's Chat Completions endpoint.
OPENAI_URL = "https://api.openai.com/v1/chat/completions"
#: Billing refusals (HTTP 429): ``error.type`` or ``error.code`` as OpenAI's error guide names them
#: (https://developers.openai.com/api/docs/guides/error-codes, read 2026-11-11). "Retrying billing,
#: spend, or quota errors won't restore API access."
OPENAI_NO_CREDIT = frozenset({"insufficient_quota", "credit_balance_exhausted", "organization_spend_limit_exceeded",
                              "project_spend_limit_exceeded", "organization_usage_limit_exceeded"})
#: Reasoning efforts ``gpt-6-luna`` accepts (its model page; ``minimal`` is not among them).
OPENAI_EFFORTS = ("none", "low", "medium", "high", "xhigh", "max")


class OpenAIModel(OpenRouterModel):
    """OpenAI's Chat Completions API: ``reasoning_effort``, ``max_completion_tokens``, usage in the stream's last chunk.

    The cost of each call is computed from ``prices`` and the reported tokens. A response without
    token counts leaves no cost, and the agent then charges the call its whole reservation.

    ``gpt-6-luna`` runs tools in Chat Completions only at reasoning effort ``none`` (its model page:
    "Chat Completions supports function calling only with reasoning_effort set to none"), so a call
    that offers tools is sent at ``none`` whatever effort is configured.
    """
    url = OPENAI_URL

    def __init__(self, key: str, *, model: str, reasoning_effort: str | None, max_tokens: int,
                 prices: TokenPrices | None = None, http: httpx.AsyncClient | None = None,
                 tools_need_no_reasoning: bool = True):
        super().__init__(key, model=model, reasoning_effort=reasoning_effort, max_tokens=max_tokens, http=http)
        self._headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        self.prices = prices or TokenPrices()
        self.tools_need_no_reasoning = tools_need_no_reasoning

    def with_effort(self, effort: str | None) -> "OpenAIModel":
        if effort == self.reasoning_effort:
            return self
        other = OpenAIModel.__new__(OpenAIModel)
        other.__dict__.update(self.__dict__)
        other.reasoning_effort = effort
        other._owns_http = False
        return other

    def _body(self, messages: list[dict], tools: list[dict], max_tokens: int,
              tool_choice: str = "auto") -> dict[str, Any]:
        limit = min(self.max_tokens, max_tokens)
        # ``max_completion_tokens`` bounds reasoning and answer together, which is what the reservation paid for.
        body: dict[str, Any] = {"model": self.model, "messages": [_plain(m) for m in messages],
                                "max_completion_tokens": limit, "stream": True,
                                "stream_options": {"include_usage": True}}
        effort = self.reasoning_effort
        supports_reasoning = self.model.startswith(("gpt-5", "gpt-6", "o1", "o3", "o4"))
        if tools and self.tools_need_no_reasoning and (effort is not None or supports_reasoning):
            effort = "none"
        elif effort in EFFORTS:
            effort = effort_for(effort, limit)
            effort = "low" if effort == "minimal" else effort
        if effort and (supports_reasoning or self.reasoning_effort is not None):
            body["reasoning_effort"] = effort
        if tools:
            body["tools"] = tools
            body["tool_choice"] = tool_choice
        return body

    def _refuse(self, status: int, text: str, summary: str) -> None:
        if status != 429:
            return
        try:
            err = json.loads(text).get("error") or {}
        except (ValueError, AttributeError):
            return
        if isinstance(err, dict) and ({err.get("type"), err.get("code")} & OPENAI_NO_CREDIT):
            raise NoCredit(f"no credit: {summary}")

    def _refuse_in_stream(self, error: Any) -> None:
        # A billing refusal can also arrive as an error inside the stream; it means the same.
        if isinstance(error, dict) and ({error.get("type"), error.get("code")} & OPENAI_NO_CREDIT):
            raise NoCredit(f"no credit: {_provider_message(json.dumps(error))}")

    def _finish(self, turn: Turn) -> None:
        cost = self.prices.cost(turn.usage)
        if cost is not None:
            # Worked out here from list prices; the provider's invoice is the final word.
            turn.usage = {**turn.usage, "cost": cost, "cost_basis": "list prices"}


def _plain(message: dict[str, Any]) -> dict[str, Any]:
    """A message as OpenAI accepts it: without the reasoning blocks OpenRouter hands back."""
    return {k: v for k, v in message.items() if k != "reasoning_details"} if "reasoning_details" in message else message


def effort_for(configured: str | None, max_tokens: int) -> str | None:
    """The configured reasoning effort, lowered when the output limit is too small for it."""
    if not configured or configured not in EFFORTS:
        return configured
    level = EFFORTS.index(configured)
    while level > 1 and EFFORT_NEEDS.get(EFFORTS[level], 0) > max_tokens:
        level -= 1
    return EFFORTS[level]


def _provider_message(text: str) -> str:
    try:
        data = json.loads(text)
        err = data.get("error", data)
        return str(err.get("message") if isinstance(err, dict) else err)[:300]
    except (ValueError, AttributeError):
        return text[:300]
