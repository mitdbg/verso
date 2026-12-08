"""The Art provenance Ask: OpenAI's dialect and prices, the second router, the ledger's breakdown (no key, no network)."""
from __future__ import annotations

import asyncio
import contextlib
import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.verso.chat import llm
from services.verso.chat.access import Access
from services.verso.chat.config import ChatConfig
from services.verso.chat.ledger import Ledger
from services.verso.chat.llm import NoCredit, OpenAIModel, ProviderError, TokenPrices, Turn
from services.verso.chat.mcp_tools import McpToolbox, McpUnavailable
from services.verso.chat.prompt import provenance_prompt
from services.verso.chat.routes import PROVENANCE_STARTERS, chat_router, provenance_profile

GEN = "okg:provenance:branch:default:gen:20261110T151453000000Z:0123456789ab"
BASE = "/api/atlas/provenance/chat"
LOCAL = ("127.0.0.1", 50000)
ELSEWHERE = ("203.0.113.9", 50000)
SEARCH = {"type": "function", "function": {"name": "search", "description": "", "parameters": {}}}


@pytest.fixture(autouse=True)
def no_secrets_in_env(monkeypatch):
    for name in ("OPENAI_KEY_FILE", "OPENAI_API_KEY", "OPENROUTER_KEY_FILE", "OPENROUTER_API_KEY", "ATLAS_PUBLIC",
                 "ATLAS_BIND_HOST", "UVICORN_HOST", "ATLAS_ACCESS_TOKEN", "ATLAS_ACCESS_TOKEN_FILE",
                 "ATLAS_PROVENANCE_ACCESS_TOKEN", "ATLAS_PROVENANCE_ACCESS_TOKEN_FILE", "ATLAS_PROVENANCE_ASK_PAUSED",
                 "ATLAS_PROVENANCE_GENERATION", "ATLAS_PROVENANCE_MCP_URL", "ATLAS_GENERATION", "ATLAS_MCP_URL"):
        monkeypatch.delenv(name, raising=False)


# --- prices: OpenAI reports tokens, the cost is worked out here -------------------------------------------------

def test_cost_is_computed_from_list_prices_and_reported_tokens():
    p = TokenPrices()
    # 1,000,000 prompt tokens would be the long tier; stay under it: 200,000 in, 10,000 out.
    assert p.cost({"prompt_tokens": 200_000, "completion_tokens": 10_000}) == pytest.approx(0.2 * 0.10 + 0.01 * 0.50)
    # Cached prompt tokens are charged the cached rate; reasoning tokens are part of completion_tokens.
    usage = {"prompt_tokens": 100_000, "completion_tokens": 4_000, "prompt_tokens_details": {"cached_tokens": 60_000},
             "completion_tokens_details": {"reasoning_tokens": 3_000}}
    assert p.cost(usage) == pytest.approx((40_000 * 0.10 + 60_000 * 0.01 + 4_000 * 0.50) / 1e6)
    # Above 272,000 prompt tokens the whole request is charged the long rates.
    long = {"prompt_tokens": 300_000, "completion_tokens": 1_000, "prompt_tokens_details": {"cached_tokens": 100_000}}
    assert p.cost(long) == pytest.approx((200_000 * 0.20 + 100_000 * 0.02 + 1_000 * 0.75) / 1e6)
    assert p.cost({"prompt_tokens": 272_000, "completion_tokens": 0}) == pytest.approx(272_000 * 0.10 / 1e6)
    # Tokens the provider says it wrote to its cache are charged the write rate.
    written = {"prompt_tokens": 1_000, "completion_tokens": 0, "prompt_tokens_details": {"cache_write_tokens": 400}}
    assert p.cost(written) == pytest.approx((600 * 0.10 + 400 * 0.125) / 1e6)


def test_no_token_counts_means_no_cost_and_the_reservation_uses_the_dearest_rates():
    p = TokenPrices()
    for usage in ({}, {"prompt_tokens": None, "completion_tokens": 5}, {"prompt_tokens": 10},
                  {"prompt_tokens": True, "completion_tokens": 1}, {"prompt_tokens": "10", "completion_tokens": 1}):
        assert p.cost(usage) is None
    worst = p.worst_case()
    assert worst.input_per_token == pytest.approx(0.25 / 1e6) and worst.output_per_token == pytest.approx(0.75 / 1e6)
    own = TokenPrices(input=1.0, cached_input=0.5, cache_write=1.0, output=2.0, long_over=10, long_input=3.0,
                      long_cached_input=1.0, long_cache_write=3.0, long_output=4.0)
    assert own.cost({"prompt_tokens": 11, "completion_tokens": 1}) == pytest.approx((11 * 3.0 + 4.0) / 1e6)


# --- the request OpenAI is sent ---------------------------------------------------------------------------------

def openai_model(handler, **kw) -> OpenAIModel:
    return OpenAIModel("sk-test", model="gpt-6-luna", reasoning_effort=kw.pop("effort", "high"), max_tokens=32000,
                       http=httpx.AsyncClient(transport=httpx.MockTransport(handler)), **kw)


