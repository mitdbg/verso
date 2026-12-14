/**
 * Ask, for Art provenance: its addresses, and what the page works out from an answer. An answer cites records by
 * their ids in square brackets; here they become numbers in order of first mention, with the list the numbers point
 * to. Nothing is added to an answer: a cited id the public records do not hold is listed without a link, and what a
 * failure is called is the server's own reason in plain words.
 */
import { CITATION, CITE_PREFIX, splitIds } from "../chat/citations";
import type { ChatConfig, Grounding, Spend, Step } from "../chat/types";
import type { SavedConversation } from "../chat/store";
import { fileUrl } from "./recordModel";
import { actorUrl, collectionUrl, entityUrl, saleUrl } from "./placesModel";

export const ASK_PATH = "/provenance/ask";
/** The service's address for this Ask, and the prefix of its conversations in this browser. */
export const ASK_API = "/api/atlas/provenance/chat";
export const ASK_STORE_KEY = "atlas.provenance.ask.";
export const isAskPath = (pathname: string) => pathname.replace(/\/+$/, "") === ASK_PATH;
/** The address of a kept conversation, or of a new one. */
export const askUrl = (conversation = "") => ASK_PATH + (conversation ? `?c=${encodeURIComponent(conversation)}` : "");
/** The conversation an address names, or "". */
export function askConversation(search: string): string {
  const id = new URLSearchParams(search).get("c") || "";
  return /^[A-Za-z0-9_-]{1,64}$/.test(id) ? id : "";
}

const fmt = (n: number) => n.toLocaleString("en-US");

/**
 * An answer's text with each citation turned into its number, and the cited ids in order of first mention.
 * "[card:1; wikidata:Q2]" reads "[1][2]"; a record cited again keeps its number. Code is left as written.
 */
const BACKTICK_RECORD_ID = /^`((?:provrec|provwork|provstop|evclaim|provactor|actor|person|org|collection|sale_event|archival_unit):[^`\s,;]+)`$/;

export function numberCitations(text: string): { text: string; ids: string[] } {
  const ids: string[] = [];
  const numberOf = (id: string) => { let at = ids.indexOf(id); if (at < 0) { ids.push(id); at = ids.length - 1; } return at + 1; };
  const parts = text.split(/(```[\s\S]*?```|`[^`\n]*`)/);
  const out = parts.map((part, i) => {
    if (i % 2) {
      const m = BACKTICK_RECORD_ID.exec(part);
      if (m) return `[${numberOf(m[1])}](${CITE_PREFIX}${encodeURIComponent(m[1])})`;
      return part;
    }
    return part.replace(CITATION, (_m, group: string) =>
      splitIds(group).map(id => `[${numberOf(id)}](${CITE_PREFIX}${encodeURIComponent(id)})`).join(""));
  }).join("");
  return { text: out, ids };
}

/** What the public records hold for a cited id (the service's `/cited`). */
export interface Held {
  /** The id the record pages know it by, when the graph names it otherwise. */
  file?: string;
  /** The actor dossier id when the citation resolves to a provenance actor or collector authority. */
  actor?: string;
  /** Collection dossier slug when the citation resolves to a Collection node. */
  collection?: string;
  /** Auction sale dossier slug when the citation resolves to a SaleEvent node. */
  sale?: string;
  /** Person or Organization dossier target when the citation resolves to an ontology entity. */
  entity?: { type: "person" | "organization"; id: string };
  /** What was cited is a part of that record (a step, a number, a name found in its text): the graph's word for it. */
  part?: string;
  title: string | null;
  artist: string | null;
  kind: string;
}
/** A row of "Records cited": its number, the record, and its file page when the public records hold it. */
export interface CitedRow { n: number; id: string; /** The identifier to show: the record page's own id when known, else the graph's. */ shown: string; title: string; artist: string; kind: string; href: string | null; /** The service has said whether the public records hold it. */ answered: boolean; /** No lookup of the conversation returned it. */ unchecked: boolean }

