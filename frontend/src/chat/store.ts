/**
 * The Ask conversation, kept outside React so it survives the Ask column being
 * closed or unmounted while the agent navigates the main view.
 *
 * One store per page (`askStore`). Finished conversations are kept in this
 * browser's localStorage under their id, so `?ask=<id>` reopens one.
 */
import { useSyncExternalStore } from "react";
import { AskHttpError, streamAsk } from "./stream";
import { DEFAULT_LIMITS, type ActionHandler, type ActionResult, type AskLimits, type AtlasAction, type ChatEvent, type ChatMessage, type Step, type ViewContext } from "./types";

export interface AskState {
  conversation: string;
  messages: ChatMessage[];
  running: boolean;
  /** Apply the agent's view changes at once (true) or offer them as "Go there" buttons (false). */
  autoNavigate: boolean;
  /** Steps and answers that arrived while Ask was not visible; the shell can show them as a badge. */
  unseen: number;
  visible: boolean;
  /** The conversations this browser has kept, newest first. */
  saved: SavedConversation[];
}

/** A kept conversation, as the list of them shows it: its first question is its title. */
export interface SavedConversation { id: string; title: string; at: number; answers: number }

const KEY = "atlas.ask.";
const SETTINGS = "atlas.ask.settings";
const MAX_SAVED = 20;

const bytes = (value: unknown) => new TextEncoder().encode(JSON.stringify(value)).length;

/**
 * The earlier turns to send with a question: the most recent whole question-and-answer
 * pairs that fit the server's limits. Older ones are left out; none is cut.
 */
export function historyFor(turns: { role: "user" | "assistant"; content: string }[], limits: AskLimits) {
  let start = turns.length, chars = 0;
  for (let i = turns.length - 1; i >= 0; i--) {
    chars += turns[i].content.length;
    if (turns.length - i > limits.history_turns || chars > limits.history_chars) break;
    if (turns[i].role === "user") start = i;
  }
  return turns.slice(start);
}

/** The view to send: whole when it fits, without the list of places in view when that is what makes it too big. */
export function viewFor(view: ViewContext | null, limits: AskLimits): ViewContext | null {
  if (!view || bytes(view) <= limits.view_bytes) return view;
  const smaller = { ...view, visible_places: null };
  return bytes(smaller) <= limits.view_bytes ? smaller : null;
}

/** Codes of refusals the server sends before an answer starts, by HTTP status when it names none. */
function refusalCode(error: AskHttpError): string {
  if (error.code) return error.code;
  if (error.status === 503) return "disabled";
  if (error.status === 401) return "access_required";
  if (error.status === 429) return "rate_limited";
  return error.status === 0 ? "network" : "refused";
}

const newId = () => Math.random().toString(36).slice(2, 10) + Date.now().toString(36).slice(-4);

function read<T>(key: string): T | null {
  try { const v = localStorage.getItem(key); return v ? JSON.parse(v) as T : null; } catch { return null; }
}
function write(key: string, value: unknown) {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* private mode or full: keep in memory only */ }
}

export class AskStore {
  private state: AskState;
  private listeners = new Set<() => void>();
  private controller: AbortController | null = null;
  private handler: ActionHandler | null = null;
  private stream: typeof streamAsk;
  private limits: AskLimits = DEFAULT_LIMITS;

  private key: string;
  private remoteBase: string | null = null;
  private remoteEnabled = false;

  /** `key`: the prefix of this store's entries in localStorage, so each knowledge base keeps its own conversations. */
  constructor(opts: { stream?: typeof streamAsk; key?: string; remoteBase?: string } = {}) {
    this.key = opts.key ?? KEY;
    this.stream = opts.stream ?? streamAsk;
    this.remoteBase = opts.remoteBase ?? null;
    const settings = read<{ autoNavigate?: boolean }>(SETTINGS);
    this.state = { conversation: newId(), messages: [], running: false, autoNavigate: settings?.autoNavigate ?? true, unseen: 0, visible: false, saved: this.readSaved() };
  }

