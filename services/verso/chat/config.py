"""Configuration for the Ask agent, read from the environment.

Secrets are never read from this module's defaults and never logged: the
OpenRouter key comes from the file named by ``OPENROUTER_KEY_FILE`` (or, for a
local run, the ``OPENROUTER_API_KEY`` variable), and the MCP bearer token from
``ATLAS_MCP_TOKEN_FILE`` (or ``ATLAS_MCP_TOKEN``), and the reader's access token
from ``ATLAS_ACCESS_TOKEN_FILE`` (or ``ATLAS_ACCESS_TOKEN``). All are read when
they are needed, so rotating a file needs no restart.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

#: Tools of the OKG read algebra the agent may call. ``query`` (SQL) is left out:
#: the deployment's Nomos policy grants SQL to no subject.
DEFAULT_MCP_TOOLS = ("inspect", "search", "expand", "filter", "map", "aggregate")


#: A shorter access token is refused: it could be guessed.
MIN_ACCESS_TOKEN_CHARS = 16


class ConfigError(RuntimeError):
    """The Ask agent is not configured; the message says what is missing (never a secret)."""


def _float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    return float(raw) if raw else default


def _cap(name: str, default: float) -> float:
    value = _float(name, default)
    if value < 0:
        raise ConfigError(f"{name} must be 0 (no cap) or a positive amount in US dollars")
    return value


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw else default


def _flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def _off(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("0", "false", "no", "off")


def _choice(name: str, default: str, allowed: tuple[str, ...]) -> str:
    raw = os.environ.get(name, "").strip().lower()
    if raw and raw not in allowed:
        raise ConfigError(f"{name} must be one of {', '.join(allowed)}")
    return raw or default


def _effort(name: str, default: str | None) -> str | None:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    return None if raw in ("none", "default") else raw


def _price(name: str) -> float | None:
    raw = os.environ.get(name, "").strip()
    return float(raw) if raw else None


def _secret(file_var: str, value_var: str) -> str | None:
    path = os.environ.get(file_var, "").strip()
    if path:
        p = Path(path).expanduser()
        if not p.is_file():
            raise ConfigError(f"{file_var} names a file that does not exist")
        text = p.read_text().strip()
        if not text:
            raise ConfigError(f"the file named by {file_var} is empty")
        return text
    value = os.environ.get(value_var, "").strip()
    return value or None


@dataclass(frozen=True)
class ChatConfig:
    mcp_url: str = "http://127.0.0.1:4205/mcp"
    model: str = "openai/gpt-6-luna"
    reasoning_effort: str | None = "xhigh"
    #: Spend caps in US dollars: per UTC day across all users, and per answer.
    day_cap_usd: float = 5.0
    answer_cap_usd: float = 0.50
    #: Each reader the front end names (one per address) may spend this much per UTC day, within the total (0: no cap per
    #: reader). Clients without a reader identity (the SSH tunnel) count against the total only.
    reader_day_cap_usd: float = 1.0
    #: Worst-case prices in US dollars per million tokens, used to size each call's
    #: reservation. Unset: read from OpenRouter's public model list (see ``llm.fetch_prices``).
    price_input_usd_per_mtok: float | None = None
    price_output_usd_per_mtok: float | None = None
    #: A model call that the remaining budget cannot give this many output tokens is refused.
    min_output_tokens: int = 2000
    ledger_path: Path = field(default_factory=lambda: Path(".okg/atlas-chat-ledger.jsonl"))
    max_calls: int = 50
    tool_timeout_s: float = 120.0
    answer_timeout_s: float = 900.0
    tool_reply_cap_bytes: int = 1 << 19
    max_output_tokens: int = 32000
    mcp_tools: tuple[str, ...] = DEFAULT_MCP_TOOLS
    #: Pin every MCP read to this generation (the one Atlas serves).
    generation: str | None = None
    #: Answers running at once, and questions that may wait for a free slot.
    max_concurrent: int = 2
    max_queued: int = 4
    #: Questions one client may ask: ``rate_limit`` per ``rate_window_s``, and ``rate_day_limit`` per 24 hours.
    rate_limit: int = 10
    rate_window_s: float = 600.0
    rate_day_limit: int = 100
    #: Request limits; a request over any of them is refused, never cut.
    max_question_chars: int = 2000
    max_history_turns: int = 12
    max_history_chars: int = 60000
    max_view_bytes: int = 4000
    #: The service is reachable from other machines (through a proxy or tunnel) although it binds loopback.
    public: bool = False
    #: How long a browser stays unlocked after the reader gives the access token.
    session_ttl_s: float = 12 * 3600.0
    #: How the reasoning effort is chosen: "fixed" (every turn at ``reasoning_effort``) or "routed" (see ``routing.py``).
    strategy: str = "fixed"
    effort_lookup: str | None = "low"
    effort_count: str | None = "medium"
    #: With "routed": a lookup or count question still reading after this many lookups runs on at the full effort.
    escalate_after: int = 6
    #: The share of ``answer_timeout_s`` after which no further lookup starts and the answer is written.
    wrap_up_fraction: float = 0.8
    #: Open the graph-server session when an answer first reads it, not before the first model turn.
    mcp_lazy: bool = True
    #: Keep each conversation's lookups in this process for this long (0: do not keep them).
    memory_ttl_s: float = 3600.0
    #: Check each answer's cited ids and numbers against what was read (``grounding.py``).
    grounding: bool = True
    #: Who serves the model: "openrouter" (reports each call's cost) or "openai" (reports tokens; the
    #: cost is worked out from ``token_prices``).
    provider: str = "openrouter"
    #: List prices for a provider that reports no cost (``llm.TokenPrices``); ``None`` takes its defaults.
    token_prices: Any = None
    #: Tools the graph server must not offer. If it offers one, Ask stays off rather than hide it.
    forbidden_tools: tuple[str, ...] = ()
    #: The names of the variables this configuration reads its secrets and its pause from.
    key_vars: tuple[str, str] = ("OPENROUTER_KEY_FILE", "OPENROUTER_API_KEY")
    mcp_token_vars: tuple[str, str] = ("ATLAS_MCP_TOKEN_FILE", "ATLAS_MCP_TOKEN")
    access_token_vars: tuple[str, str] = ("ATLAS_ACCESS_TOKEN_FILE", "ATLAS_ACCESS_TOKEN")
    paused_var: str = "ATLAS_ASK_PAUSED"
    #: Only this machine and holders of the access token may ask: a reader the public front end let in
    #: is not enough (the graph behind this Ask holds text the public pages withhold).
    operators_only: bool = False

    @classmethod
    def from_env(cls, prefix: str = "ATLAS_CHAT", *, base: ChatConfig | None = None, mcp_url_var: str = "ATLAS_MCP_URL",
                 generation_var: str = "ATLAS_GENERATION") -> ChatConfig:
        """Read a configuration whose variables start with ``prefix``; ``base`` gives the values left unset."""
        base = base or cls()
        p = prefix
        effort = os.environ.get(f"{p}_REASONING_EFFORT", base.reasoning_effort or "none").strip()
        tools = os.environ.get(f"{p}_MCP_TOOLS", "").strip()
        return replace(
            base,
            mcp_url=os.environ.get(mcp_url_var, base.mcp_url).strip(),
            model=os.environ.get(f"{p}_MODEL", base.model).strip(),
            reasoning_effort=None if effort in ("", "none", "default") else effort,
            day_cap_usd=_float(f"{p}_DAY_CAP_USD", base.day_cap_usd),
            answer_cap_usd=_float(f"{p}_ANSWER_CAP_USD", base.answer_cap_usd),
            reader_day_cap_usd=_cap(f"{p}_READER_DAY_CAP_USD", base.reader_day_cap_usd),
            price_input_usd_per_mtok=_price(f"{p}_PRICE_INPUT_USD_PER_MTOK"),
            price_output_usd_per_mtok=_price(f"{p}_PRICE_OUTPUT_USD_PER_MTOK"),
            min_output_tokens=_int(f"{p}_MIN_OUTPUT_TOKENS", base.min_output_tokens),
            ledger_path=Path(os.environ.get(f"{p}_LEDGER", "").strip() or base.ledger_path).expanduser(),
            max_calls=_int(f"{p}_MAX_TOOL_CALLS", base.max_calls),
            tool_timeout_s=_float(f"{p}_TOOL_TIMEOUT_S", base.tool_timeout_s),
            answer_timeout_s=_float(f"{p}_ANSWER_TIMEOUT_S", base.answer_timeout_s),
            max_output_tokens=_int(f"{p}_MAX_OUTPUT_TOKENS", base.max_output_tokens),
            mcp_tools=tuple(t.strip() for t in tools.split(",") if t.strip()) if tools else base.mcp_tools,
            generation=os.environ.get(generation_var, "").strip() or None,
            max_concurrent=_int(f"{p}_MAX_CONCURRENT", base.max_concurrent),
            max_queued=_int(f"{p}_MAX_QUEUED", base.max_queued),
            rate_limit=_int(f"{p}_RATE_LIMIT", base.rate_limit),
            rate_window_s=_float(f"{p}_RATE_WINDOW_S", base.rate_window_s),
            rate_day_limit=_int(f"{p}_RATE_DAY_LIMIT", base.rate_day_limit),
            max_question_chars=_int(f"{p}_MAX_QUESTION_CHARS", base.max_question_chars),
            max_history_turns=_int(f"{p}_MAX_HISTORY_TURNS", base.max_history_turns),
            max_history_chars=_int(f"{p}_MAX_HISTORY_CHARS", base.max_history_chars),
            max_view_bytes=_int(f"{p}_MAX_VIEW_BYTES", base.max_view_bytes),
            public=_flag("ATLAS_PUBLIC"),
            session_ttl_s=_float("ATLAS_ACCESS_SESSION_TTL_S", base.session_ttl_s),
            strategy=_choice(f"{p}_STRATEGY", base.strategy, ("fixed", "routed")),
            effort_lookup=_effort(f"{p}_EFFORT_LOOKUP", base.effort_lookup),
            effort_count=_effort(f"{p}_EFFORT_COUNT", base.effort_count),
            escalate_after=_int(f"{p}_ESCALATE_AFTER", base.escalate_after),
            wrap_up_fraction=min(1.0, max(0.1, _float(f"{p}_WRAP_UP_FRACTION", base.wrap_up_fraction))),
            mcp_lazy=not _off(f"{p}_MCP_LAZY"),
            memory_ttl_s=_float(f"{p}_MEMORY_TTL_S", base.memory_ttl_s),
            grounding=not _off(f"{p}_GROUNDING"),
        )

    @classmethod
    def provenance_from_env(cls) -> ChatConfig:
        """The Art provenance Ask: its own variables (``ATLAS_PROVENANCE_CHAT_*``), graph server, key, ledger and caps.

        It talks to OpenAI's API. The graph server must not offer SQL (``query``): the provenance graph
        has no read policy, so SQL would read text the public pages withhold. The published generation
        must be named (``ATLAS_PROVENANCE_GENERATION``); without it this Ask stays off.
        """
        from .llm import TokenPrices
        p = "ATLAS_PROVENANCE_CHAT"
        listed = TokenPrices()
        prices = TokenPrices(
            input=_float(f"{p}_PRICE_INPUT_USD_PER_MTOK", listed.input),
            cached_input=_float(f"{p}_PRICE_CACHED_INPUT_USD_PER_MTOK", listed.cached_input),
            cache_write=_float(f"{p}_PRICE_CACHE_WRITE_USD_PER_MTOK", listed.cache_write),
            output=_float(f"{p}_PRICE_OUTPUT_USD_PER_MTOK", listed.output),
            long_over=_int(f"{p}_PRICE_LONG_OVER_TOKENS", listed.long_over),
            long_input=_float(f"{p}_PRICE_LONG_INPUT_USD_PER_MTOK", listed.long_input),
            long_cached_input=_float(f"{p}_PRICE_LONG_CACHED_INPUT_USD_PER_MTOK", listed.long_cached_input),
            long_cache_write=_float(f"{p}_PRICE_LONG_CACHE_WRITE_USD_PER_MTOK", listed.long_cache_write),
            long_output=_float(f"{p}_PRICE_LONG_OUTPUT_USD_PER_MTOK", listed.long_output))
        provider = _choice(f"{p}_PROVIDER", "openai", ("openai", "openrouter"))
        if provider == "openrouter":
            base = replace(
                cls.provenance_defaults(),
                provider="openrouter",
                model="anthropic/claude-sonnet-4.5",
                key_vars=("OPENROUTER_KEY_FILE", "OPENROUTER_API_KEY"),
                token_prices=None,
                operators_only=not _off(f"{p}_OPERATORS_ONLY"),
            )
        else:
            base = replace(cls.provenance_defaults(), token_prices=prices, operators_only=not _off(f"{p}_OPERATORS_ONLY"))
        return cls.from_env(p, base=base, mcp_url_var="ATLAS_PROVENANCE_MCP_URL",
                            generation_var="ATLAS_PROVENANCE_GENERATION")

    @classmethod
    def provenance_defaults(cls) -> ChatConfig:
        """The Art provenance Ask before any setting is read: operators only, no generation, list prices."""
        from .llm import TokenPrices
        return cls(mcp_url="http://127.0.0.1:4215/mcp", model="gpt-6-luna", reasoning_effort=None, provider="openai",
                   token_prices=TokenPrices(), ledger_path=Path(".okg/atlas-provenance-chat-ledger.jsonl"),
                   forbidden_tools=("query",), key_vars=("OPENAI_KEY_FILE", "OPENAI_API_KEY"),
                   mcp_token_vars=("ATLAS_PROVENANCE_MCP_TOKEN_FILE", "ATLAS_PROVENANCE_MCP_TOKEN"),
                   access_token_vars=("ATLAS_PROVENANCE_ACCESS_TOKEN_FILE", "ATLAS_PROVENANCE_ACCESS_TOKEN"),
                   paused_var="ATLAS_PROVENANCE_ASK_PAUSED", operators_only=True)

    def model_key(self) -> str:
        """The model provider's key, from the file (or, for a local run, the variable) this configuration names."""
        key = _secret(*self.key_vars)
        if not key:
            raise ConfigError(f"set {self.key_vars[0]} to a mode-600 file holding the model provider's key")
        return key

    def openrouter_key(self) -> str:
        return self.model_key()

    def mcp_token(self) -> str | None:
        return _secret(*self.mcp_token_vars)

    def access_token(self) -> str | None:
        """The token a reader must present before Ask answers; ``None`` when access control is off."""
        token = _secret(*self.access_token_vars)
        if token is not None and len(token) < MIN_ACCESS_TOKEN_CHARS:
            raise ConfigError(f"the access token is shorter than {MIN_ACCESS_TOKEN_CHARS} characters")
        return token