def test_the_request_has_openais_shape():
    model = openai_model(lambda r: httpx.Response(500))
    history = [{"role": "assistant", "content": "x", "reasoning_details": [{"type": "t"}]}]
    body = model._body(history, [SEARCH], 9000)
    assert body["max_completion_tokens"] == 9000 and body["stream"] is True
    assert body["stream_options"] == {"include_usage": True}
    assert body["tools"] == [SEARCH] and body["tool_choice"] == "auto"
    # gpt-6-luna calls tools in Chat Completions only at effort none.
    assert body["reasoning_effort"] == "none"
    for openrouter_only in ("max_tokens", "usage", "provider", "reasoning"):
        assert openrouter_only not in body
    assert body["messages"] == [{"role": "assistant", "content": "x"}]
    plain = model._body([], [], 100000)
    assert plain["max_completion_tokens"] == 32000 and plain["reasoning_effort"] == "high" and "tools" not in plain
    assert model._body([], [], 4000)["reasoning_effort"] == "low"  # lowered to fit a small limit
    assert model._body([], [SEARCH], 9000, "none")["tool_choice"] == "none"
    free = openai_model(lambda r: httpx.Response(500), tools_need_no_reasoning=False)
    assert free._body([], [SEARCH], 32000)["reasoning_effort"] == "high"
    assert model.with_effort("low").reasoning_effort == "low" and isinstance(model.with_effort("low"), OpenAIModel)
    assert "reasoning_effort" not in openai_model(lambda r: httpx.Response(500), effort=None)._body([], [], 100)


def sse_body(chunks: list[dict]) -> bytes:
    return ("".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n").encode()


def collect(model, tools=()):
    async def go():
        return [item async for item in model.stream([{"role": "user", "content": "q"}], list(tools), max_tokens=5000)]
    return asyncio.run(go())


def test_a_streamed_answer_ends_with_usage_and_a_computed_cost():
    seen = {}

    def handler(request):
        seen["url"], seen["auth"], seen["body"] = str(request.url), request.headers["authorization"], json.loads(request.content)
        return httpx.Response(200, content=sse_body([
            {"choices": [{"delta": {"content": "Two "}}], "usage": None},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "search", "arguments": "{\"q\":"}}]}}], "usage": None},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "\"x\"}"}}]}, "finish_reason": "tool_calls"}], "usage": None},
            # The last chunk: no choices, the usage of the whole request.
            {"choices": [], "usage": {"prompt_tokens": 2000, "completion_tokens": 100, "total_tokens": 2100,
                                      "prompt_tokens_details": {"cached_tokens": 1000}}}]))
    items = collect(openai_model(handler), [SEARCH])
    assert seen["url"] == "https://api.openai.com/v1/chat/completions" and seen["auth"] == "Bearer sk-test"
    assert seen["body"]["model"] == "gpt-6-luna"
    assert items[0] == "Two " and isinstance(items[-1], Turn)
    turn = items[-1]
    assert turn.tool_calls == [{"id": "c1", "type": "function", "function": {"name": "search", "arguments": '{"q":"x"}'}}]
    assert turn.finish_reason == "tool_calls"
    assert turn.usage["cost"] == pytest.approx((1000 * 0.10 + 1000 * 0.01 + 100 * 0.50) / 1e6)
    assert turn.usage["cost_basis"] == "list prices" and turn.usage["prompt_tokens"] == 2000


def test_a_stream_without_usage_carries_no_cost():
    def handler(request):
        return httpx.Response(200, content=sse_body([{"choices": [{"delta": {"content": "Hi"}, "finish_reason": "stop"}]}]))
    assert "cost" not in collect(openai_model(handler))[-1].usage


def test_no_credit_is_said_once_and_a_rate_limit_is_retried(monkeypatch):
    async def no_sleep(_):
        return None
    monkeypatch.setattr(llm.asyncio, "sleep", no_sleep)
    sent = []

    def refusal(status, error):
        def handler(request):
            sent.append(request)
            return httpx.Response(status, json={"error": error})
        return handler

    def fails(handler):
        with pytest.raises(ProviderError) as e:
            collect(openai_model(handler))
        return e.value

    for error in ({"type": "insufficient_quota", "code": "credit_balance_exhausted", "message": "Your organization has no prepaid credits remaining."},
                  {"type": "insufficient_quota", "code": "insufficient_quota", "message": "You exceeded your current quota."},
                  {"type": "invalid_request_error", "code": "project_spend_limit_exceeded", "message": "limit"}):
        sent.clear()
        raised = fails(refusal(429, error))
        assert isinstance(raised, NoCredit) and not raised.started and len(sent) == 1, error
        assert str(raised).startswith("no credit: HTTP 429") and "sk-test" not in str(raised)
    sent.clear()
    busy = fails(refusal(429, {"type": "rate_limit_error", "code": "slow_down", "message": "Slow down"}))
    assert not isinstance(busy, NoCredit) and len(sent) == 3
    sent.clear()
    bad = fails(refusal(400, {"type": "invalid_request_error", "code": "insufficient_quota", "message": "no"}))
    assert not isinstance(bad, NoCredit) and len(sent) == 1  # only a 429 is a billing refusal


