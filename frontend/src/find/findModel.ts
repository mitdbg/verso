/**
 * Find: Art provenance's table of records. Everything the page shows that is not markup: what the address says, the
 * query it sends (the same one the map pages send, services/atlas/workfilter.py), and the words of a row.
 */
import { DIFFERS_LABELS, fmt, listCount, recordsLine, sourceWord, type FilterAnswer, type FilterWork, type SourceInfo, type WorksQuery } from "../provenanceWorks";

export const FIND_PATH = "/provenance/find";
export const isFindPath = (pathname: string) => pathname.replace(/\/+$/, "") === FIND_PATH;

/** The columns the service can order by that the table shows. Without a search, "featured" surfaces richly documented illustrated dossiers first. */
export const SORTS = ["featured", "rank", "title", "artist", "place"] as const;
export type Sort = typeof SORTS[number];
export const PAGE_SIZE = 100;

export interface FindState {
  q: string;
  /** One kind of record: only entries with a record of that kind. */
  src: string;
  /** A kind of place, or one named place (its id); naming a place replaces the kind. */
  kind: string; at: string;
  /** A holder (a place id): only works a record says it holds now. */
  held: string;
  from: string; to: string;
  /** "any" or a check's key: only works where a check found two records differ. */
  differs: string;
  /** "1": only entries with an image. */
  pic: string;
  sort: Sort | ""; desc: boolean; page: number;
  /** How the result is shown: the table ("") or the map of its places. */
  view: "" | "map";
}
export const EMPTY_FIND: FindState = { q: "", src: "", kind: "", at: "", held: "", from: "", to: "", differs: "", pic: "", sort: "", desc: false, page: 1, view: "" };

const YEAR = /^\d{4}$/;
export function parseFind(search: string): FindState {
  const p = new URLSearchParams(search);
  const text = (k: string) => (p.get(k) || "").trim();
  const sort = text("sort");
  const differs = text("differs");
  return {
    q: text("q"), src: text("src"), kind: text("at") ? "" : text("kind"), at: text("at"), held: text("held"),
    from: YEAR.test(text("from")) ? text("from") : "", to: YEAR.test(text("to")) ? text("to") : "",
    differs: differs === "any" || differs in DIFFERS_LABELS ? differs : "", pic: text("pic") === "1" ? "1" : "",
    // The service ranks only a search: "rank" with no words searched is no order at all.
    sort: (SORTS as readonly string[]).includes(sort) && !(sort === "rank" && !text("q")) ? sort as Sort : "", desc: p.get("desc") === "1",
    page: /^\d{1,5}$/.test(text("page")) && Number(text("page")) > 0 ? Number(text("page")) : 1,
    view: text("view") === "map" ? "map" : "",
  };
}
export function findUrl(s: FindState): string {
  const p = new URLSearchParams();
  const set = (k: string, v: string) => { if (v) p.set(k, v); };
  set("q", s.q); set("src", s.src); set("kind", s.at ? "" : s.kind); set("at", s.at); set("held", s.held); set("from", s.from); set("to", s.to); set("differs", s.differs); set("pic", s.pic);
  set("sort", s.sort); if (s.desc) p.set("desc", "1"); if (s.page > 1) p.set("page", String(s.page)); set("view", s.view);
  const text = p.toString().replace(/%2C/gi, ",");
  return FIND_PATH + (text ? `?${text}` : "");
}
/** A change of the question starts the list at its first page; a move through the pages keeps the question. */
export function changed(s: FindState, next: Partial<FindState>): FindState {
  let to = { ...s, ...next, page: "page" in next ? next.page ?? 1 : 1 };
  // New words are listed best match first, whatever column the list before them was in.
  if ("q" in next && next.q !== s.q && !("sort" in next)) to = { ...to, sort: "", desc: false };
  // The service's own order exists only for a search and runs one way: with the words cleared the list falls back
  // to its usual order, and a search in that order is never turned round.
  if (to.sort === "rank" && !to.q) to = { ...to, sort: "", desc: false };
  if (to.q && (to.sort === "rank" || to.sort === "")) to = { ...to, desc: false };
  return to;
}

