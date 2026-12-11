/**
 * Ask: the integration surface between the chat module and the Atlas shell.
 *
 * The shell supplies a ViewContext (what the reader is looking at) and handles
 * AtlasActions (view changes the agent asks for). Nothing else crosses the line.
 */

/** What the reader is looking at, sent with every question. Keep it small: it goes into the model's context. */
export interface ViewContext {
  /** What the panel shows: overview, places, texts, objects, people, search, place, record, work, author, source, about or compare. */
  view?: string;
  /** The kind of page, in the terms the agent's tools use. */
  route: "home" | "search" | "place" | "record" | "work" | "author" | "period" | "compare";
  /** The selected place, record, work or author, with its title when known. */
  place?: { id: string; title?: string } | null;
  record?: { id: string; title?: string } | null;
  work?: { id: string; title?: string } | null;
  author?: { id: string; title?: string } | null;
  compare?: { a: string; b: string; periods?: string } | null;
  search?: { q: string; type?: string } | null;
  /** Active filters. Years are signed (BCE negative). Types are record families. */
  period?: { id: string; label?: string } | null;
  years?: { from: number | null; to: number | null } | null;
  types?: string[] | null;
  /** FilterBar refinements within one family: a facet value and source datasets. */
  facet?: string | null;
  datasets?: string | null;
  /** The map: [west, south, east, north] and zoom. */
  map?: { bounds: [number, number, number, number]; zoom: number } | null;
  /** The busiest places in view, at most ten. */
  visible_places?: { id: string; title: string; records: number }[] | null;
}

/** One short line for the "Looking at" chip, or "" when the view is the home page with no filter. */
export function describeView(v: ViewContext | null | undefined): string {
  if (!v) return "";
  const bits: string[] = [];
  const main = v.place?.title || v.place?.id || v.record?.title || v.record?.id || v.work?.title || v.work?.id
    || v.author?.title || v.author?.id || (v.search ? `“${v.search.q}”` : "") || (v.compare ? `${v.compare.a} and ${v.compare.b}` : "");
  if (main) bits.push(main);
  if (v.period) bits.push(v.period.label || v.period.id);
  if (v.years && (v.years.from !== null || v.years.to !== null)) bits.push(`${yearText(v.years.from)}–${yearText(v.years.to)}`);
  if (v.types?.length) bits.push(v.types.join(", "));
  return bits.join(" · ");
}

export const yearText = (y: number | null) => y === null ? "…" : y < 0 ? `${-y} BCE` : `${y} CE`;

/** A view change requested by the agent, already validated by the server. The shell validates again. */
export type AtlasAction =
  | { name: "open_place"; args: { id: string; label?: string | null } }
  | { name: "open_record"; args: { id: string; label?: string | null } }
  | { name: "open_work"; args: { id: string; label?: string | null } }
  | { name: "open_author"; args: { id: string; label?: string | null } }
  | { name: "set_filters"; args: { period: string | null; from_year: number | null; to_year: number | null; types: string[] | null; label?: string | null } }
  | { name: "fit_map"; args: { place_ids: string[]; label?: string | null } }
  | { name: "highlight"; args: { ids: string[]; label?: string | null } }
  | { name: "open_search"; args: { query: string; type?: string | null } }
  | { name: "compare"; args: { a: string; b: string; label?: string | null } };

/** What the server found when it checked the finished answer against the lookups (grounding.py). */
export interface Grounding {
  ids: { cited: number; not_checked: string[] };
  numbers: { stated: number; not_checked: string[]; derived: string[] };
  ok: boolean;
}

/** What the shell did with an action: true when it was applied, or a reason it was not. */
export type ActionResult = true | string;
export type ActionHandler = (action: AtlasAction) => ActionResult;