# --- the second configuration ------------------------------------------------------------------------------------

def test_the_provenance_configuration_reads_its_own_variables(tmp_path, monkeypatch):
    monkeypatch.setenv("ATLAS_CHAT_MODEL", "openai/other")
    monkeypatch.setenv("ATLAS_CHAT_DAY_CAP_USD", "99")
    monkeypatch.setenv("ATLAS_GENERATION", "almagest-generation")
    monkeypatch.setenv("ATLAS_MCP_URL", "http://127.0.0.1:4205/mcp")
    monkeypatch.setenv("ATLAS_MCP_TOKEN", "almagest-token")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-almagest")
    cfg = ChatConfig.provenance_from_env()
    assert cfg.provider == "openai" and cfg.model == "gpt-6-luna" and cfg.reasoning_effort is None
    assert cfg.mcp_url == "http://127.0.0.1:4215/mcp" and cfg.generation is None
    assert cfg.day_cap_usd == 5.0 and cfg.answer_cap_usd == 0.5
    assert cfg.forbidden_tools == ("query",) and "query" not in cfg.mcp_tools and "run" not in cfg.mcp_tools
    assert cfg.operators_only and cfg.mcp_token() is None
    assert cfg.ledger_path.name == "atlas-provenance-chat-ledger.jsonl"
    assert cfg.token_prices == TokenPrices()
    with pytest.raises(Exception, match="OPENAI_KEY_FILE"):
        cfg.model_key()
    key = tmp_path / "key"
    key.write_text("sk-openai-test\n")
    monkeypatch.setenv("OPENAI_KEY_FILE", str(key))
    monkeypatch.setenv("ATLAS_PROVENANCE_GENERATION", GEN)
    monkeypatch.setenv("ATLAS_PROVENANCE_MCP_URL", "http://127.0.0.1:4999/mcp")
    monkeypatch.setenv("ATLAS_PROVENANCE_MCP_TOKEN", "provenance-token")
    monkeypatch.setenv("ATLAS_PROVENANCE_CHAT_DAY_CAP_USD", "2")
    monkeypatch.setenv("ATLAS_PROVENANCE_CHAT_PRICE_OUTPUT_USD_PER_MTOK", "0.6")
    monkeypatch.setenv("ATLAS_PROVENANCE_CHAT_LEDGER", str(tmp_path / "pv.jsonl"))
    cfg = ChatConfig.provenance_from_env()
    assert cfg.model_key() == "sk-openai-test" and cfg.generation == GEN and cfg.mcp_token() == "provenance-token"
    assert cfg.mcp_url == "http://127.0.0.1:4999/mcp" and cfg.day_cap_usd == 2.0 and cfg.token_prices.output == 0.6
    assert cfg.ledger_path == tmp_path / "pv.jsonl"
    # The Ancient world's configuration is as it was.
    old = ChatConfig.from_env()
    assert old.provider == "openrouter" and old.model == "openai/other" and old.day_cap_usd == 99.0
    assert old.generation == "almagest-generation" and old.mcp_token() == "almagest-token"
    assert old.model_key() == "sk-or-almagest" and not old.operators_only and old.forbidden_tools == ()
    assert old.reasoning_effort == "xhigh"


# --- the router under the provenance profile ----------------------------------------------------------------------

class ScriptedModel:
    """Plays back turns (text, tool calls, usage); records what each call was offered."""
    model = "gpt-6-luna"

    def __init__(self, turns, error: Exception | None = None):
        self.turns, self.error = list(turns), error
        self.offered: list[list[str]] = []
        self.systems: list[str] = []

    async def stream(self, messages, tools, *, max_tokens, tool_choice="auto"):
        self.offered.append([t["function"]["name"] for t in tools])
        self.systems.append(messages[0]["content"])
        if self.error:
            raise self.error
        text, calls, usage = self.turns.pop(0)
        if text:
            yield text
        yield Turn(content=text, tool_calls=calls, finish_reason="tool_calls" if calls else "stop",
                   usage={**usage, "cost": TokenPrices().cost(usage), "cost_basis": "list prices"})


class GraphTools:
    instructions = "PROVENANCE SERVER INSTRUCTIONS"
    specs = [SEARCH]

    async def call(self, name, args):
        return "[1] card:12345 (document_version) · Bildnis eines Mannes", False


def toolbox(fail: bool = False):
    @contextlib.asynccontextmanager
    async def cm():
        if fail:
            raise McpUnavailable("ConnectError: refused")
        yield GraphTools()
    return cm


