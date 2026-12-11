"""The Ask agent: a minimal LangGraph StateGraph over the OKG MCP tools and the view tools.

Two nodes: ``model`` streams one model turn; ``tools`` runs the turn's tool
calls. The loop ends when a turn has no tool calls. Progress goes out through
LangGraph's custom stream as plain dict events (see ``EVENTS``), which the HTTP
route turns into server-sent events.

Behaviour carried over from the evaluated harness (okg-deployments
``eval/golden-bench/answer.py``): at most 50 tool calls, 120 s per tool call, 900 s per answer, tool replies as text cut at
512 KiB, and MCP errors handed to the model as tool results.

At a limit the reader still gets an answer. A turn that asks for more calls
than are left has the calls that fit run and the rest answered with a note to
write the answer now. If the next turn still asks for calls, or the answer has
used ``wrap_up_fraction`` of its time, none is run and the model is given one
last turn in which it may not call a tool. Whatever was not run is listed
under the answer by this program, not by the model, so a partial answer always
says what it could not check. (The research benchmark lost 6 of 58 answers to
one over-full turn, and more to a second: see ``eval/benchmark``.)

Reads of one model turn run side by side. A read the conversation has already
made is answered from ``memory.py``. When the answer is whole, ``grounding.py`` lists the cited ids and the
numbers that no read returned; they go out with ``done`` as "not checked".

Spend: before each model call the agent reserves the call's worst-case cost in
the ledger and gives the model only the output tokens that reservation covers;
afterwards it replaces the reservation with the reported cost. A call that ends
without one (cancelled, dropped, no cost in the response) is charged in full.
Cancelling the task that runs ``answer`` stops the model call under way.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, TypedDict

from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph

from . import grounding, routing, steps
from .config import ChatConfig
from .ledger import BudgetExceeded, Ledger, SpendUnknown, call_line
from .llm import ChatModel, NoCredit, Prices, ProviderError, Turn
from .mcp_tools import UNREACHABLE, McpUnavailable, Toolbox, cap_reply
from .memory import Conversation, Memory
from .prompt import provenance_prompt as system_prompt, view_block

#: Event types sent to the browser, in the order they can occur.
EVENTS = ("start", "thinking", "token", "discard_text", "step", "action", "done", "error")

#: A node id in square brackets: [docver:provenance:...] or [id1; id2].
_ID = r"[a-z][a-z0-9_]*:[^\]\s,;]+"
CITATION = re.compile(rf"\[({_ID}(?:\s*[;,]\s*{_ID})*)\](?!\()")

#: Graph reads one model turn may run at once.
PARALLEL_READS = 6

log = logging.getLogger("uvicorn.error")  # shown in the service log


@dataclass
class Meter:
    """What one answer has cost so far, counting calls that failed after they were sent."""
    spent: float = 0.0
    #: The answer's id, written on each of its ledger rows, and its model calls so far (``ledger.call_line``).
    answer: str = ""
    calls: list[dict[str, Any]] = field(default_factory=list)

    def spend(self) -> dict[str, Any]:
        """What the answer cost, call by call, for the reader."""
        def total(key: str) -> int:
            return sum(c[key] for c in self.calls if isinstance(c.get(key), int))
        return {"answer": self.answer, "cost": round(self.spent, 6), "calls": list(self.calls),
                "tokens_in": total("tokens_in"), "tokens_out": total("tokens_out")}


class StepLimit(RuntimeError):
    pass


class OutputLimit(RuntimeError):
    pass


class AgentState(TypedDict, total=False):
    messages: list[dict[str, Any]]
    calls: int
    tool_calls: list[dict[str, Any]]
    #: The model has been told once that the tool-call limit is reached.
    limit_told: bool
    #: Why no further read will run ("step_limit" or "time_limit"); the next model turn must answer.
    finish: str | None


@dataclass
class Trace:
    """What one answer read and what it left unread, for the grounding check and the closing note."""
    reads: list[grounding.Read]
    #: Labels of the lookups that were asked for and not run.
    skipped: list[str]
    started: float
    reason: str | None = None


def limit_note(max_calls: int) -> str:
    return (f"not run: this answer has used its {max_calls} tool calls. Write the answer now from what you have "
            "read, and say what you could not check.")


TIME_NOTE = ("not run: this answer is near its time limit. Write the answer now from what you have read, and say "
             "what you could not check.")


def not_checked_note(trace: Trace, max_calls: int) -> str:
    """The closing lines of a partial answer, written by the program: why it stopped and what was not run."""
    if not trace.skipped:
        return ""
    why = (f"its limit of {max_calls} lookups" if trace.reason != "time_limit" else "its time limit")
    shown = list(dict.fromkeys(trace.skipped))
    listed = "; ".join(shown[:8]) + (f"; and {len(shown) - 8} more" if len(shown) > 8 else "")
    n = len(trace.skipped)
    return (f"\n\n**Not checked.** This answer reached {why}. {n} {'lookup was' if n == 1 else 'lookups were'} "
            f"not run: {listed}. What depends on them is not confirmed.")


_BACKTICK_REC_ID = re.compile(r"`((?:provrec|provwork|provstop|evclaim|provactor|actor|person|org|collection|sale_event|archival_unit):[^`\s,;]+)`")


def citations(text: str) -> list[str]:
    seen: dict[str, None] = {}
    for group in CITATION.findall(text or ""):
        for part in re.split(r"\s*[;,]\s*", group):
            seen.setdefault(part.strip().rstrip(".)"), None)
    for bt in _BACKTICK_REC_ID.findall(text or ""):
        seen.setdefault(bt.strip().rstrip(".)"), None)
    return list(seen)


def build_messages(system: str, history: list[dict[str, Any]], question: str, view: dict | None) -> list[dict]:
    """The history is sent whole: the HTTP route refuses one that is too long rather than cutting it."""
    msgs: list[dict[str, Any]] = [{"role": "system", "content": system}]
    for turn in history:
        if turn.get("role") in ("user", "assistant") and isinstance(turn.get("content"), str) and turn["content"].strip():
            msgs.append({"role": turn["role"], "content": turn["content"]})
    block = view_block(view)
    msgs.append({"role": "user", "content": f"{block}\n\n{question}" if block else question})
    return msgs


def build_graph(model: ChatModel, toolbox: Toolbox, ledger: Ledger, cfg: ChatConfig, known: Any,
                conversation: str, prices: Prices, meter: Meter, *, trace: Trace | None = None,
                plan: routing.Plan | None = None, memory: Memory | None = None, remembered: Conversation | None = None,
                view_tools: bool = False):
    specs = toolbox.specs
    view_names: frozenset[str] = frozenset()
    trace = trace or Trace([], [], time.perf_counter())
    wrap_up_at = trace.started + cfg.answer_timeout_s * cfg.wrap_up_fraction
    models: dict[str | None, Any] = {}

    def model_for(calls: int) -> Any:
        """The model at this turn's reasoning effort (one effort unless the strategy is "routed")."""
        if plan is None or plan.strategy == "fixed" or not hasattr(model, "with_effort"):
            return model
        effort = plan.effort_at(calls)
        if effort not in models:
            models[effort] = model.with_effort(effort)
        return models[effort]

    async def call_model(state: AgentState) -> dict[str, Any]:
        write = get_stream_writer()
        # Reserve the most this call can cost; the hold says how many output tokens that leaves.
        hold = ledger.reserve(answer_spent=meter.spent, input_usd=prices.prompt_usd(state["messages"], specs),
                              output_usd_per_token=prices.output_per_token, max_tokens=cfg.max_output_tokens,
                              min_tokens=cfg.min_output_tokens, conversation=conversation)
        reconciled = False
        turn: Turn | None = None
        last = bool(state.get("finish"))
        # The last turn may not ask for another read: it is the answer.
        extra = {"tool_choice": "none"} if last else {}
        try:
            write({"type": "thinking"})
            async for item in model_for(state["calls"]).stream(state["messages"], specs, max_tokens=hold.max_tokens, **extra):
                if isinstance(item, str):
                    write({"type": "token", "text": item})
                else:
                    turn = item
            cost = turn.usage.get("cost") if turn is not None else None
            if isinstance(cost, bool) or not isinstance(cost, (int, float)) or cost < 0:
                raise SpendUnknown("the model response carried no cost")
            meter.calls.append(call_line(ledger.settle(hold, float(cost), conversation=conversation, model=model.model,
                                                       usage=turn.usage, answer=meter.answer)))
            reconciled = True
            meter.spent += float(cost)
            if cost > hold.amount + 1e-9:
                log.warning("ask: a model call cost $%.4f, above its $%.4f reservation; check the configured prices "
                            "(conversation=%s)", cost, hold.amount, conversation)
        except ProviderError as e:
            if not e.started:  # the provider never took the call, so it cost nothing
                ledger.release(hold)
                reconciled = True
            raise
        finally:
            if not reconciled:
                # Cancelled, dropped mid-answer, or no cost reported: the spend is unknown, so count all of it.
                meter.calls.append(call_line(ledger.settle(hold, hold.amount, conversation=conversation, model=model.model,
                                                           estimated=True, answer=meter.answer)))
                meter.spent += hold.amount
        if last and turn.tool_calls:
            # Told to answer and still asking: there is nothing more to give it.
            if not turn.content.strip():
                raise StepLimit(f"the agent needed more than {cfg.max_calls} tool calls")
            turn.tool_calls = []
        if turn.tool_calls and turn.content:
            write({"type": "discard_text"})  # interim text before tool calls is not the answer
        if not turn.tool_calls and turn.finish_reason == "length":
            raise OutputLimit("the answer reached the output limit")
        return {"messages": [*state["messages"], turn.message()], "tool_calls": turn.tool_calls}

    async def run_tools(state: AgentState) -> dict[str, Any]:
        write = get_stream_writer()
        pending = state["tool_calls"]
        room = cfg.max_calls - state["calls"]
        over = len(pending) > room
        finish: str | None = None
        note = limit_note(cfg.max_calls)
        if time.perf_counter() >= wrap_up_at:
            room, finish, note = 0, "time_limit", TIME_NOTE
        elif over and state.get("limit_told"):
            room, finish = 0, "step_limit"   # told once already: nothing more is run, the next turn answers
        if finish or over:
            trace.reason = trace.reason or finish or "step_limit"
        results: list[str] = [""] * len(pending)
        graph_calls: list[tuple[int, str, str, dict]] = []
        for n, tc in enumerate(pending):
            name = tc["function"]["name"]
            step_id = f"s{state['calls'] + n + 1}"
            try:
                args = json.loads(tc["function"].get("arguments") or "{}")
                if not isinstance(args, dict):
                    raise ValueError
            except ValueError:
                args = None
            if n >= room:   # past the limit: not run, and the model is told to answer
                results[n] = note
                label = f"Change the view ({name})" if name in view_names else \
                    steps.label(name, args) if args is not None else f"Called {name}"
                trace.skipped.append(label)
                write({"type": "step", "id": step_id, "kind": "tool", "tool": name,
                       "label": f"Not run: {label}", "status": "error", "ms": 0, "skipped": True})
                continue
            if args is None:
                results[n] = "invalid JSON arguments"
                write({"type": "step", "id": step_id, "kind": "tool", "tool": name, "label": f"Called {name}",
                       "status": "error", "ms": 0})
                continue
            graph_calls.append((n, step_id, name, args))

        # Graph reads in one turn are independent: run them side by side, a few at a time.
        gate = asyncio.Semaphore(PARALLEL_READS)

        async def read(n: int, step_id: str, name: str, args: dict) -> None:
            label = steps.label(name, args)
            kept = memory.get(remembered, name, args) if memory is not None and remembered is not None else None
            if kept is not None:    # this conversation has read exactly this before
                text, is_error, ms = kept, False, 0
                write({"type": "step", "id": step_id, "kind": "tool", "tool": name, "label": label, "status": "done",
                       "ms": 0, "cached": True})
            else:
                async with gate:
                    write({"type": "step", "id": step_id, "kind": "tool", "tool": name, "label": label, "status": "running"})
                    t0 = time.perf_counter()
                    text, is_error = await toolbox.call(name, args)
                    ms = round((time.perf_counter() - t0) * 1000)
                if not is_error and memory is not None and remembered is not None:
                    memory.put(remembered, name, args, text)
            # The check of the finished answer reads the whole reply; the model gets it cut to the cap.
            full = text
            text = cap_reply(text, cfg.tool_reply_cap_bytes)
            results[n] = text
            trace.reads.append(grounding.Read(name, args, full, is_error))
            if kept is None:
                write({"type": "step", "id": step_id, "kind": "tool", "tool": name, "label": label,
                       "status": "error" if is_error else "done", "ms": ms})

        await asyncio.gather(*(read(*c) for c in graph_calls))
        out = [*state["messages"], *({"role": "tool", "tool_call_id": tc["id"], "content": results[n]}
                                     for n, tc in enumerate(pending))]
        return {"messages": out, "calls": state["calls"] + min(len(pending), max(room, 0)), "tool_calls": [],
                "limit_told": bool(state.get("limit_told")) or over or bool(finish),
                "finish": finish or state.get("finish")}

    graph = StateGraph(AgentState)
    graph.add_node("model", call_model)
    graph.add_node("tools", run_tools)
    graph.add_edge(START, "model")
    graph.add_conditional_edges("model", lambda s: "tools" if s["tool_calls"] else END, ["tools", END])
    graph.add_edge("tools", "model")
    return graph.compile()


