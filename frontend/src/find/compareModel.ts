/**
 * Compare: two to six records side by side. The service (services/atlas/workbench.py) says for each row whether the
 * records agree as written; this file holds the page's address, the words for that verdict, and the records a reader
 * has picked in Find. The page never says two records are one object: that is the reader's judgement.
 */
import type { CompareAnswer, CompareHead, CompareRow, RecordCheck, RecordImage } from "../api";
import { DIFFERS_LABELS } from "../provenanceWorks";

export const COMPARE_PATH = "/provenance/compare";
export const isComparePath = (pathname: string) => pathname.replace(/\/+$/, "") === COMPARE_PATH;
export const COMPARE_MIN = 2, COMPARE_MAX = 6;

export type CompareView = "fields" | "images";
export interface CompareState { ids: string[]; view: CompareView; /** Only the rows where the records do not agree. */ differ: boolean }

export function parseCompare(search: string): CompareState {
  const p = new URLSearchParams(search);
  const ids = [...new Set((p.get("ids") || "").split(",").map(s => s.trim()).filter(Boolean))].slice(0, COMPARE_MAX);
  return { ids, view: p.get("view") === "images" ? "images" : "fields", differ: p.get("differ") === "1" };
}
export function compareUrl(s: CompareState): string {
  const p = new URLSearchParams();
  if (s.ids.length) p.set("ids", s.ids.join(","));
  if (s.view === "images") p.set("view", "images");
  if (s.differ) p.set("differ", "1");
  const text = p.toString().replace(/%2C/gi, ",").replace(/%3A/gi, ":");
  return COMPARE_PATH + (text ? `?${text}` : "");
}

/** What a row's state means to a reader: the records agree, come close, differ, or only one of them says anything. */
export type Tone = "agree" | "close" | "differ" | "one";
export const toneOf = (state: CompareRow["state"]): Tone => state === "same" ? "agree" : state === "close" || state === "overlap" ? "close" : state === "one" ? "one" : "differ";
export const TONE_WORD: Record<Tone, string> = { agree: "Same as written", close: "Close", differ: "Differs as written", one: "Single source" };
/** How many rows of each kind, for the line above the table. */
export function tally(rows: CompareRow[]): Record<Tone, number> {
  const out: Record<Tone, number> = { agree: 0, close: 0, differ: 0, one: 0 };
  for (const r of rows) out[toneOf(r.state)]++;
  return out;
}
export function tallyWords(t: Record<Tone, number>): { tone: Tone; words: string }[] {
  const n = (count: number, one: string, many: string) => `${count} ${count === 1 ? one : many}`;
  return ([
    ["agree", n(t.agree, "same", "same")], ["close", n(t.close, "close", "close")],
    ["differ", n(t.differ, "differs", "differ")], ["one", n(t.one, "single source", "single source")],
  ] as [Tone, string][]).filter(([tone]) => t[tone] > 0).map(([tone, words]) => ({ tone, words }));
}
/** With "differences only": the rows where the records say different things, or nearly the same. */
export const shownRows = (rows: CompareRow[], differ: boolean) => differ ? rows.filter(r => toneOf(r.state) === "differ" || toneOf(r.state) === "close") : rows;

/** A record's checked findings that say two records differ, each in the check's own words. Other checks are not shown here. */
export const checkedFindings = (head: Pick<CompareHead, "checks">): RecordCheck[] => head.checks.filter(c => c.outcome === "finding" && c.check in DIFFERS_LABELS);
export const anyFindings = (answer: CompareAnswer) => answer.records.some(r => checkedFindings(r).length > 0);

/** Where an image is: a file of the export, an allowlisted same-origin proxy for ORB-blocked museum IIIF hosts, or the holder's own address. */
export const imageSrc = (image: RecordImage): string => {
  if (image.file) return `/api/atlas/provenance/images/${encodeURIComponent(image.file)}`;
  if (image.url && image.url.startsWith("https://www.artic.edu/")) {
    return `/api/atlas/provenance/ext-image?url=${encodeURIComponent(image.url)}`;
  }
  return image.url || "";
};

/* The records a reader has ticked in Find, kept for the visit so that going to Compare and back does not lose them. */
const KEY = "atlas-find-selection";
export function readSelection(): string[] {
  try { const v: unknown = JSON.parse(sessionStorage.getItem(KEY) || "[]"); return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : []; } catch { return []; }
}
export function writeSelection(ids: string[]): void {
  try { sessionStorage.setItem(KEY, JSON.stringify(ids)); } catch { /* the choice lasts while the page is open */ }
}
export const toggled = (ids: string[], id: string): string[] => ids.includes(id) ? ids.filter(x => x !== id) : [...ids, id];
/** Whether the picked records can be compared, and why not. */
export function compareProblem(count: number): string {
  if (count < COMPARE_MIN) return `Select at least ${COMPARE_MIN}`;
  if (count > COMPARE_MAX) return `Maximum ${COMPARE_MAX}`;
  return "";
}

/** The compare service's row names, in the words a catalogue uses. A row it adds later keeps the service's own name. */
/** A National Archives card has one catalogue name, which may be the artist, an owner or a dealer: its cell in the artist row says so. */
export const isCatalogueName = (rowKey: string, recordId: string) => rowKey === "artist" && recordId.startsWith("card:");
export const ROW_LABEL: Record<string, string> = { title: "Title", artist: "Artist", former: "Former attribution", size: "Dimensions", material: "Object type / medium", date: "Date",
  munich: "Munich no.", linz: "Linz no.", mnr: "MNR no.", wikidata: "Wikidata ID", inventory: "Inventory no.", depot: "Depot no.", location: "Held at", marks: "Marks and inscriptions", link: "Link" };

export interface DiffSegment { text: string; diff: boolean }

const normalizeToken = (raw: string) => raw.toLowerCase().replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, "");

/**
 * Split one cell's text into faithful spans, marking word tokens that do not appear in
 * every other non-empty compared cell. Preserves exact original punctuation and spacing.
 */
export function diffCellTokens(value: string, otherCells: string[][]): DiffSegment[] {
  const nonEmptyOthers = otherCells.filter(c => c.some(v => v.trim().length > 0));
  if (!value || nonEmptyOthers.length === 0) return [{ text: value, diff: false }];

  const otherTokenSets = nonEmptyOthers.map(cell => {
    const set = new Set<string>();
    for (const entry of cell) {
      for (const part of entry.split(/\s+/)) {
        const norm = normalizeToken(part);
        if (norm) set.add(norm);
      }
    }
    return set;
  });

  const parts = value.split(/(\s+)/);
  const out: DiffSegment[] = [];
  for (const part of parts) {
    if (!part) continue;
    const isSpace = /^\s+$/.test(part);
    const norm = isSpace ? "" : normalizeToken(part);
    const diff = !isSpace && norm.length > 0 && otherTokenSets.some(set => !set.has(norm));
    const prev = out[out.length - 1];
    if (prev && prev.diff === diff) {
      prev.text += part;
    } else if (isSpace && prev && !prev.diff) {
      prev.text += part;
    } else {
      out.push({ text: part, diff });
    }
  }
  return out;
}