def two_turns() -> ScriptedModel:
    call = {"id": "c1", "type": "function", "function": {"name": "search", "arguments": json.dumps({"query": "Bildnis"})}}
    return ScriptedModel([("", [call], {"prompt_tokens": 3000, "completion_tokens": 40}),
                          ("One card states it [card:12345].", [], {"prompt_tokens": 3500, "completion_tokens": 60,
                                                                   "prompt_tokens_details": {"cached_tokens": 3000}})])


HELD = {"card:12345": {"title": "Bildnis eines Mannes", "artist": "Cranach", "kind": "card"}}


def make_app(tmp_path, model, *, host=None, box=None, **cfg) -> FastAPI:
    config = ChatConfig(generation=cfg.pop("generation", GEN), ledger_path=tmp_path / "pv.jsonl", provider="openai",
                        model="gpt-6-luna", reasoning_effort=None, token_prices=TokenPrices(), forbidden_tools=("query",),
                        access_token_vars=("ATLAS_PROVENANCE_ACCESS_TOKEN_FILE", "ATLAS_PROVENANCE_ACCESS_TOKEN"),
                        paused_var="ATLAS_PROVENANCE_ASK_PAUSED", operators_only=True, **cfg)
    app = FastAPI()
    profile = provenance_profile(lambda ids: {i: HELD[i] for i in ids if i in HELD})
    app.include_router(chat_router(lambda: None, config, model_factory=lambda: model, toolbox_factory=box or toolbox(),
                                   access=Access(config, host=host), profile=profile))
    return app


def events(response) -> list[dict]:
    return [json.loads(line[5:]) for line in response.text.splitlines() if line.startswith("data:")]


def test_the_provenance_ask_has_its_own_address_prompt_starters_and_only_graph_tools(tmp_path):
    model = two_turns()
    client = TestClient(make_app(tmp_path, model), client=LOCAL)
    conf = client.get(f"{BASE}/config").json()
    assert conf["enabled"] and conf["kb"] == "provenance" and conf["generation"] == GEN and conf["model"] == "gpt-6-luna"
    assert conf["starters"] == PROVENANCE_STARTERS and conf["operators_only"] is True
    assert client.get("/api/atlas/chat/config").status_code == 404  # this app mounts the provenance Ask alone
    got = events(client.post(BASE, json={"question": "Which card states it?", "conversation": "c-1"}))
    assert [e["type"] for e in got][0] == "start" and got[-1]["type"] == "done"
    # The model was offered the graph server's tools and nothing of Atlas's own.
    assert model.offered == [["search"], ["search"]]
    system = model.systems[0]
    assert system == provenance_prompt(GEN, "PROVENANCE SERVER INSTRUCTIONS")
    assert "Never state an owner, a date, a transfer" in system and GEN in system and "Almagest" not in system
    assert got[-1]["citations"] == ["card:12345"] and got[-1]["grounding"]["ok"]
    steps = [e for e in got if e["type"] == "step"]
    assert steps[-1]["tool"] == "search" and steps[-1]["status"] == "done" and "Bildnis" in steps[-1]["label"]


def test_each_answer_has_an_id_and_its_spend_call_by_call(tmp_path):
    client = TestClient(make_app(tmp_path, two_turns()), client=LOCAL)
    got = events(client.post(BASE, json={"question": "Which card states it?", "conversation": "c-1"}))
    answer = got[0]["answer"]
    assert len(answer) == 16
    spend = got[-1]["spend"]
    first = (3000 * 0.10 + 40 * 0.50) / 1e6
    second = (500 * 0.10 + 3000 * 0.01 + 60 * 0.50) / 1e6
    assert spend["answer"] == answer and spend["cost"] == pytest.approx(first + second, abs=1e-6)
    assert spend["tokens_in"] == 6500 and spend["tokens_out"] == 100
    assert [c["model"] for c in spend["calls"]] == ["gpt-6-luna", "gpt-6-luna"]
    assert [c["tokens_in"] for c in spend["calls"]] == [3000, 3500] and spend["calls"][1]["cached_tokens"] == 3000
    assert spend["calls"][0]["cost"] == pytest.approx(first, abs=1e-6) and "estimated" not in spend["calls"][0]
    assert got[-1]["cost"] == spend["cost"]
    # The ledger holds the same, under the answer's id.
    rows = [json.loads(line) for line in (tmp_path / "pv.jsonl").read_text().splitlines()]
    calls = [r for r in rows if r["kind"] == "call"]
    assert [r["answer"] for r in calls] == [answer, answer] and {r["cost_basis"] for r in calls} == {"list prices"}
    read = client.get(f"{BASE}/answers/{answer}").json()
    assert read["calls"] == spend["calls"] and read["cost"] == spend["cost"] and read["tokens_in"] == 6500
    assert client.get(f"{BASE}/answers/{'0' * 16}").status_code == 404
    assert client.get(f"{BASE}/answers/not-an-id").status_code == 404
    # A second answer is kept apart.
    again = events(TestClient(make_app(tmp_path, two_turns()), client=LOCAL).post(BASE, json={"question": "Again?"}))
    assert again[0]["answer"] != answer and len(Ledger(tmp_path / "pv.jsonl", day_cap_usd=5, answer_cap_usd=1).calls_of(answer)) == 2