/** What the service is asked: the same query as every other list of works, so the counts agree between pages. */
export const findQuery = (s: FindState): WorksQuery => ({
  q: s.q, from: s.from, to: s.to, how: "", src: s.src, kind: s.at ? "" : s.kind, place: s.at,
  held: s.held, differ: s.differs === "any" ? "1" : "", differs: s.differs && s.differs !== "any" ? s.differs : "", pic: s.pic,
});
/** With words searched the service's own order comes first; otherwise richly documented works lead rather than ASCII title sort. */
export const sortOf = (s: FindState): Sort => s.sort || (s.q ? "rank" : "featured");
/** How many of the filters in the row above the list are set; the source's tab is not one of them. */
export const filtersSet = (s: FindState): number => [s.held, s.kind || s.at, s.from || s.to, s.differs, s.pic].filter(Boolean).length;
export const filtersOn = (s: FindState) => !!(s.src || s.kind || s.at || s.held || s.from || s.to || s.differs || s.pic);

/**
 * The line under the title: the works, and the records that belong to no work, which add up to the pager. The tabs
 * say which kinds; `detail` is the same in full words, for the line's tooltip and for a screen reader.
 */
export function countLine(a: FilterAnswer): string {
  const works = `${fmt(a.works_only)} ${a.works_only === 1 ? "work" : "works"}`;
  return a.loose_records ? `${works} · ${fmt(a.loose_records)} other ${a.loose_records === 1 ? "record" : "records"}` : works;
}
/**
 * The whole line under the title: how many entries, the words searched, and what the entries are. A list of works
 * alone is counted as works; one that also holds records of no work is counted as results, with how many of each.
 */
export function headline(a: FilterAnswer, q: string): string {
  const total = a.works.total;
  const what = a.loose_records ? `${fmt(total)} ${total === 1 ? "result" : "results"}` : `${fmt(a.works_only)} ${a.works_only === 1 ? "work" : "works"}`;
  return [q ? `${what} for “${q}”` : what, a.loose_records ? countLine(a) : "", exactLine(a)].filter(Boolean).join(" · ");
}
export const countDetail = (a: FilterAnswer, sources: SourceInfo[] | undefined): string => listCount(a.works_only, recordsLine(a.records_by_kind, a.loose_records, sources));
/** For a search that some entries state exactly as a number: how many do, and how many only contain it. */
export function exactLine(a: FilterAnswer): string {
  if (!a.exact) return "";
  const rest = a.works.total - a.exact;
  return `${fmt(a.exact)} exact${rest > 0 ? ` · ${fmt(rest)} in text` : ""}`;
}

export interface KindTab { kind: string; label: string; count: number }
/**
 * The kinds of record the entries have: a tab narrows the list to entries with a record of that kind. The tabs keep
 * one order whatever is searched (the kinds as the holding has them, most records first), so a tab is where it was a
 * moment ago; without the holding's list they fall back to most entries first. A kind with no entry has no tab,
 * except the one in use. An entry with records of two kinds counts under both, so the tabs do not add up to the total.
 */
export function kindTabs(a: FilterAnswer | null, sources: SourceInfo[] | undefined, current = ""): KindTab[] {
  if (!a) return [];
  const place = new Map([...(sources || [])].sort((x, y) => y.records - x.records).map((s, i) => [s.kind, i]));
  const at = (kind: string) => place.get(kind) ?? place.size;
  const counts = { ...a.facets.source, ...(current && !(current in a.facets.source) ? { [current]: 0 } : {}) };
  return Object.entries(counts).filter(([kind, n]) => n > 0 || kind === current).sort((x, y) => at(x[0]) - at(y[0]) || y[1] - x[1])
    .map(([kind, count]) => ({ kind, label: sourceWord(kind, sources), count }));
}