  /** Enable or disable per-user PostgreSQL conversation sync when authenticated. */
  setRemoteSync(enabled: boolean) {
    if (this.remoteEnabled === enabled) return;
    this.remoteEnabled = enabled;
    if (enabled && this.remoteBase) {
      void this.syncFromServer();
    } else {
      this.set({ saved: this.readSaved() });
    }
  }

  async syncFromServer(): Promise<void> {
    if (!this.remoteEnabled || !this.remoteBase) return;
    try {
      const res = await fetch(this.remoteBase, { credentials: "same-origin", headers: { Accept: "application/json" } });
      if (!res.ok) return;
      const body = (await res.json()) as { conversations?: SavedConversation[] };
      const remote = Array.isArray(body.conversations) ? body.conversations : [];
      const merged = new Map<string, SavedConversation>();
      for (const s of remote) merged.set(s.id, s);
      for (const s of this.readSaved()) {
        if (!merged.has(s.id)) merged.set(s.id, s);
      }
      const list = Array.from(merged.values()).sort((a, b) => (b.at || 0) - (a.at || 0)).slice(0, 40);
      this.set({ saved: list });
    } catch {
      // keep local list on transient failure
    }
  }

  /** Reopen a saved conversation from browser storage or per-user server history. */
  async loadAsync(id: string): Promise<boolean> {
    if (this.load(id)) return true;
    if (!this.remoteEnabled || !this.remoteBase) return false;
    try {
      const res = await fetch(`${this.remoteBase}/${encodeURIComponent(id)}`, {
        credentials: "same-origin",
        headers: { Accept: "application/json" },
      });
      if (!res.ok) return false;
      const body = (await res.json()) as { messages?: ChatMessage[]; at?: number };
      if (!Array.isArray(body.messages)) return false;
      write(this.key + id, { messages: body.messages, at: body.at ?? Date.now() });
      this.cancel();
      this.set({ conversation: id, messages: body.messages, unseen: 0 });
      return true;
    } catch {
      return false;
    }
  }

  subscribe = (fn: () => void) => { this.listeners.add(fn); return () => { this.listeners.delete(fn); }; };
  getState = () => this.state;
  private set(patch: Partial<AskState>) {
    this.state = { ...this.state, ...patch };
    this.listeners.forEach(fn => fn());
  }
  private patchMessage(id: string, fn: (m: ChatMessage) => ChatMessage) {
    this.set({ messages: this.state.messages.map(m => m.id === id ? fn(m) : m) });
  }

  /** The shell's navigation handler. The last one set stays in force when the Ask column closes. */
  setActionHandler(handler: ActionHandler | null) { this.handler = handler; }
  /** Apply an action now (a citation click); the result, or a reason when no shell is listening. */
  act(action: AtlasAction): ActionResult { return this.handler ? this.handler(action) : "Atlas is not ready."; }
  /** The server's request limits, from its configuration. */
  setLimits(limits: Partial<AskLimits> | undefined) { this.limits = { ...DEFAULT_LIMITS, ...limits }; }
  setVisible(visible: boolean) { this.set({ visible, unseen: visible ? 0 : this.state.unseen }); }
  setAutoNavigate(autoNavigate: boolean) { this.set({ autoNavigate }); write(SETTINGS, { autoNavigate }); }

  /** Start a new, empty conversation. */
  reset() {
    this.cancel();
    this.set({ conversation: newId(), messages: [], unseen: 0 });
  }

  /** Reopen a saved conversation; false when this browser does not hold it. */
  load(id: string): boolean {
    if (id === this.state.conversation) return true;
    const saved = read<{ messages: ChatMessage[] }>(this.key + id);
    if (!saved) return false;
    this.cancel();
    this.set({ conversation: id, messages: saved.messages, unseen: 0 });
    return true;
  }

  /** The kept conversations, newest first, each titled by its first question. */
  private readSaved(): SavedConversation[] {
    const out: SavedConversation[] = [];
    for (const id of read<string[]>(this.key + "index") || []) {
      const kept = read<{ messages: ChatMessage[]; at?: number }>(this.key + id);
      const first = kept?.messages.find(m => m.role === "user");
      if (kept && first) out.push({ id, title: first.text, at: kept.at ?? 0, answers: kept.messages.filter(m => m.role === "assistant" && m.status === "done").length });
    }
    return out;
  }