def test_a_failed_answer_still_itemises_what_it_spent(tmp_path):
    call = {"id": "c1", "type": "function", "function": {"name": "search", "arguments": "{}"}}
    model = ScriptedModel([("", [call], {"prompt_tokens": 1000, "completion_tokens": 10})])
    got = events(TestClient(make_app(tmp_path, model), client=LOCAL).post(BASE, json={"question": "q"}))
    assert got[-1]["type"] == "error" and len(got[-1]["spend"]["calls"]) == 2
    # The second call ended with no usage: it is charged its reservation and marked as an estimate.
    assert got[-1]["spend"]["calls"][1]["estimated"] is True and got[-1]["spend"]["cost"] == got[-1]["cost"]


def test_cited_ids_get_a_page_only_when_the_public_records_hold_them(tmp_path):
    client = TestClient(make_app(tmp_path, two_turns()), client=LOCAL)
    got = client.get(f"{BASE}/cited", params=[("id", "card:12345"), ("id", "nepip:mfa|1"), ("id", "card:12345")]).json()
    assert got == {"records": {"card:12345": HELD["card:12345"]}, "asked": ["card:12345", "nepip:mfa|1"]}
    assert client.get(f"{BASE}/cited").json() == {"records": {}, "asked": []}


def test_without_a_named_generation_or_a_key_it_says_it_is_not_configured(tmp_path):
    client = TestClient(make_app(tmp_path, two_turns(), generation=None), client=LOCAL)
    conf = client.get(f"{BASE}/config").json()
    assert conf["enabled"] is False and conf["reason"] == "Ask is not configured on this server."
    refused = client.post(BASE, json={"question": "q"})
    assert refused.status_code == 503 and refused.json()["detail"]["code"] == "disabled"
    assert client.get(f"{BASE}/cited").status_code == 503
    # With a generation and no key (the real model class, no model_factory): the same answer.
    config = ChatConfig.provenance_from_env()
    app = FastAPI()
    app.include_router(chat_router(lambda: None, config, toolbox_factory=toolbox(), access=Access(config, host=None),
                                   profile=provenance_profile()))
    assert TestClient(app, client=LOCAL).get(f"{BASE}/config").json()["enabled"] is False


def test_no_credit_is_said_plainly_and_remembered(tmp_path):
    model = ScriptedModel([], error=NoCredit("no credit: HTTP 429: Your organization has no prepaid credits remaining."))
    client = TestClient(make_app(tmp_path, model), client=LOCAL)
    got = events(client.post(BASE, json={"question": "q"}))
    assert got[-1]["type"] == "error" and got[-1]["code"] == "unavailable" and "detail" not in got[-1]
    assert "run out of credit" in got[-1]["message"] and "Records, Review, Places and Sources work as usual." in got[-1]["message"]
    assert got[-1]["cost"] == 0 and got[-1]["spend"]["calls"] == []  # the call was never run: nothing is charged
    conf = client.get(f"{BASE}/config").json()
    assert conf["enabled"] and conf["available"] is False and "credit" in conf["unavailable_reason"]
    again = client.post(BASE, json={"question": "q"})
    assert again.status_code == 503 and again.json()["detail"]["code"] == "unavailable"


def test_the_tool_service_down_is_said_plainly(tmp_path):
    client = TestClient(make_app(tmp_path, two_turns(), box=toolbox(fail=True)), client=LOCAL)
    got = events(client.post(BASE, json={"question": "q"}))
    assert got[-1]["code"] == "mcp_down" and "graph service is not reachable" in got[-1]["message"]
    assert got[-1]["cost"] == 0


def test_only_this_machine_or_the_access_code_may_ask(tmp_path, monkeypatch):
    # Reachable from other machines and no code set: this Ask stays off, even behind the public front end.
    monkeypatch.setenv("ATLAS_PUBLIC", "1")
    config = ChatConfig.provenance_from_env()
    assert config.public and config.operators_only
    public = make_app(tmp_path, two_turns(), public=True)
    assert TestClient(public, client=ELSEWHERE).get(f"{BASE}/config").json()["enabled"] is False
    # The Ancient world's access code does not open it; its own does.
    monkeypatch.setenv("ATLAS_ACCESS_TOKEN", "ancient-world-access-code")
    assert TestClient(make_app(tmp_path, two_turns(), public=True), client=ELSEWHERE).get(f"{BASE}/config").json()["enabled"] is False
    monkeypatch.setenv("ATLAS_PROVENANCE_ACCESS_TOKEN", "provenance-operators-code")
    client = TestClient(make_app(tmp_path, two_turns(), public=True), client=ELSEWHERE)
    assert client.get(f"{BASE}/config").json()["access"] == "required"
    assert client.post(BASE, json={"question": "q"}).status_code == 401
    assert client.get(f"{BASE}/cited", params={"id": "card:12345"}).status_code == 401
    assert client.post(f"{BASE}/access", json={"code": "ancient-world-access-code"}).status_code == 401
    opened = client.post(f"{BASE}/access", json={"code": "provenance-operators-code"})
    assert opened.status_code == 204 and "atlas_access_provenance=" in opened.headers["set-cookie"]
    assert f"Path={BASE}" in opened.headers["set-cookie"]
    bearer = {"Authorization": "Bearer provenance-operators-code"}
    assert events(client.post(BASE, json={"question": "q"}, headers=bearer))[-1]["type"] == "done"