/** The service's names for the part of a record a match is in, in a catalogue's words. */
const FIELD_WORD: Record<string, string> = { "Machine reading of the card": "Transcription", "Ownership history": "Provenance", "Notice text": "Notice text" };
export interface Why { /** What part of which record the words are from. */ label: string; /** The record's own words; matched words sit between \u0002 and \u0003. */ words: string; /** A second, quieter line. */ note: string }
/** Whether a row of one record already shows the matched words whole, as its title or the name beside it. */
function onRow(w: FilterWork): boolean {
  if (!w.matched || w.records.length !== 1) return false;
  const plain = (text: string | null | undefined) => (text || "").split("\u0002").join("").split("\u0003").join("").replace(/^…|…$/g, "").trim().toLowerCase();
  const words = plain(w.matched.snippet);
  return !!words && [w.title, w.artist, w.catalogue_name].some(shown => plain(shown).includes(words));
}
/** Why a row is in the list, in the record's own words: the match of a search, the place of a place filter, or a checked difference. */
export function whyOf(w: FilterWork): Why | null {
  // A row of one record names its kind in the Records column; a work of several says which of them holds the words.
  // Words the row already shows as its title or its name are not repeated: the label says where they are.
  if (w.matched) return { label: [w.records.length > 1 ? w.matched.kind_label : "", FIELD_WORD[w.matched.where] || w.matched.where].filter(Boolean).join(" · "), words: onRow(w) ? "" : w.matched.snippet, note: "" };
  if (w.placed) return { label: w.placed.place, words: w.placed.words || "", note: dateWords(w.placed.date_words) || (w.placed.undated ? "Undated" : "") };
  if (w.differs?.length) return { label: "Discrepancy", words: w.differs[0].text, note: w.differs_more ? `+${fmt(w.differs_more)} more` : "" };
  return null;
}
/** A snippet as pieces: the words the search matched are marked. */
export function marked(snippet: string): { text: string; hit: boolean }[] {
  const out: { text: string; hit: boolean }[] = [];
  let rest = snippet;
  while (rest) {
    const a = rest.indexOf("\u0002");
    if (a < 0) { out.push({ text: rest, hit: false }); break; }
    if (a > 0) out.push({ text: rest.slice(0, a), hit: false });
    const b = rest.indexOf("\u0003", a);
    if (b < 0) { out.push({ text: rest.slice(a + 1), hit: true }); break; }
    out.push({ text: rest.slice(a + 1, b), hit: true });
    rest = rest.slice(b + 1);
  }
  return out;
}
/** The name a row shows: the artist a record names, or the name the archive's catalogue files a card under, said as that. */
export function nameOf(w: FilterWork): { name: string; note: string } {
  if (w.artist) return { name: w.artist, note: "" };
  if (w.catalogue_name) return { name: w.catalogue_name, note: "catalogue name" };
  return { name: "", note: "" };
}
/** The records behind a row: the kinds read together for a work, or the one kind of a record that belongs to no work. */
export const recordsOf = (w: FilterWork): string => {
  if (w.work === false) return w.kind_label || "Record";
  const srcs = w.source ?? (w as unknown as { sources?: string[] }).sources ?? [];
  return srcs.length > 0 ? srcs.join(" · ") : (w.kind_label || "Record");
};

/** A number search lists exact matches first, then text matches; each part opens with a heading on every page it runs onto. */
export function grouped<T extends { exact?: boolean }>(items: T[], exact: number, total: number): (T & { heading?: string })[] {
  if (!exact) return items;
  return items.map((it, i) => i > 0 && !!items[i - 1].exact === !!it.exact ? it : { ...it, heading: it.exact ? `Exact match · ${fmt(exact)}` : `In text · ${fmt(total - exact)}` });
}
/** A filter's choices for a type of place, in the plural a list uses. */
export const PLACE_TYPES: Record<string, string> = { collecting: "Collecting points", depot: "Depots", museum: "Museums", site: "Sites", town: "Towns" };
/** A check's name without its leading "On the". */
export const checkName = (label: string) => { const t = label.replace(/^On (the )?/, ""); return t.charAt(0).toUpperCase() + t.slice(1); };

/** A record's date as the service words it, with the catalogue's word for the National Archives' reading of a card. */
export const dateWords = (words: string | null | undefined): string => (words || "").replace(/\bmachine reading\b/g, "transcription");
/** The same for any sentence the service writes about a card. */
export const plainWords = dateWords;
/** A number's kind beside it in a list row, short: "Munich number" is "Munich". */
export const refWord = (label: string): string => label.replace(/\s+(number|no\.?)$/i, "");