const KIND_WORDS: Record<string, string> = {
  card: "Property card", notice: "French notice", wikidata: "Wikidata item", museum: "Museum record", ledger: "Ledger entry",
  photo: "Photo link", sale: "Auction sale", sale_event: "Auction sale", sale_lot: "Auction lot", actor: "Provenance actor",
  collection: "Collection", person: "Person", organization: "Organization", archival_unit: "Archival unit",
};
/** A record kind in a registrar's words; a kind this page has no word for is shown as the export names it. */
export const kindWord = (kind: string) => KIND_WORDS[kind] || kind.replace(/_/g, " ").replace(/^./, c => c.toUpperCase());

/**
 * The list an answer's numbers point to. `held` is null until the service has answered: a record is then listed by
 * its id, without a link, and gains its title and its link when the answer comes.
 */
export function citedRows(ids: string[], held: Record<string, Held> | null, grounding?: Grounding): CitedRow[] {
  const loose = new Set(grounding?.ids.not_checked || []);
  return ids.map((id, i) => {
    const found = held?.[id];
    const href = found
      ? found.collection
        ? collectionUrl(found.collection)
        : found.sale
          ? saleUrl(found.sale)
          : found.entity
            ? entityUrl(found.entity.type, found.entity.id)
            : found.actor
              ? actorUrl(found.actor)
              : found.file || (!found.part ? id : "")
                ? fileUrl(found.file || id)
                : null
      : null;
    const shown = found?.file || found?.collection || found?.sale || found?.entity?.id || found?.actor || id;
    return { n: i + 1, id, shown, title: found ? found.title || "Untitled" : "", artist: found?.artist || "", kind: found ? citedKind(found) : "",
      href, answered: held !== null, unchecked: loose.has(id) };
  });
}

/** A dollar amount at the precision its size needs: "$0.0004", "$0.012", "$1.25". */
export function money(usd: number): string {
  if (usd === 0) return "$0";
  return `$${usd.toFixed(usd < 0.001 ? 5 : usd < 0.01 ? 4 : usd < 0.1 ? 3 : 2)}`;
}

const plural = (n: number, one: string, many: string) => `${fmt(n)} ${n === 1 ? one : many}`;

/** One answer's spend in a line: "2 model calls · 6,500 tokens in · 100 out · $0.0004". */
export function spendLine(spend: Spend): string {
  const estimated = spend.calls.some(c => c.estimated);
  return [plural(spend.calls.length, "model call", "model calls"), `${fmt(spend.tokens_in)} tokens in`, `${fmt(spend.tokens_out)} out`,
    `${money(spend.cost)}${estimated ? " at most" : ""}`].join(" · ");
}

/** A count of tokens, or a dash when the provider reported none. */
export const tokens = (n: number | null | undefined) => typeof n === "number" ? fmt(n) : "–";

/** How long a lookup took: "340 ms", "2.1 s". */
export const took = (ms: number | undefined) => ms === undefined ? "" : ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;

/** What a lookup's row says after its label. */
export function stepNote(s: Step): string {
  if (s.skipped) return "not run";
  if (s.status === "running") return "running";
  if (s.status === "error") return "refused";
  if (s.cached) return "already read";
  return took(s.ms);
}