def _root(e: BaseException) -> BaseException:
    while isinstance(e, BaseExceptionGroup) and len(e.exceptions) == 1:
        e = e.exceptions[0]
    if isinstance(e, BaseExceptionGroup):
        for sub in e.exceptions:
            if not isinstance(sub, asyncio.CancelledError):
                return _root(sub)
    return e


def error_event(e: BaseException) -> dict[str, Any]:
    e = _root(e)
    if isinstance(e, BudgetExceeded):
        if e.scope == "day":
            msg = "Ask has reached today's spending limit. It will answer again after midnight UTC."
        elif e.scope == "reader":
            msg = "You have reached your own spending limit for today. Ask will answer you again after midnight UTC."
        else:
            msg = "This answer reached its spending limit before it finished. Ask a narrower question."
        return {"type": "error", "code": f"budget_{e.scope}", "message": msg, "detail": str(e)}
    if isinstance(e, McpUnavailable):
        return {"type": "error", "code": "mcp_down", "message": "The graph service is not reachable, so Ask cannot read the graph. Try again shortly.",
                "detail": str(e)[:300]}
    if isinstance(e, NoCredit):
        return {"type": "error", "code": "no_credit", "message": "The language model's account has no credit, so it did not answer.",
                "detail": str(e)[:300]}
    if isinstance(e, ProviderError):
        return {"type": "error", "code": "provider", "message": "The language model did not answer.", "detail": str(e)[:300]}
    if isinstance(e, SpendUnknown):
        return {"type": "error", "code": "provider", "message": "The model provider did not report the cost of a call, so Ask stopped.",
                "detail": str(e)}
    if isinstance(e, StepLimit):
        return {"type": "error", "code": "step_limit", "message": "The question needed more graph reads than one answer allows. Ask a narrower question.",
                "detail": str(e)}
    if isinstance(e, OutputLimit):
        return {"type": "error", "code": "output_limit", "message": "The answer was cut off at the length limit. Ask a narrower question.",
                "detail": str(e)}
    if isinstance(e, TimeoutError):
        return {"type": "error", "code": "timeout", "message": "The answer took longer than the time limit.", "detail": str(e)}
    return {"type": "error", "code": "internal", "message": "Ask failed.", "detail": f"{type(e).__name__}: {e}"[:300]}