# --- the graph server must not offer SQL ---------------------------------------------------------------------------

def test_a_graph_server_that_offers_sql_is_not_read(tmp_path):
    def link(names):
        async def ready():
            return None

        async def close():
            closed.append(names)
        return SimpleNamespace(tools=[SimpleNamespace(name=n) for n in names], stale=False, inflight=0, ready=ready,
                               close=close, session=None)
    closed: list = []
    tool = SimpleNamespace(name="search", description="", inputSchema={})

    async def go(names):
        box = McpToolbox([tool], "", timeout_s=5, generation=GEN, connect=lambda: link(names), forbid=("query",))
        return await box.call("search", {"query": "x"})
    text, is_error = asyncio.run(go(["search", "query"]))
    assert is_error and "could not be reached" in text and "must not be served" in text
    assert closed == [["search", "query"]]


# --- found by the independent review ---------------------------------------------------------------------------------

def through_front_end(app: FastAPI) -> FastAPI:
    """As the public front end does: every reader arrives from this machine, named by the edge middleware."""
    from services.verso.edge import Reader

    @app.middleware("http")
    async def name_reader(request, call_next):
        request.scope.setdefault("state", {})["atlas_reader"] = Reader(address="198.51.100.7")
        return await call_next(request)
    return app


def test_a_reader_of_the_public_front_end_is_not_an_operator(tmp_path, monkeypatch):
    # No access code set: the front end's reader comes from 127.0.0.1, which must not count as "this machine".
    client = TestClient(through_front_end(make_app(tmp_path, two_turns())), client=LOCAL)
    conf = client.get(f"{BASE}/config").json()
    assert conf["enabled"] is False and conf["reader"] is None
    refused = client.post(BASE, json={"question": "q"})
    assert refused.status_code == 503 and refused.json()["detail"]["code"] == "disabled"
    assert client.get(f"{BASE}/cited", params={"id": "card:12345"}).status_code == 503
    assert not (tmp_path / "pv.jsonl").exists()   # nothing was reserved or spent
    # The same server still answers this machine when it did not come through the front end (the SSH tunnel).
    assert events(TestClient(make_app(tmp_path, two_turns()), client=LOCAL).post(BASE, json={"question": "q"}))[-1]["type"] == "done"
    # With a code set, the front end's reader needs it like anyone else.
    monkeypatch.setenv("ATLAS_PROVENANCE_ACCESS_TOKEN", "provenance-operators-code")
    client = TestClient(through_front_end(make_app(tmp_path, two_turns())), client=LOCAL)
    assert client.get(f"{BASE}/config").json()["access"] == "required"
    assert client.post(BASE, json={"question": "q"}).status_code == 401
    bearer = {"Authorization": "Bearer provenance-operators-code"}
    assert events(client.post(BASE, json={"question": "q"}, headers=bearer))[-1]["type"] == "done"


def test_every_read_is_of_the_pinned_generation_whatever_the_model_asks(tmp_path):
    seen = []

    class Session:
        async def call_tool(self, name, args):
            seen.append(args)
            return SimpleNamespace(content=[], structuredContent=None, isError=False)
    tool = SimpleNamespace(name="search", description="", inputSchema={})

    async def go():
        box = McpToolbox([tool], "", timeout_s=5, generation=GEN, session=Session())
        await box.call("search", {"query": "x"})
        await box.call("search", {"query": "x", "generation_id": "okg:provenance:another"})
        await box.call("search", {"next": "token"})
    asyncio.run(go())
    assert [a.get("generation_id") for a in seen] == [GEN, GEN, None]


def test_a_tool_service_that_goes_down_mid_conversation_ends_the_answer_plainly(tmp_path):
    class Unreachable(GraphTools):
        async def call(self, name, args):
            return "tool call failed: the graph server could not be reached (McpUnavailable: ConnectError)", True

    @contextlib.asynccontextmanager
    async def box():
        yield Unreachable()
    got = events(TestClient(make_app(tmp_path, two_turns(), box=box), client=LOCAL).post(BASE, json={"question": "q"}))
    # The model wrote something, but no read reached the graph: the reader is told that, not handed the prose.
    assert got[-1]["type"] == "error" and got[-1]["code"] == "mcp_down"
    assert len(got[-1]["spend"]["calls"]) == 2 and got[-1]["cost"] > 0