  /** Drop a kept conversation from this browser (and server when signed in). The one on screen is closed too. */
  forget(id: string) {
    try { localStorage.removeItem(this.key + id); } catch { /* ignore */ }
    write(this.key + "index", (read<string[]>(this.key + "index") || []).filter(x => x !== id));
    if (id === this.state.conversation) { this.cancel(); this.set({ conversation: newId(), messages: [], unseen: 0 }); }
    this.set({ saved: this.state.saved.filter(s => s.id !== id) });
    if (this.remoteEnabled && this.remoteBase) {
      void fetch(`${this.remoteBase}/${encodeURIComponent(id)}`, {
        method: "DELETE",
        credentials: "same-origin",
        headers: { Accept: "application/json" },
      }).catch(() => undefined);
    }
  }

  private save() {
    const done = this.state.messages.filter(m => m.status !== "running");
    if (!done.length) return;
    const now = Date.now();
    const convId = this.state.conversation;
    write(this.key + convId, { messages: done, at: now });
    const index = (read<string[]>(this.key + "index") || []).filter(x => x !== convId);
    index.unshift(convId);
    for (const old of index.splice(MAX_SAVED)) { try { localStorage.removeItem(this.key + old); } catch { /* ignore */ } }
    write(this.key + "index", index);
    const firstUser = done.find(m => m.role === "user");
    const answers = done.filter(m => m.role === "assistant" && m.status === "done").length;
    const entry: SavedConversation = { id: convId, title: firstUser?.text || convId, at: now, answers };
    const nextSaved = [entry, ...this.state.saved.filter(s => s.id !== convId)].slice(0, 40);
    this.set({ saved: nextSaved });
    if (this.remoteEnabled && this.remoteBase && firstUser) {
      void fetch(`${this.remoteBase}/${encodeURIComponent(convId)}`, {
        method: "PUT",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ title: firstUser.text, messages: done }),
      }).catch(() => undefined);
    }
  }

  send(question: string, view: ViewContext | null) {
    const q = question.trim();
    if (!q || this.state.running) return;
    const user: ChatMessage = { id: newId(), role: "user", text: q, view, steps: [], status: "done", citations: [] };
    this.set({ messages: [...this.state.messages, user] });
    this.run(user);
  }

  /** Ask the last question again, replacing the answer that followed it. */
  retry() {
    if (this.state.running) return;
    const msgs = this.state.messages;
    let i = msgs.length - 1;
    while (i >= 0 && msgs[i].role !== "user") i--;
    if (i < 0) return;
    this.set({ messages: msgs.slice(0, i + 1) });
    this.run(msgs[i]);
  }

  cancel() {
    if (!this.controller) return;
    this.controller.abort();
    this.controller = null;
    const last = this.state.messages[this.state.messages.length - 1];
    if (last?.status === "running") {
      this.patchMessage(last.id, m => ({ ...m, status: "cancelled", thinking: false,
        steps: m.steps.map(s => s.status === "running" ? { ...s, status: "error" } : s) }));
    }
    this.set({ running: false });
    this.save();
  }

  /** Apply a view step that was offered as "Go there", or re-apply one the reader clicks. */
  apply(messageId: string, stepId: string) {
    const step = this.state.messages.find(m => m.id === messageId)?.steps.find(s => s.id === stepId);
    if (!step?.action || !this.handler) return;
    const result = this.handler(step.action);
    this.patchMessage(messageId, m => ({ ...m, steps: m.steps.map(s => s.id === stepId
      ? { ...s, applied: result === true || s.applied, refused: result === true ? undefined : result } : s) }));
  }

  private run(user: ChatMessage) {
    const answer: ChatMessage = { id: newId(), role: "assistant", text: "", steps: [], status: "running", citations: [], thinking: true, startedAt: Date.now() };
    const index = this.state.messages.findIndex(m => m.id === user.id);
    const history = historyFor(this.state.messages.slice(0, index)
      .filter(m => (m.status === "done") && m.text)
      .map(m => ({ role: m.role, content: m.text })), this.limits);
    const controller = new AbortController();
    this.controller = controller;
    this.set({ messages: [...this.state.messages, answer], running: true });
    const id = answer.id;
    const onEvent = (e: ChatEvent) => { if (this.controller === controller) this.onEvent(id, e); };
    this.stream({ question: user.text, conversation: this.state.conversation, history, view: viewFor(user.view ?? null, this.limits) }, onEvent, controller.signal)
      .then(() => {
        if (this.controller !== controller) return;
        const m = this.state.messages.find(x => x.id === id);
        if (m?.status === "running") this.fail(id, { code: "incomplete", message: "The answer stopped before it finished." });
      })
      .catch((error: Error) => {
        if (error.name === "AbortError" || this.controller !== controller) return;
        const code = error instanceof AskHttpError ? refusalCode(error) : "network";
        // A fetch that fails mid-stream says only "network error": say what happened instead.
        const message = error instanceof AskHttpError ? error.message : "The connection to the Atlas service dropped before the answer finished.";
        this.fail(id, { code, message, detail: error.message });
      });
  }

  private fail(id: string, error: { code: string; message: string; detail?: string }) {
    this.patchMessage(id, m => ({ ...m, status: "error", thinking: false, error,
      steps: m.steps.map(s => s.status === "running" ? { ...s, status: "error" } : s) }));
    this.finish();
  }

  private finish() {
    this.controller = null;
    this.set({ running: false, unseen: this.state.visible ? 0 : this.state.unseen + 1 });
    this.save();
  }

  private onEvent(id: string, e: ChatEvent) {
    switch (e.type) {
      case "queued":
        this.patchMessage(id, m => ({ ...m, queued: e.position }));
        return;
      case "start":
        this.patchMessage(id, m => ({ ...m, queued: undefined, generation: e.generation }));
        return;
      case "thinking":
        this.patchMessage(id, m => ({ ...m, thinking: true }));
        return;
      case "token":
        this.patchMessage(id, m => ({ ...m, thinking: false, text: m.text + e.text }));
        return;
      case "discard_text":
        // Text the model wrote before more reads is a progress note, not the answer: keep it as a step.
        this.patchMessage(id, m => m.text.trim()
          ? { ...m, text: "", steps: [...m.steps, { id: `n${m.steps.length}`, kind: "note", label: m.text.trim(), status: "done" }] }
          : m);
        return;
      case "step": {
        // A view step arrives here only when the server refused it; applied ones come as "action".
        const step: Step = { id: e.id, kind: e.kind, tool: e.tool, label: e.label, status: e.status, ms: e.ms,
          ...(e.cached ? { cached: true } : {}), ...(e.skipped ? { skipped: true } : {}),
          ...(e.kind === "view" ? { refused: "not applied" } : {}) };
        this.patchMessage(id, m => {
          const i = m.steps.findIndex(s => s.id === e.id);
          const steps = i < 0 ? [...m.steps, step] : m.steps.map(s => s.id === e.id ? { ...s, ...step } : s);
          return { ...m, steps, thinking: e.status !== "running" };
        });
        return;
      }
      case "action": {
        const action = { name: e.name, args: e.args } as AtlasAction;
        let applied = false, refused: string | undefined;
        if (this.state.autoNavigate && this.handler) {
          const result = this.handler(action);
          applied = result === true;
          refused = result === true ? undefined : result;
        }
        const step: Step = { id: e.id, kind: "view", label: e.label, status: "done", action, applied, refused };
        this.patchMessage(id, m => ({ ...m, steps: [...m.steps, step] }));
        return;
      }
      case "done":
        this.patchMessage(id, m => ({ ...m, status: "done", thinking: false, text: e.answer, citations: e.citations,
          cost: e.cost, calls: e.calls, ms: e.ms, generation: e.generation, grounding: e.grounding, partial: e.partial, spend: e.spend }));
        this.finish();
        return;
      case "error":
        this.patchMessage(id, m => ({ ...m, cost: e.cost, calls: e.calls, ms: e.ms, spend: e.spend }));
        this.fail(id, { code: e.code, message: e.message, detail: e.detail });
        return;
    }
  }
}

export const askStore = new AskStore();

export function useAsk<T>(select: (s: AskState) => T, store: AskStore = askStore): T {
  return useSyncExternalStore(store.subscribe, () => select(store.getState()));
}
