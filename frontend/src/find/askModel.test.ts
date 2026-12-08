// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from "vitest";
import { AskStore } from "../chat/store";
import type { ChatConfig, ChatEvent, Spend } from "../chat/types";
import { ASK_STORE_KEY, askConversation, askState, askUrl, canRetry, citedKind, citedRows, conversationTitle, isAskPath, kindWord, meterLine, money, numberCitations,
  problemText, problemTitle, savedRows, spendLine, stepNote, tokens, whenWords } from "./askModel";
import { layoutOf, pageOf } from "./placesModel";

const config = (over: Partial<ChatConfig> = {}): ChatConfig => ({
  generation: "okg:provenance:branch:default:gen:20261110T151453000000Z:0123456789ab", enabled: true, reason: null, model: "gpt-6-luna",
  reasoning_effort: null, access: "open", available: true, unavailable_reason: null, starters: [{ id: "a", question: "Which records?" }],
  budget: { day_spent_usd: 0.0123, day_cap_usd: 5, answer_cap_usd: 0.5, available: true }, kb: "provenance", operators_only: true, ...over,
});

describe("the address of Ask", () => {
  it("is a page of Art provenance's own layout", () => {
    expect(isAskPath("/provenance/ask")).toBe(true);
    expect(isAskPath("/provenance/ask/")).toBe(true);
    expect(isAskPath("/provenance/asking")).toBe(false);
    expect(pageOf("/provenance/ask")).toBe("ask");
    expect(layoutOf("/provenance/ask", "map")).toBe("new");
  });
  it("names the conversation in hand", () => {
    expect(askUrl()).toBe("/provenance/ask");
    expect(askUrl("k3j2-a_1")).toBe("/provenance/ask?c=k3j2-a_1");
    expect(askConversation("?c=k3j2-a_1")).toBe("k3j2-a_1");
    expect(askConversation("")).toBe("");
    expect(askConversation("?c=../../etc")).toBe("");
  });
});

describe("citations become numbers", () => {
  it("numbers records in order of first mention and keeps a record's number", () => {
    const got = numberCitations("A card states it [card:12345]. Two agree [wikidata:Q42; card:12345], a third differs [museum:nga:1937.1.2].");
    expect(got.ids).toEqual(["card:12345", "wikidata:Q42", "museum:nga:1937.1.2"]);
    expect(got.text).toBe("A card states it [1](#cite=card%3A12345). Two agree [2](#cite=wikidata%3AQ42)[1](#cite=card%3A12345), a third differs [3](#cite=museum%3Anga%3A1937.1.2).");
  });
  it("leaves code, Markdown links and plain brackets as written", () => {
    const text = "See `[card:1]` and [the page](https://example.org) and [sic].";
    expect(numberCitations(text)).toEqual({ text, ids: [] });
  });
  it("lists each cited record once, with a file page only when the public records hold it", () => {
    const ids = ["card:12345", "nepip:mfa|1", "sale_lot:a/b"];
    expect(citedRows(ids, null).map(r => [r.n, r.id, r.href, r.title, r.answered])).toEqual([[1, "card:12345", null, "", false], [2, "nepip:mfa|1", null, "", false], [3, "sale_lot:a/b", null, "", false]]);
    const rows = citedRows(ids, { "card:12345": { title: "Bildnis eines Mannes", artist: "Cranach", kind: "card" }, "sale_lot:a/b": { title: null, artist: null, kind: "sale_lot" } },
      { ids: { cited: 3, not_checked: ["nepip:mfa|1"] }, numbers: { stated: 0, not_checked: [], derived: [] }, ok: false });
    expect(rows[0]).toEqual({ n: 1, id: "card:12345", shown: "card:12345", title: "Bildnis eines Mannes", artist: "Cranach", kind: "Property card", href: "/provenance/file/card:12345", answered: true, unchecked: false });
    expect(rows[1]).toMatchObject({ n: 2, href: null, title: "", kind: "", answered: true, unchecked: true });
    expect(rows[2]).toMatchObject({ title: "Untitled", kind: "Auction lot", href: "/provenance/file/sale_lot:a/b" });
  });
  it("words a record kind as a registrar would, and shows an unknown one as it is named", () => {
    expect(kindWord("notice")).toBe("French notice");
    expect(kindWord("lost_object")).toBe("Lost object");
  });
});