def given_texts(question: str, history: list[dict], view: dict | None) -> list[str]:
    """What the reader handed the answer: the question, the view and the reader's earlier messages.

    An earlier *answer* is not among them (what it cited counts only if a read returned it), and neither is
    the prompt: the ids it shows are examples, and a period id taken from it comes back in the reply of
    whichever read used it.
    """
    return [question, json.dumps(view, ensure_ascii=False) if view else "",
            *(t["content"] for t in history if t.get("role") == "user" and isinstance(t.get("content"), str))]


async def answer(question: str, *, history: list[dict], view: dict | None, conversation: str,
                 model: ChatModel, toolbox_factory, ledger: Ledger, cfg: ChatConfig, known: Any = None,
                 generation: str, prices: Prices, memory: Memory | None = None,
                 memory_key: str | None = None, system=system_prompt,
                 view_tools: bool = False) -> AsyncIterator[dict[str, Any]]:
    """Answer one question, yielding events. Never raises for an answer's own failure: it yields an ``error``.

    Cancelling the surrounding task (the reader closed the request) is not a
    failure of the answer: it stops the model call and propagates.

    ``system`` writes the system prompt from the generation and the graph server's instructions.
    ``view_tools`` false offers the graph tools only. Every answer has an id (``answer`` in ``start``),
    and ``done`` and ``error`` carry ``spend``: the cost, and each model call with its tokens and cost.
    """
    t0 = time.perf_counter()
    plan = routing.plan(question, view, cfg)
    meter = Meter(answer=uuid.uuid4().hex[:16])
    yield {"type": "start", "conversation": conversation, "generation": generation, "model": model.model,
           "strategy": plan.strategy, "route": plan.route, "effort": plan.effort, "answer": meter.answer}
    final: dict[str, Any] = {}
    trace = Trace([], [], t0)
    remembered = memory.conversation(memory_key or conversation, generation) if memory is not None else None
    try:
        ledger.check_day()
        async with asyncio.timeout(cfg.answer_timeout_s):
            async with toolbox_factory() as toolbox:
                graph = build_graph(model, toolbox, ledger, cfg, known, conversation, prices, meter, trace=trace,
                                    plan=plan, memory=memory, remembered=remembered, view_tools=view_tools)
                state: AgentState = {"messages": build_messages(system(generation, toolbox.instructions), history,
                                                                question, view),
                                     "calls": 0, "tool_calls": [], "limit_told": False, "finish": None}
                async for mode, chunk in graph.astream(state, stream_mode=["custom", "values"],
                                                       config={"recursion_limit": 2 * cfg.max_calls + 10}):
                    if mode == "custom":
                        yield chunk
                    else:
                        final = chunk
    except Exception as e:  # noqa: BLE001 - every failure becomes a reader-facing error event
        ev = error_event(e)
        ev.update(cost=round(meter.spent, 6), calls=final.get("calls", 0), spend=meter.spend(),
                  ms=round((time.perf_counter() - t0) * 1000))
        if trace.skipped:
            ev["not_run"] = list(dict.fromkeys(trace.skipped))[:20]
        yield ev
        return
    text = final["messages"][-1].get("content") or ""
    if not text.strip():
        yield {"type": "error", "code": "empty", "message": "The model returned no answer. Try again.",
               "cost": round(meter.spent, 6), "calls": final["calls"], "ms": round((time.perf_counter() - t0) * 1000),
               "spend": meter.spend()}
        return
    if trace.reads and all(r.is_error and r.text.startswith(UNREACHABLE) for r in trace.reads):
        # Every read failed because the graph server could not be reached (it went down, or now offers a tool
        # this Ask must not be served). Whatever the model wrote rests on no record: say what happened instead.
        ev = error_event(McpUnavailable(trace.reads[-1].text))
        ev.update(cost=round(meter.spent, 6), calls=final["calls"], ms=round((time.perf_counter() - t0) * 1000),
                  spend=meter.spend())
        yield ev
        return
    closing = not_checked_note(trace, cfg.max_calls)
    if closing:
        text += closing
        yield {"type": "token", "text": closing}
    done: dict[str, Any] = {"type": "done", "answer": text, "citations": citations(text), "generation": generation,
                            "cost": round(meter.spent, 6), "calls": final["calls"],
                            "ms": round((time.perf_counter() - t0) * 1000), "route": plan.route, "spend": meter.spend()}
    if trace.skipped:
        done["partial"] = {"reason": trace.reason or "step_limit", "not_run": list(dict.fromkeys(trace.skipped))[:20]}
    failed = [steps.label(r.tool, r.args) for r in trace.reads if r.is_error]
    if failed:
        done["failed_lookups"] = len(failed)
    try:
        if cfg.grounding or remembered is not None:
            read = grounding.evidence(trace.reads, [])     # made once: replies can be large
            if cfg.grounding:
                ev = grounding.with_given(read, given_texts(question, history, view),
                                          earlier_ids=remembered.ids if remembered else None,
                                          earlier_numbers=remembered.numbers if remembered else None)
                done["grounding"] = grounding.check(text.removesuffix(closing) if closing else text, ev)
            if remembered is not None:
                ids, numbers = grounding.retrieved(read)
                remembered.ids |= ids
                remembered.numbers |= numbers
    except Exception:  # noqa: BLE001 - the check is a service to the reader; its failure must not cost the answer
        log.exception("ask: the grounding check failed (conversation=%s)", conversation)
        done.pop("grounding", None)
    yield done