export interface Step {
  id: string;
  /** tool: a graph read; view: a view change; note: what the model said before reading on. */
  kind: "tool" | "view" | "note";
  /** For a graph read: the tool that made it (search, expand, …). */
  tool?: string;
  label: string;
  status: "running" | "done" | "error";
  ms?: number;
  /** Answered from an earlier lookup of this conversation; or asked for and not run (a limit was reached). */
  cached?: boolean; skipped?: boolean;
  /** For a view step: the action, and whether it has been applied to the view. */
  action?: AtlasAction;
  applied?: boolean;
  refused?: string;
}

export interface ChatError { code: string; message: string; detail?: string }

/** One model call of an answer, as the server's ledger holds it. `estimated`: charged its whole reservation, because it ended without a reported cost. */
export interface SpendCall { model: string | null; tokens_in: number | null; tokens_out: number | null; cached_tokens?: number | null; reasoning_tokens?: number | null; cost: number; estimated?: boolean }
/** What one answer cost: its id in the ledger, the total, and each model call. */
export interface Spend { answer: string; cost: number; calls: SpendCall[]; tokens_in: number; tokens_out: number }

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  text: string;
  /** User messages: the view the question was asked from (null when the reader removed it). */
  view?: ViewContext | null;
  steps: Step[];
  status: "running" | "done" | "error" | "cancelled";
  thinking?: boolean;
  /** Waiting for a free slot: the place in the queue (1 is next). */
  queued?: number;
  error?: ChatError;
  citations: string[];
  cost?: number;
  /** The answer's spend, call by call (servers that itemise it). */
  spend?: Spend;
  calls?: number;
  ms?: number;
  generation?: string;
  /** When the question was sent (ms since the epoch), for the running clock. */
  startedAt?: number;
  grounding?: Grounding;
  /** Set when the answer stopped at a limit: why, and the lookups that were not run. */
  partial?: { reason: "step_limit" | "time_limit"; not_run: string[] };
}

/** What one question may carry. The server refuses more; it never cuts. */
export interface AskLimits { question_chars: number; history_turns: number; history_chars: number; view_bytes: number }

export const DEFAULT_LIMITS: AskLimits = { question_chars: 2000, history_turns: 12, history_chars: 60000, view_bytes: 4000 };

export interface ChatConfig {
  generation: string; enabled: boolean; reason: string | null; model: string; reasoning_effort: string | null;
  /** open: no access code is used; required: the reader must give one; granted: this browser has; login_required: user account required. */
  access?: "open" | "required" | "granted" | "login_required";
  auth_required?: boolean;
  authenticated?: boolean;
  /** Set up but not answering for now (the model has no credit, or the operator paused it), and why. */
  available?: boolean; unavailable_reason?: string | null;
  limits?: Partial<AskLimits>;
  starters: { id: string; question: string }[];
  /** Which knowledge base this Ask reads, and whether only operators may use it. */
  kb?: string; operators_only?: boolean;
  budget: { day_spent_usd: number; day_cap_usd: number; answer_cap_usd: number; available: boolean };
}

/** Events streamed by POST /api/atlas/chat (services/atlas/chat/agent.py). */
export type ChatEvent =
  | { type: "queued"; position: number }
  | { type: "start"; conversation: string; generation: string; model: string; strategy?: string; route?: string; effort?: string | null; answer?: string }
  | { type: "thinking" }
  | { type: "token"; text: string }
  | { type: "discard_text" }
  | { type: "step"; id: string; kind: "tool" | "view"; tool: string; label: string; status: "running" | "done" | "error"; ms?: number; cached?: boolean; skipped?: boolean }
  | ({ type: "action"; id: string; label: string } & AtlasAction)
  | { type: "done"; answer: string; citations: string[]; generation: string; cost: number; calls: number; ms: number;
      grounding?: Grounding; partial?: ChatMessage["partial"]; route?: string; spend?: Spend }
  | { type: "error"; code: string; message: string; detail?: string; cost?: number; calls?: number; ms?: number; not_run?: string[]; spend?: Spend };
