/**
 * Ask: a question in words, answered from the provenance graph by an agent that reads it through the graph's own
 * tools and cites each record it used. The kept conversations are listed at the left, as findings are in Review; the
 * conversation in hand is beside them. Each answer shows the lookups it made, the records it cites by number, and
 * what it cost, call by call. The conversation's logic is the Ancient world's (chat/store, chat/stream); only the
 * address it talks to and the look are this page's.
 */
import { createContext, useCallback, useContext, useEffect, useId, useMemo, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from "react";
import { AssistantRuntimeProvider, MessagePrimitive, ThreadPrimitive, useAuiState, useExternalStoreRuntime, type ThreadMessageLike } from "@assistant-ui/react";
import { MarkdownTextPrimitive } from "@assistant-ui/react-markdown";
import remarkGfm from "remark-gfm";
import { citeIdFromHref, markUnchecked, shortGeneration, UNCHECKED_PREFIX } from "../chat/citations";
import { AskStore, useAsk } from "../chat/store";
import { fetchChatConfig, sendAccessCode, streamAsk } from "../chat/stream";
import type { ChatConfig, ChatMessage, Grounding, Spend } from "../chat/types";
import { ASK_API, ASK_STORE_KEY, askConversation, askState, askUrl, canRetry, citedRows, meterLine, money, numberCitations, problemText, problemTitle,
  savedRows, spendLine, stepNote, tokens, type CitedRow, type Held } from "./askModel";
import { EMPTY_FIND, findUrl } from "./findModel";
import { Empty, ListHead } from "./parts";
import { openAuthModal, useAuth } from "./authStore";
import { PvHeader } from "./PvHeader";
import { NAV_EVENT } from "./router";
import "./find.css";

/** This page's conversations: kept apart from the Ancient world's, synced per user when signed in. */
export const provenanceAsk = new AskStore({
  key: ASK_STORE_KEY,
  remoteBase: "/api/atlas/provenance/ask/conversations",
  stream: (body, onEvent, signal) => streamAsk(body, onEvent, signal, ASK_API),
});

const StoreContext = createContext<AskStore>(provenanceAsk);
/** For the answer being drawn: its cited rows by id, and what the server could not check. */
const CitedContext = createContext<{ rows: Map<string, CitedRow>; grounding?: Grounding }>({ rows: new Map() });

/** How many cited ids one request may ask about (the service's MAX_CITED). */
const CITED_BATCH = 60;
const held = new Map<string, Held | null>();
/** Forget what was read about cited records (tests start from an empty page). */
export const forgetCited = () => held.clear();
/** What the public records hold for each cited id; null until the service has answered for all of them. */
function useCited(ids: string[]): Record<string, Held> | null {
  const [, bump] = useState(0);
  const key = ids.join("\n");
  useEffect(() => {
    const missing = ids.filter(id => !held.has(id));
    if (!missing.length) return;
    let live = true;
    // The service answers for at most CITED_BATCH ids at a time, and says which ids it answered for.
    for (let i = 0; i < missing.length; i += CITED_BATCH) {
      const query = missing.slice(i, i + CITED_BATCH).map(id => `id=${encodeURIComponent(id)}`).join("&");
      fetch(`${ASK_API}/cited?${query}`, { headers: { Accept: "application/json" } })
        .then((r): Promise<{ records: Record<string, Held>; asked: string[] } | null> => r.ok ? r.json() : Promise.resolve(null))
        .catch(() => null)
        // An answer that did not come is not "not held": those ids stay unknown, and are asked for again next time.
        .then(got => { if (!got) return; for (const id of got.asked) held.set(id, got.records[id] ?? null); if (live) bump(n => n + 1); });
    }
    return () => { live = false; };
    // `ids` is named by `key`.
  }, [key]);
  if (ids.some(id => !held.has(id))) return null;
  return Object.fromEntries(ids.flatMap(id => { const h = held.get(id); return h ? [[id, h]] : []; }));
}

const convert = (m: ChatMessage): ThreadMessageLike => ({
  id: m.id, role: m.role, content: m.text ? [{ type: "text", text: m.text }] : [],
  ...(m.role === "assistant" ? { status: m.status === "running" ? { type: "running" } : m.status === "error" ? { type: "incomplete", reason: "error" } : { type: "complete", reason: "stop" } } : {}),
});

function useElapsed(startedAt: number | undefined, running: boolean): number | null {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!running || !startedAt) return;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [running, startedAt]);
  return running && startedAt ? Math.max(0, Math.round((now - startedAt) / 1000)) : null;
}
const clock = (s: number) => s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, "0")} s`;

export function AskPage({ store = provenanceAsk }: { store?: AskStore }) {
  const messages = useAsk(s => s.messages, store);
  const running = useAsk(s => s.running, store);
  const conversation = useAsk(s => s.conversation, store);
  const saved = useAsk(s => s.saved, store);
  const [config, setConfig] = useState<ChatConfig | null>(null);
  const [configError, setConfigError] = useState("");
  const [lost, setLost] = useState("");
  const [text, setText] = useState(() => (new URLSearchParams(location.search).get("q") || "").trim());
  const box = useRef<HTMLTextAreaElement>(null);
  const scroll = useRef<HTMLDivElement>(null);
  const auth = useAuth();

  const loadConfig = useCallback((signal?: AbortSignal) => fetchChatConfig(signal, ASK_API)
    .then(c => { setConfig(c); setConfigError(""); store.setLimits(c.limits); })
    .catch((e: Error) => { if (e.name !== "AbortError") setConfigError(e.message); }), [store]);
  useEffect(() => {
    const c = new AbortController();
    void loadConfig(c.signal);
    return () => c.abort();
  }, [loadConfig, auth.authenticated, auth.user?.id]);
  useEffect(() => { store.setVisible(true); return () => store.setVisible(false); }, [store]);
  useEffect(() => { document.title = "Ask · Verso"; }, []);

  useEffect(() => {
    store.setRemoteSync(auth.authenticated);
  }, [store, auth.authenticated, auth.user?.id]);

  // The address names the conversation in hand, so a kept one can be linked to and Back returns to the one before.
  const open = useCallback((id: string) => {
    if (!id) { store.reset(); setLost(""); return; }
    if (store.load(id)) {
      setLost("");
      return;
    }
    void store.loadAsync(id).then(ok => setLost(ok ? "" : id));
  }, [store]);
  useEffect(() => {
    const sync = () => {
      open(askConversation(location.search));
      const prefill = (new URLSearchParams(location.search).get("q") || "").trim();
      if (prefill) setText(prefill);
    };
    sync();
    addEventListener("popstate", sync);
    addEventListener(NAV_EVENT, sync);
    return () => { removeEventListener("popstate", sync); removeEventListener(NAV_EVENT, sync); };
  }, [open]);
  const go = (id: string) => { history.pushState(null, "", askUrl(id)); open(id); box.current?.focus(); };

  // Once an answer ends, the spend line and the access state may have changed.
  const last = messages[messages.length - 1];
  const settled = last?.role === "assistant" && last.status !== "running" ? last.id : "";
  useEffect(() => { if (settled) void loadConfig(); }, [settled, loadConfig]);

  // Keep the newest line in view while an answer arrives, unless the reader has scrolled up to read.
  const pinned = useRef(true);
  useEffect(() => { const el = scroll.current; if (el && pinned.current) el.scrollTop = el.scrollHeight; });

  const state = askState(config, configError);
  const ready = state.kind === "ready";
  // The box is off until the service says Ask can answer, so the cursor is put in it then, not when the page is drawn.
  useEffect(() => { if (ready && (!document.activeElement || document.activeElement === document.body)) box.current?.focus(); }, [ready]);
  const limit = config?.limits?.question_chars ?? 2000;
  const tooLong = text.length > limit;
  const ask = (question: string) => {
    const q = question.trim();
    if (!q || running || !ready || q.length > limit) return;
    if (!messages.length) history.replaceState(null, "", askUrl(conversation));
    pinned.current = true;
    setLost("");
    store.send(q, null);
    setText("");
  };
  const submit = (e: FormEvent) => { e.preventDefault(); ask(text); };
  const keys = (e: KeyboardEvent<HTMLTextAreaElement>) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); ask(text); } };

  const runtime = useExternalStoreRuntime<ChatMessage>({
    messages, isRunning: running, convertMessage: convert, isDisabled: !ready,
    onNew: async m => ask(m.content.map(p => p.type === "text" ? p.text : "").join("")),
    onCancel: async () => store.cancel(), onReload: async () => store.retry(),
  });
  const rows = useMemo(() => savedRows(saved, Date.now()), [saved]);
  const placeholder = ready ? "Ask about the records: a number, a name, a painting, a sale" : state.kind === "login_required" ? "Sign in to ask a question" : state.kind === "locked" ? "Enter the access code first" : state.kind === "loading" ? "" : state.kind === "off" ? "Ask is not set up on this server" : "Ask cannot answer just now";

  return <StoreContext.Provider value={store}><AssistantRuntimeProvider runtime={runtime}><div className="pv">
    <PvHeader current="ask" />
    <main className="pv-main" id="pv-main">
      <ListHead title="Ask" line="Answers are drawn directly from catalogued provenance records with clickable dossier citations.">
        <button type="button" className="pv-btn" onClick={() => go("")} disabled={!messages.length && !lost}>New conversation</button>
      </ListHead>
      <div className={`pv-body pv-ask-body${rows.length > 0 ? " has-rows" : ""}`}>
        <div className="pv-table pv-ask-kept">
          <table className="pv-ask-table">
            <thead><tr><th>Conversations</th><th className="pv-ask-when">Asked</th></tr></thead>
            <tbody>{rows.map(r => <tr key={r.id} tabIndex={0} className={r.id === conversation && messages.length ? "is-cur" : undefined} aria-current={r.id === conversation && messages.length ? "true" : undefined}
              onClick={() => go(r.id)} onKeyDown={e => { if (e.key === "Enter") go(r.id); }}>
              <td className="pv-title">{r.title}<small>{r.answers === 0 ? "No answer" : r.answers === 1 ? "1 answer" : `${r.answers} answers`}</small></td>
              <td className="pv-ask-when">{r.when}<button type="button" className="pv-link pv-ask-forget" aria-label={`Remove the conversation “${r.title}” from this browser`}
                onClick={e => { e.stopPropagation(); store.forget(r.id); if (r.id === conversation) history.replaceState(null, "", askUrl()); }}>Remove</button></td>
            </tr>)}</tbody>
          </table>
          {!rows.length && <p className="pv-list-note pv-quiet">No conversation yet. Each one is kept in this browser when its first answer ends, and listed here by its first question.</p>}
        </div>
        <section className="pv-ask-thread" aria-label="Conversation">
          <ThreadPrimitive.Root className="pv-ask-root">
            <div className="pv-ask-scroll" ref={scroll} onScroll={e => { const el = e.currentTarget; pinned.current = el.scrollHeight - el.scrollTop - el.clientHeight < 48; }}>
              <div className="pv-ask-column">
                {lost && <Empty title="This browser does not hold that conversation" text="Conversations are kept in the browser they were had in, not on the server. This address names one from another browser, or one that was removed."
                  actions={[{ label: "New conversation", onClick: () => go("") }]} />}
                {!lost && !messages.length && <Opening state={state} config={config} onRetry={() => { setConfigError(""); void loadConfig(); }} onAsk={ask} onUnlocked={() => loadConfig()} />}
                <ThreadPrimitive.Messages components={{ UserMessage: Question, AssistantMessage: Answer }} />
                {messages.length > 0 && state.kind === "locked" && <AccessForm onUnlocked={() => loadConfig()} />}
                {messages.length > 0 && state.kind === "login_required" && <LoginPrompt />}
              </div>
            </div>
            <form className="pv-ask-form" onSubmit={submit}>
              <div className="pv-ask-column">
                <div className={`pv-ask-box${tooLong ? " is-over" : ""}`}>
                  <textarea ref={box} rows={2} aria-label="Question" placeholder={placeholder} value={text} disabled={!ready} autoFocus
                    onChange={e => setText(e.target.value)} onKeyDown={keys} />
                  {running ? <button type="button" className="pv-btn" onClick={() => store.cancel()}>Stop</button>
                    : <button type="submit" className="pv-btn is-primary" disabled={!ready || !text.trim() || tooLong}>Ask</button>}
                </div>
                <p className="pv-meta pv-ask-meter">{tooLong ? `The question is ${text.length.toLocaleString("en-US")} characters long; the limit is ${limit.toLocaleString("en-US")}.`
                  : config?.enabled ? <>{meterLine(config)}{config.generation && <> · graph version of {shortGeneration(config.generation)}</>}</> : " "}</p>
              </div>
            </form>
          </ThreadPrimitive.Root>
        </section>
      </div>
    </main>
  </div></AssistantRuntimeProvider></StoreContext.Provider>;
}

/** The page before a first question: what Ask does and questions to start from, or why it cannot answer. */
function Opening({ state, config, onRetry, onAsk, onUnlocked }: { state: ReturnType<typeof askState>; config: ChatConfig | null; onRetry: () => void; onAsk: (q: string) => void; onUnlocked: () => unknown }) {
  if (state.kind === "loading") return <div className="pv-skel-block" aria-busy="true" aria-label="Loading"><i style={{ width: "40%" }} /><i style={{ width: "80%" }} /><i style={{ width: "70%" }} /></div>;
  if (state.kind === "unreachable") return <Empty title="Ask could not be reached" text={state.text} actions={[{ label: "Try again", onClick: onRetry }]} />;
  if (state.kind === "off") return <Empty title="Ask is not set up on this server" text={state.text} actions={[{ label: "Search the records", href: findUrl(EMPTY_FIND) }]} />;
  if (state.kind === "resting") return <Empty title="Ask cannot answer just now" text={state.text} actions={[{ label: "Check again", onClick: onRetry }]} />;
  if (state.kind === "login_required") return <LoginPrompt />;
  if (state.kind === "locked") return <AccessForm onUnlocked={onUnlocked} />;
  return <div className="pv-ask-open">
    <p className="pv-ask-lead">Ask a question in plain words. An agent reads the provenance graph with the graph’s own tools and writes the answer from what the records state. It cites each record it used; the numbers open the record’s file. Where the records do not hold an answer, it says so.</p>
    {config?.operators_only && <p className="pv-ask-note">For operators only for now. The graph holds text the public pages withhold, and the graph’s tool service cannot yet keep it from an answer.</p>}
    <h2>Questions to start from</h2>
    <ul className="pv-ask-starters">{config?.starters.map(s => <li key={s.id}><button type="button" onClick={() => onAsk(s.question)}>{s.question}</button></li>)}</ul>
  </div>;
}

function LoginPrompt() {
  return (
    <div className="pv-ask-access pv-ask-login">
      <h2>Sign in to use Ask</h2>
      <p>
        Create a free Verso account or sign in to run AI provenance research, inspect 1933–1945
        documentation gaps, and save workspaces. Explore, Triage, Map, Network, and every archival
        dossier remain open without signing in.
      </p>
      <div className="pv-ask-access-row">
        <button
          type="button"
          className="pv-btn is-primary"
          onClick={() => openAuthModal("Sign in with a free Verso account to use Ask.")}
        >
          Sign in or create account
        </button>
        <a className="pv-btn" href={findUrl(EMPTY_FIND)}>Browse records</a>
      </div>
    </div>
  );
}

/** Asks for the server's access code. The server keeps the session in a cookie; the code is not stored in the browser. */
function AccessForm({ onUnlocked }: { onUnlocked: () => unknown }) {
  const id = useId();
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!code.trim() || busy) return;
    setBusy(true); setProblem("");
    sendAccessCode(code.trim(), ASK_API).then(() => { setCode(""); return onUnlocked(); }).catch((error: Error) => setProblem(error.message)).finally(() => setBusy(false));
  };
  return <form className="pv-ask-access" onSubmit={submit}>
    <h2>An access code is needed</h2>
    <p>Answers require an access code on this server. Explore, Triage, and Data are open without a code.</p>
    <div className="pv-ask-access-row">
      <label htmlFor={id}>Access code</label>
      <input id={id} type="password" autoComplete="off" value={code} onChange={e => setCode(e.target.value)} disabled={busy} aria-invalid={!!problem} aria-describedby={problem ? `${id}-problem` : undefined} />
      <button type="submit" className="pv-btn is-primary" disabled={busy || !code.trim()}>{busy ? "Checking" : "Unlock"}</button>
    </div>
    {problem && <p id={`${id}-problem`} className="pv-problem pv-problem-flush" role="alert">{problem}</p>}
  </form>;
}

function useMessage(): ChatMessage | undefined {
  const store = useContext(StoreContext);
  const id = useAuiState(s => s.message.id);
  return useAsk(s => s.messages.find(m => m.id === id), store);
}

function Question() {
  const m = useMessage();
  return <MessagePrimitive.Root className="pv-ask-turn pv-ask-question"><h2>{m?.text}</h2></MessagePrimitive.Root>;
}

function Answer() {
  const store = useContext(StoreContext);
  const m = useMessage();
  const done = m?.status === "done";
  // Numbers are given once the answer is whole: while it streams, a record's number could still change.
  const numbered = useMemo(() => done && m ? numberCitations(m.text) : null, [done, m?.text]);
  const found = useCited(numbered?.ids ?? []);
  const g = done ? m?.grounding : undefined;
  const rows = useMemo(() => numbered ? citedRows(numbered.ids, found, g) : [], [numbered, found, g]);
  const context = useMemo(() => ({ rows: new Map(rows.map(r => [r.id, r])), grounding: g }), [rows, g]);
  if (!m) return null;
  const lookups = m.steps.filter(s => s.kind === "tool" && !s.skipped).length;
  return <MessagePrimitive.Root className="pv-ask-turn pv-ask-answer">
    <Lookups message={m} />
    {m.status === "running" && <Working message={m} lookups={lookups} />}
    <div className="pv-ask-md"><CitedContext.Provider value={context}>
      <MessagePrimitive.Parts components={{ Text: AnswerText }} />
    </CitedContext.Provider></div>
    {m.status === "cancelled" && <p className="pv-ask-note">Stopped{m.text ? ". The text above is unfinished" : ""}.</p>}
    {m.error && <div className="pv-ask-problem" role="alert">
      <b>{problemTitle(m.error.code)}</b>
      <p>{problemText(m.error.code, m.error.message, !!m.text)}</p>
      {canRetry(m.error.code) && <button type="button" className="pv-btn" onClick={() => store.retry()}>Ask again</button>}
    </div>}
    {done && m.partial && <p className="pv-ask-note">Partial answer: it reached its {m.partial.reason === "time_limit" ? "time limit" : "limit of lookups"}, and {m.partial.not_run.length} {m.partial.not_run.length === 1 ? "lookup was" : "lookups were"} not run.</p>}
    {g && !g.ok && <NotChecked grounding={g} />}
    {rows.length > 0 && <Cited rows={rows} />}
    {m.status !== "running" && m.spend && m.spend.calls.length > 0 && <SpendTable spend={m.spend} ms={m.ms} />}
    {done && <p className="pv-ask-foot"><button type="button" className="pv-link" onClick={() => { void navigator.clipboard?.writeText(m.text); }}>Copy the answer</button>
      <button type="button" className="pv-link" onClick={() => store.retry()} disabled={store.getState().running}>Ask again</button></p>}
  </MessagePrimitive.Root>;
}

/** The line shown while an answer is worked out: what is happening, and for how long. */
function Working({ message: m, lookups }: { message: ChatMessage; lookups: number }) {
  const elapsed = useElapsed(m.startedAt, true);
  const what = m.queued ? (m.queued > 1 ? `Waiting for a free slot: ${m.queued - 1} ahead` : "Waiting for a free slot: next")
    : m.text ? "Writing the answer" : lookups ? (m.thinking ? "Reading what the lookups returned" : "Reading the graph") : m.thinking ? "Deciding what to look up" : "Sending the question";
  return <p className="pv-ask-working" role="status"><i aria-hidden="true" />{what}{elapsed !== null && <span>{clock(elapsed)}</span>}</p>;
}

/** The agent's working steps: each lookup, which tool made it and what it looked up, as it happens. */
function Lookups({ message: m }: { message: ChatMessage }) {
  const reads = m.steps.filter(s => s.kind === "tool");
  const notes = m.steps.filter(s => s.kind === "note");
  const running = m.status === "running";
  const [choice, setChoice] = useState<boolean | null>(null);
  if (!reads.length && !notes.length) return null;
  const open = choice ?? running;
  const run = reads.filter(s => !s.skipped).length, refused = reads.filter(s => s.status === "error" && !s.skipped).length, skipped = reads.length - run;
  const summary = [`${run} ${run === 1 ? "lookup" : "lookups"} in the graph`, refused ? `${refused} refused` : "", skipped ? `${skipped} not run` : ""].filter(Boolean).join(" · ");
  return <div className="pv-ask-steps">
    <button type="button" className="pv-ask-fold" aria-expanded={open} onClick={() => setChoice(!open)}>{running ? "Lookups so far" : summary}</button>
    {open && <table className="pv-plain pv-ask-steptable">
      <thead><tr><th className="pv-col-n">No.</th><th>Lookup</th><th className="pv-ask-tool">Tool</th><th className="pv-num">Took</th></tr></thead>
      <tbody aria-live="polite">{reads.map((s, i) => <tr key={s.id} className={`is-${s.skipped ? "skipped" : s.status}`}>
        <td className="pv-col-n">{i + 1}</td><td>{s.label}</td><td className="pv-ask-tool">{s.tool || ""}</td><td className="pv-num">{stepNote(s)}</td>
      </tr>)}</tbody>
    </table>}
    {notes.map(s => <p key={s.id} className="pv-ask-note">{s.label}</p>)}
  </div>;
}

function AnswerText() {
  const { grounding } = useContext(CitedContext);
  const preprocess = useCallback((text: string) => markUnchecked(numberCitations(text).text, grounding?.numbers.not_checked), [grounding]);
  return <MarkdownTextPrimitive remarkPlugins={[remarkGfm]} preprocess={preprocess} components={{ a: Cite }} />;
}

/** A citation in the answer: its number, opening the record's file when the public records hold it. */
function Cite({ href, children }: { href?: string; children?: ReactNode }) {
  const { rows } = useContext(CitedContext);
  if (href?.startsWith(UNCHECKED_PREFIX)) return <span className="pv-ask-loose" title="No lookup returned this number.">{children}<span className="pv-sr"> (not found in any lookup)</span></span>;
  const id = citeIdFromHref(href);
  if (!id) return <a href={href} target="_blank" rel="noreferrer noopener">{children}</a>;
  const row = rows.get(id);
  // While the answer streams the citation has no number yet, and a graph id is too long to read in a sentence.
  const mark = row ? `[${row.n}]` : "[…]";
  if (!row?.href) return <span className="pv-ask-cite" title={row ? `${id}: listed under Records cited` : id}>{mark}</span>;
  return <a className="pv-ask-cite" href={row.href} title={[row.title, row.artist, row.kind].filter(Boolean).join(" · ")}>{mark}</a>;
}

/** The list the answer's numbers point to. */
function Cited({ rows }: { rows: CitedRow[] }) {
  return <section className="pv-ask-block">
    <h3 className="pv-h3">Records cited<span className="pv-h2n">{rows.length}</span></h3>
    <div className="pv-scroll"><table className="pv-plain pv-ask-cited">
      <thead><tr><th className="pv-col-n">No.</th><th>Record</th><th>Kind</th><th>Identifier</th></tr></thead>
      <tbody>{rows.map(r => <tr key={r.id}>
        <td className="pv-col-n">{r.n}</td>
        <td>{r.href ? <a className="pv-strong" href={r.href}>{r.title}</a> : <span className="pv-quiet">{r.answered ? "No record page for this" : "–"}</span>}{r.artist && <small>{r.artist}</small>}
          {r.unchecked && <small className="pv-ask-warn">No lookup in this conversation returned this record.</small>}</td>
        <td>{r.kind}</td>
        <td className="pv-ask-id" title={r.shown === r.id ? undefined : `In the graph: ${r.id}`}>{r.shown}</td>
      </tr>)}</tbody>
    </table></div>
  </section>;
}

/** What the server could not find in any lookup: said plainly, not hidden. */
function NotChecked({ grounding: g }: { grounding: Grounding }) {
  const ids = g.ids.not_checked.length, numbers = g.numbers.not_checked.length;
  const parts = [ids ? `${ids} cited ${ids === 1 ? "record" : "records"}` : "", numbers ? `${numbers} ${numbers === 1 ? "number" : "numbers"}` : ""].filter(Boolean).join(" and ");
  return <p className="pv-ask-warnline" role="note"><b>Not found in any lookup</b>{parts}. {ids + numbers === 1 ? "It rests" : "They rest"} on the model, not on a record{numbers ? `: ${g.numbers.not_checked.slice(0, 12).join(", ")}${numbers > 12 ? ` and ${numbers - 12} more` : ""}` : ""}.</p>;
}

/** One answer's spend, itemised: each model call with its tokens and its cost, as the server's ledger holds it. */
function SpendTable({ spend, ms }: { spend: Spend; ms?: number }) {
  const estimated = spend.calls.some(c => c.estimated);
  return <details className="pv-ask-spend">
    <summary>Spend<span>{spendLine(spend)}{typeof ms === "number" ? ` · ${Math.round(ms / 1000)} s` : ""}</span></summary>
    <table className="pv-plain pv-ask-spendtable">
      <thead><tr><th className="pv-col-n">Call</th><th>Model</th><th className="pv-num">Tokens in</th><th className="pv-num">Of them cached</th><th className="pv-num">Tokens out</th><th className="pv-num">Cost</th></tr></thead>
      <tbody>{spend.calls.map((c, i) => <tr key={i}>
        <td className="pv-col-n">{i + 1}</td><td>{c.model || "–"}</td><td className="pv-num">{tokens(c.tokens_in)}</td><td className="pv-num">{tokens(c.cached_tokens)}</td>
        <td className="pv-num">{tokens(c.tokens_out)}</td><td className="pv-num">{money(c.cost)}{c.estimated ? " *" : ""}</td>
      </tr>)}</tbody>
      <tfoot><tr><td className="pv-col-n" /><td>Total</td><td className="pv-num">{tokens(spend.tokens_in)}</td><td /><td className="pv-num">{tokens(spend.tokens_out)}</td><td className="pv-num">{money(spend.cost)}</td></tr></tfoot>
    </table>
    <p className="pv-meta">Worked out from the model’s list prices and the tokens it reported. {estimated ? "* A call that ended without a token count is charged the most it could have cost. " : ""}Ledger entry {spend.answer}.</p>
  </details>;
}