describe("spend is itemised", () => {
  const spend: Spend = { answer: "0123456789abcdef", cost: 0.00038, tokens_in: 6500, tokens_out: 100,
    calls: [{ model: "gpt-6-luna", tokens_in: 3000, tokens_out: 40, cost: 0.00032 }, { model: "gpt-6-luna", tokens_in: 3500, tokens_out: 60, cached_tokens: 3000, cost: 0.00006 }] };
  it("says calls, tokens and cost in one line", () => {
    expect(spendLine(spend)).toBe("2 model calls · 6,500 tokens in · 100 out · $0.00038");
    expect(spendLine({ ...spend, calls: [spend.calls[0]], tokens_in: 3000, tokens_out: 40, cost: 0.012 })).toBe("1 model call · 3,000 tokens in · 40 out · $0.012");
  });
  it("marks a total that holds an estimated call as an upper bound", () => {
    expect(spendLine({ ...spend, cost: 0.5, calls: [...spend.calls, { model: "gpt-6-luna", tokens_in: null, tokens_out: null, cost: 0.4996, estimated: true }] }))
      .toBe("3 model calls · 6,500 tokens in · 100 out · $0.50 at most");
  });
  it("writes money at the precision its size needs, and a dash for a count the provider did not report", () => {
    expect([0, 0.00004, 0.0042, 0.012, 0.5, 1.25, 12].map(money)).toEqual(["$0", "$0.00004", "$0.0042", "$0.012", "$0.50", "$1.25", "$12.00"]);
    expect([tokens(1234567), tokens(0), tokens(null), tokens(undefined)]).toEqual(["1,234,567", "0", "–", "–"]);
  });
  it("names today's spend against the limits", () => {
    expect(meterLine(config())).toBe("gpt-6-luna · $0.012 of $5.00 spent today · at most $0.50 an answer");
  });
});

describe("what the page says when Ask cannot answer", () => {
  it("tells loading, unreachable, not set up, no credit, and locked apart", () => {
    expect(askState(null, "")).toEqual({ kind: "loading" });
    expect(askState(null, "The Atlas service could not be reached.")).toEqual({ kind: "unreachable", text: "The Atlas service could not be reached. Records, Review, Places and Sources work without it." });
    const off = askState(config({ enabled: false, reason: "Ask is not configured on this server." }), "");
    expect(off.kind).toBe("off");
    expect(off).toHaveProperty("text", expect.stringContaining("a key for the language model"));
    expect(askState(config({ available: false, unavailable_reason: "The language model behind Ask has run out of credit, so it cannot answer questions for now." }), ""))
      .toEqual({ kind: "resting", text: "The language model behind Ask has run out of credit, so it cannot answer questions for now. Records, Review, Places and Sources work without it." });
    expect(askState(config({ access: "required" }), "")).toEqual({ kind: "locked" });
    expect(askState(config(), "")).toEqual({ kind: "ready" });
    // A page that had a configuration keeps it when a later read fails.
    expect(askState(config(), "The Atlas service could not be reached.")).toEqual({ kind: "ready" });
  });
  it("gives each way an answer can stop a plain heading", () => {
    expect(problemTitle("unavailable")).toBe("The language model has no credit");
    expect(problemTitle("mcp_down")).toBe("The graph's tool service could not be reached");
    expect(problemTitle("incomplete")).toBe("The connection dropped before the answer finished");
    expect(problemTitle("disabled")).toBe("Ask is not set up on this server");
    expect(problemTitle("something_new")).toBe("Ask failed");
  });
  it("offers to ask again only when that could help", () => {
    expect(["mcp_down", "provider", "network", "incomplete", "timeout"].every(canRetry)).toBe(true);
    expect(["unavailable", "no_credit", "budget_day", "disabled", "rate_limited", "access_required"].some(canRetry)).toBe(false);
  });
  it("says the text on screen is unfinished when the connection dropped mid-answer", () => {
    const dropped = "The connection to the Atlas service dropped before the answer finished.";
    expect(problemText("network", dropped, true)).toBe(`${dropped} The text above is unfinished.`);
    expect(problemText("network", dropped, false)).toBe(dropped);
    expect(problemText("mcp_down", "The graph service is not reachable.", true)).toBe("The graph service is not reachable.");
  });
});