/** A conversation's title in the list: its first question, on one line, cut at a word. */
export function conversationTitle(question: string, limit = 90): string {
  const flat = question.replace(/\s+/g, " ").trim();
  if (flat.length <= limit) return flat;
  const cut = flat.slice(0, limit);
  return `${cut.slice(0, Math.max(cut.lastIndexOf(" "), limit - 20)).trimEnd()}…`;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
/** When a conversation was last added to: the time today, else the day. */
export function whenWords(at: number, now: number): string {
  if (!at) return "";
  const d = new Date(at), n = new Date(now);
  const two = (v: number) => String(v).padStart(2, "0");
  if (d.toDateString() === n.toDateString()) return `${two(d.getHours())}:${two(d.getMinutes())}`;
  return `${d.getDate()} ${MONTHS[d.getMonth()]}${d.getFullYear() === n.getFullYear() ? "" : ` ${d.getFullYear()}`}`;
}

/** The kept conversations as the list shows them. */
export const savedRows = (saved: SavedConversation[], now: number) =>
  saved.map(s => ({ id: s.id, title: conversationTitle(s.title), when: whenWords(s.at, now), answers: s.answers }));

/** What the page can do, from the service's configuration (or the failure to read it). */
export type AskState =
  | { kind: "loading" }
  | { kind: "unreachable"; text: string }
  | { kind: "off"; text: string }
  | { kind: "resting"; text: string }
  | { kind: "login_required" }
  | { kind: "locked" }
  | { kind: "ready" };

const ELSEWHERE = "Records, Review, Places and Sources work without it.";
export function askState(config: ChatConfig | null, configError: string): AskState {
  if (!config) return configError ? { kind: "unreachable", text: `${configError} ${ELSEWHERE}` } : { kind: "loading" };
  if (!config.enabled) {
    return { kind: "off", text: `This server has no Ask for Art provenance yet: it needs a key for the language model, the graph's tool service and a published version of the graph to read. ${ELSEWHERE}` };
  }
  if (config.available === false) return { kind: "resting", text: `${config.unavailable_reason || "It cannot answer questions at the moment."} ${ELSEWHERE}` };
  if (config.access === "login_required") return { kind: "login_required" };
  if (config.access === "required") return { kind: "locked" };
  return { kind: "ready" };
}

/** What happened, as a heading, for each reason an answer can stop. The sentence under it is the server's. */
const PROBLEMS: Record<string, string> = {
  disabled: "Ask is not set up on this server", unavailable: "The language model has no credit", no_credit: "The language model has no credit",
  provider: "The language model did not answer", mcp_down: "The graph's tool service could not be reached",
  network: "The connection dropped", incomplete: "The connection dropped before the answer finished",
  budget_day: "Today's spending limit is reached", budget_reader: "Your spending limit for today is reached", budget_answer: "This answer reached its spending limit",
  step_limit: "The question needed too many lookups", timeout: "The answer took too long", output_limit: "The answer was too long",
  empty: "The model returned no answer", rate_limited: "You have asked the most questions allowed for now", queue_full: "Ask is busy",
  access_required: "An access code is needed", login_required: "Sign in to use Ask", invalid: "The question was not accepted", too_large: "The question was not accepted",
  refused: "The question was not accepted", internal: "Ask failed",
};
export const problemTitle = (code: string) => PROBLEMS[code] || "Ask failed";
/** Reasons that asking again at once cannot change. */
const NO_RETRY = new Set(["budget_day", "budget_reader", "rate_limited", "disabled", "unavailable", "no_credit", "access_required", "login_required"]);
export const canRetry = (code: string) => !NO_RETRY.has(code);
/** The sentence under the heading: the server's own, with what it means for the text on screen when an answer was cut short. */
export function problemText(code: string, message: string, hasText: boolean): string {
  const cut = code === "incomplete" || code === "network";
  return cut && hasText ? `${message} The text above is unfinished.` : message;
}

/** The line under the question box: the model, and today's spend against the day's limit. */
export function meterLine(config: ChatConfig): string {
  const b = config.budget;
  return [config.model, `${money(b.day_spent_usd)} of ${money(b.day_cap_usd)} spent today`, `at most ${money(b.answer_cap_usd)} an answer`].join(" · ");
}

const PART_WORDS: Record<string, string> = {
  dealer_mention: "Name found in the ownership text", ownership_event: "Ownership step", ownership_record: "Ownership text",
  notice_number: "Number stated", mnr_statement: "Wikidata statement", portal_step: "Provenance step",
};
/** What was cited, in words: the record's kind, or the part of it that was cited and the record it is in. */
export function citedKind(found: Held): string {
  const kind = kindWord(found.kind);
  if (!found.part) return kind;
  const part = PART_WORDS[found.part] || found.part.replace(/_/g, " ").replace(/^./, c => c.toUpperCase());
  return `${part}, in: ${kind}`;
}