def test_cited_says_when_the_records_cannot_be_read_and_which_ids_it_answered_for(tmp_path):
    config = ChatConfig(generation=GEN, ledger_path=tmp_path / "pv.jsonl", provider="openai", operators_only=True)
    app = FastAPI()
    app.include_router(chat_router(lambda: None, config, model_factory=two_turns, toolbox_factory=toolbox(),
                                   access=Access(config, host=None), profile=provenance_profile(lambda ids: None)))
    assert TestClient(app, client=LOCAL).get(f"{BASE}/cited", params={"id": "card:12345"}).status_code == 503
    client = TestClient(make_app(tmp_path, two_turns()), client=LOCAL)
    many = [("id", f"card:{n}") for n in range(70)]
    got = client.get(f"{BASE}/cited", params=many).json()
    assert len(got["asked"]) == 60 and got["asked"][0] == "card:0" and got["records"] == {}


def test_a_billing_error_inside_the_stream_is_no_credit():
    def handler(request):
        return httpx.Response(200, content=sse_body([{"error": {"type": "insufficient_quota", "code": "credit_balance_exhausted",
                                                                "message": "No prepaid credits remaining."}}]))
    with pytest.raises(NoCredit) as e:
        collect(openai_model(handler))
    assert not e.value.started

    def other(request):
        return httpx.Response(200, content=sse_body([{"error": {"type": "server_error", "message": "overloaded"}}]))
    with pytest.raises(ProviderError) as e:
        collect(openai_model(other))
    assert not isinstance(e.value, NoCredit) and e.value.started


def test_a_bad_setting_of_this_ask_does_not_stop_atlas_from_starting(tmp_path, monkeypatch):
    from services.verso import app as atlas_app
    from services.verso.edge import EdgeSettings
    monkeypatch.setenv("ATLAS_PROVENANCE_CHAT_DAY_CAP_USD", "five dollars")
    monkeypatch.setenv("ATLAS_PROVENANCE_GENERATION", GEN)
    monkeypatch.setenv("ATLAS_CHAT_LEDGER", str(tmp_path / "a.jsonl"))
    with pytest.raises(ValueError):
        ChatConfig.provenance_from_env()
    made = atlas_app.create_app(edge=EdgeSettings(), findings=None)
    conf = TestClient(made, client=LOCAL).get(f"{BASE}/config").json()
    assert conf["enabled"] is False and conf["kb"] == "provenance"


# --- found by the first install: the graph names records otherwise than the record pages ---------------------------

DIGEST = "252ba7284f786fd20b4c75ae7795a7055c7d7c927a71a76d40feb0e55b2e529a"


def test_a_graph_id_lists_the_record_ids_it_may_stand_for():
    from services.verso.chat.provenance_ids import file_candidates
    item = "compliance:provenance:item:wartime_provenance:"
    cases = {
        f"{item}property_card:munich%3A10030:card%3A167446489:{DIGEST}": "card:167446489",
        f"{item}museum_painting:museum%3Aaic%3A100026:catalogue%3A100026:{DIGEST}": "museum:aic:100026",
        f"{item}stated_number:munich%3A10029:wikidata%3AQ111648001%3A10029:{DIGEST}": "wikidata:Q111648001",
        f"{item}french_notice:notice%3AJDP-0001:pop%3AJDP-0001:{DIGEST}": "notice:JDP-0001",
        f"{item}dealer_mention:ownership%3Acard%3A167383990:ownership:{DIGEST}": "card:167383990",
        f"{item}ledger_entry:museum%3Aaic%3A109314:ledger%3AK-32166:{DIGEST}": "ledger:K-32166",
        "docver:provenance:munich%3A10030:card%3A167446489": "card:167446489",
        "docver:provenance:nga%3A4649:record": "nga:4649",
        f"{item}museum_painting:museum%3Anga%3A4649:catalogue%3A4649:{DIGEST}": "nga:4649",
    }
    for graph_id, record_id in cases.items():
        found = file_candidates(graph_id)
        assert found[0] == graph_id and record_id in found, graph_id
    # A ledger entry a museum cites is the entry, before it is the museum's record.
    ledger = file_candidates(f"{item}ledger_entry:museum%3Aaic%3A109314:ledger%3AK-32166:{DIGEST}")
    assert ledger.index("ledger:K-32166") < ledger.index("museum:aic:109314")
    # An id that is already a record's, or is nothing this module knows, stands for itself alone.
    assert file_candidates("card:20") == ["card:20"]
    assert file_candidates("compliance:provenance:pack:wartime_provenance") == ["compliance:provenance:pack:wartime_provenance"]