describe("lookups and kept conversations", () => {
  it("says what became of a lookup", () => {
    const step = { id: "s1", kind: "tool" as const, label: "Searched records: Haberstock" };
    expect(stepNote({ ...step, status: "running" })).toBe("running");
    expect(stepNote({ ...step, status: "done", ms: 340 })).toBe("340 ms");
    expect(stepNote({ ...step, status: "done", ms: 2140 })).toBe("2.1 s");
    expect(stepNote({ ...step, status: "done", ms: 0, cached: true })).toBe("already read");
    expect(stepNote({ ...step, status: "error", ms: 12 })).toBe("refused");
    expect(stepNote({ ...step, status: "error", skipped: true })).toBe("not run");
  });
  it("titles a conversation by its first question, on one line", () => {
    expect(conversationTitle("Which  records\nstate it?")).toBe("Which records state it?");
    const long = conversationTitle("Which museum records name Karl Haberstock in their ownership history, and what does each of them say about him and his firm?");
    expect(long.length).toBeLessThanOrEqual(91);
    expect(long.endsWith("…")).toBe(true);
    expect(long).not.toMatch(/\s…$/);
  });
  it("says when a conversation was last added to", () => {
    const now = new Date(2026, 10, 11, 15, 0).getTime();
    expect(whenWords(new Date(2026, 10, 11, 9, 5).getTime(), now)).toBe("09:05");
    expect(whenWords(new Date(2026, 10, 3, 9, 5).getTime(), now)).toBe("3 Nov");
    expect(whenWords(new Date(2025, 11, 30, 9, 5).getTime(), now)).toBe("30 Dec 2025");
    expect(whenWords(0, now)).toBe("");
  });
});

describe("the store, used a second time for Art provenance", () => {
  beforeEach(() => localStorage.clear());
  const done = (answer: string): ChatEvent => ({ type: "done", answer, citations: ["card:12345"], generation: "g", cost: 0.0004, calls: 1, ms: 900,
    spend: { answer: "0123456789abcdef", cost: 0.0004, tokens_in: 3000, tokens_out: 40, calls: [{ model: "gpt-6-luna", tokens_in: 3000, tokens_out: 40, cost: 0.0004 }] } });

  it("keeps its conversations under its own key, apart from the Ancient world's, and lists them by title", async () => {
    const bodies: string[] = [];
    const store = new AskStore({ key: ASK_STORE_KEY, stream: async (body, onEvent) => {
      bodies.push(body.question);
      onEvent({ type: "start", conversation: body.conversation, generation: "g", model: "gpt-6-luna", answer: "0123456789abcdef" });
      onEvent({ type: "step", id: "s1", kind: "tool", tool: "search", label: "Searched records: Haberstock", status: "done", ms: 120 });
      onEvent(done("One card states it [card:12345]."));
    } });
    expect(store.getState().saved).toEqual([]);
    store.send("Which records name Haberstock?", null);
    await Promise.resolve();
    const first = store.getState().conversation;
    const reply = store.getState().messages[1];
    expect(reply.status).toBe("done");
    expect(reply.steps[0]).toMatchObject({ tool: "search", label: "Searched records: Haberstock", ms: 120 });
    expect(reply.spend?.calls).toHaveLength(1);
    expect(store.getState().saved).toMatchObject([{ id: first, title: "Which records name Haberstock?", answers: 1 }]);
    expect(Object.keys(localStorage).every(k => k.startsWith(ASK_STORE_KEY))).toBe(true);
    expect(new AskStore().getState().saved).toEqual([]);          // the Ancient world's store sees none of it
    store.reset();
    store.send("A second question", null);
    await Promise.resolve();
    expect(store.getState().saved.map(s => s.title)).toEqual(["A second question", "Which records name Haberstock?"]);
    expect(savedRows(store.getState().saved, Date.now()).map(r => r.answers)).toEqual([1, 1]);
    // A new page finds them, reopens one with its spend, and can drop one.
    const again = new AskStore({ key: ASK_STORE_KEY });
    expect(again.getState().saved).toHaveLength(2);
    expect(again.load(first)).toBe(true);
    expect(again.getState().messages[1].spend?.answer).toBe("0123456789abcdef");
    again.forget(first);
    expect(again.getState().saved.map(s => s.title)).toEqual(["A second question"]);
    expect(again.getState().messages).toEqual([]);
    expect(again.load(first)).toBe(false);
  });

  it("keeps what an answer spent when it fails, and says the connection dropped when it does", async () => {
    const failed = new AskStore({ key: ASK_STORE_KEY, stream: async (_b, onEvent) => {
      onEvent({ type: "error", code: "mcp_down", message: "The graph service is not reachable, so Ask cannot read the graph. Try again shortly.", cost: 0.0004,
        spend: { answer: "fedcba9876543210", cost: 0.0004, tokens_in: 3000, tokens_out: 40, calls: [{ model: "gpt-6-luna", tokens_in: 3000, tokens_out: 40, cost: 0.0004 }] } });
    } });
    failed.send("q", null);
    await Promise.resolve();
    expect(failed.getState().messages[1]).toMatchObject({ status: "error", error: { code: "mcp_down" }, spend: { answer: "fedcba9876543210" } });
    const dropped = new AskStore({ key: ASK_STORE_KEY, stream: async (_b, onEvent) => {
      onEvent({ type: "token", text: "One card" });
      throw new TypeError("network error");
    } });
    dropped.send("q", null);
    await Promise.resolve(); await Promise.resolve();
    const reply = dropped.getState().messages[1];
    expect(reply).toMatchObject({ status: "error", text: "One card", error: { code: "network", message: "The connection to the Atlas service dropped before the answer finished." } });
    expect(problemText(reply.error!.code, reply.error!.message, !!reply.text)).toMatch(/unfinished\.$/);
    const cut = new AskStore({ key: ASK_STORE_KEY, stream: async (_b, onEvent) => { onEvent({ type: "token", text: "One" }); } });
    cut.send("q", null);
    await Promise.resolve(); await Promise.resolve();
    expect(cut.getState().messages[1].error?.code).toBe("incomplete");
  });
});

describe("a graph id is shown and linked by the record page's own id", () => {
  it("links to the id the service names, and shows it in place of the graph's long id", () => {
    const graph = "compliance:provenance:item:wartime_provenance:property_card:munich%3A10030:card%3A167446489:252ba7284f786fd2";
    const rows = citedRows([graph, "docver:provenance:nga%3A4649:record"], { [graph]: { file: "card:167446489", title: "St. Trinity", artist: null, kind: "card" } });
    expect(rows[0]).toMatchObject({ id: graph, shown: "card:167446489", href: "/provenance/file/card:167446489", title: "St. Trinity", kind: "Property card" });
    expect(rows[1]).toMatchObject({ shown: "docver:provenance:nga%3A4649:record", href: null, answered: true });
    // The answer's text cites the graph id; its number is the same record.
    expect(numberCitations(`The card states it [${graph}].`).ids).toEqual([graph]);
  });
});

describe("a citation of a part of a record says so", () => {
  it("names the part and the record it is in, and the record's kind alone when the record itself is cited", () => {
    expect(citedKind({ title: "x", artist: null, kind: "card" })).toBe("Property card");
    expect(citedKind({ title: "x", artist: null, kind: "card", part: "dealer_mention" })).toBe("Name found in the ownership text, in: Property card");
    expect(citedKind({ title: "x", artist: null, kind: "notice", part: "notice_number" })).toBe("Number stated, in: French notice");
    expect(citedKind({ title: "x", artist: null, kind: "museum", part: "ownership_event" })).toBe("Ownership step, in: Museum record");
    expect(citedKind({ title: "x", artist: null, kind: "museum", part: "something_new" })).toBe("Something new, in: Museum record");
  });
});