def test_a_cited_graph_id_opens_the_record_page_the_public_records_hold(tmp_path, monkeypatch):
    from test_workbench import make

    from services.verso import app as atlas_app
    from services.verso.edge import EdgeSettings
    monkeypatch.setenv("ATLAS_PROVENANCE_GENERATION", GEN)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-a-key")
    monkeypatch.setenv("ATLAS_CHAT_LEDGER", str(tmp_path / "a.jsonl"))
    monkeypatch.setenv("ATLAS_PROVENANCE_CHAT_LEDGER", str(tmp_path / "p.jsonl"))
    monkeypatch.setenv("ATLAS_PROVENANCE_NOTES_DIR", str(tmp_path))
    made = atlas_app.create_app(edge=EdgeSettings(), findings=make(tmp_path))
    item = "compliance:provenance:item:wartime_provenance:"
    card = f"{item}property_card:munich%3A769:card%3A20:{DIGEST}"
    notice = f"{item}notice_number:notice%3AMNR00234:pop%3AMNR00234:{DIGEST}"
    stated = f"{item}stated_number:munich%3A769:wikidata%3AQ1%3A769:{DIGEST}"
    absent = f"{item}loss_entry:rbs%3AT_2%3Ap107%3A1128:entry:{DIGEST}"
    conclusion = f"{item}loss_match_record:loss-check%3Acard%3A20:loss-check:{DIGEST}"
    shortened = f"{item}property_card:munich%3A769:card%3A20:252ba7"
    with TestClient(made, client=LOCAL) as client:
        got = client.get(f"{BASE}/cited", params=[("id", i) for i in (card, notice, stated, absent, conclusion, shortened, "card:11")]).json()
    records = got["records"]
    assert {k: v["file"] for k, v in records.items()} == {card: "card:20", notice: "notice:MNR00234", stated: "wikidata:Q1", "card:11": "card:11"}
    # A number a notice states is cited as that part of the notice; a card or an item is cited as itself.
    assert records[notice]["part"] == "notice_number" and "part" not in records[card] and "part" not in records[stated]
    assert conclusion not in records and shortened not in records
    assert records[notice]["title"] == "Portrait du prince" and records[notice]["kind"] == "notice"
    assert absent not in records and absent in got["asked"]   # the public records do not hold it: no page


def test_the_prompt_steers_to_the_lookups_that_answer_in_time_and_the_labels_say_what_was_listed():
    from services.verso.chat import steps
    prompt = provenance_prompt(GEN, "")
    for needed in ("wprov_property_card", "wprov_dealer_mention", "attrs.entity", '"op":"like"', "Do not use them",
                   "cannot be done in the time an answer has", "persecuted", "match_score", "node_id"):
        assert needed in prompt, needed
    assert "{" + "generation" + "}" not in prompt and "{{" not in prompt
    where = {"type": "wprov_dealer_mention", "attrs.listed_name": {"op": "like", "value": "Haberstock"}}
    assert steps.label("filter", {"where": where, "limit": 5}) == 'Listed names in ownership texts where listed name has "Haberstock"'
    assert steps.label("filter", {"where": {"type": "wprov_property_card", "attrs.entity": "munich:10030"}}) == "Listed property cards where entity is munich:10030"
    assert steps.label("filter", {"where": {"type": "wprov_loss_entry"}}) == "Listed loss entries"
    # Each starter names something the typed records hold.
    assert len(PROVENANCE_STARTERS) == 6 and all(s["question"].endswith("?") for s in PROVENANCE_STARTERS)


def test_what_keeps_a_citations_link_honest():
    from services.verso.chat.provenance_ids import file_candidates, term_of
    item = "compliance:provenance:item:wartime_provenance:"
    # What a check concluded about a record is not on that record's page: no page for it.
    for term in ("loss_match_record", "loss_candidate", "photo_link"):
        cited = f"{item}{term}:loss-check%3Amuseum%3Aaic%3A100026:loss-check:{DIGEST}"
        assert file_candidates(cited) == [cited], term
    # A shortened or made-up id is not a record's id: it stands for nothing.
    whole = f"{item}property_card:munich%3A10030:card%3A167446489:{DIGEST}"
    for broken in (whole[:-58], whole[:-1], whole + "0", whole.replace(DIGEST, "z" * 64), whole.replace(":card%3A167446489", "")):
        assert file_candidates(broken) == [broken], broken
    assert term_of(whole) == "property_card" and term_of(whole[:-1]) is None and term_of("docver:provenance:a:b") is None
    # The record itself comes before the record it is merely about: the card before nothing else, the entry before the museum.
    assert file_candidates(whole)[1] == "card:167446489"
    assert file_candidates(f"{item}dealer_mention:ownership%3Acard%3A167383990:ownership:{DIGEST}")[1:4] == ["ownership", "ownership:card:167383990", "card:167383990"]


def test_a_condition_written_as_clauses_keeps_its_old_label():
    from services.verso.chat import steps
    # The Ancient world's graph server takes a condition as a clause or a list of clauses; those have no field names for keys.
    assert steps.label("filter", {"where": {"field": "type", "value": "wprov_property_card"}}) == "Listed property cards"
    assert steps.label("filter", {"where": {"op": "and", "clauses": [{"field": "subtype", "value": "wprov_french_notice"}, {"field": "attrs.x", "value": 1}]}}) == "Listed French notices"
    for odd in ({"where": [1, 2]}, {"where": {"type": 5}}, {"where": {"attrs.a": [1, 2]}}, {"where": None}, {}):
        assert steps.label("filter", odd).startswith("Listed ")
