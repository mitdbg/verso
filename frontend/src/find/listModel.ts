/**
 * What every list page of Art provenance shares that is not markup: how a count is worded, when typing in the search
 * box is sent, and which way a column sorts. Records, Review and Places all read these, so they behave alike.
 */

const fmt = (n: number) => n.toLocaleString("en-US");

/**
 * The line under a list's title: how many are listed, of how many there are, and the words searched.
 * "436 places", "25 of 436 places", "3 of 746 findings for “rembrandt”".
 */
export function countOf(shown: number, all: number, one: string, many: string, q = ""): string {
  const noun = (n: number) => n === 1 ? one : many;
  const base = shown === all ? `${fmt(all)} ${noun(all)}` : `${fmt(shown)} of ${fmt(all)} ${noun(all)}`;
  return q ? `${base} for “${q}”` : base;
}

/** How long typing rests before the list follows it. */
export const LIVE_PAUSE = 250;
/**
 * Whether words typed are sent without Enter. One letter matches too much to be worth asking for; an empty box
 * (the search cleared) and anything longer are sent.
 */
export const liveWorthy = (words: string): boolean => words.length !== 1;

export interface SortState<K extends string> { sort: K; desc: boolean }
/**
 * A click on a column's heading: the column in use turns round; another column starts the way a reader expects
 * (`downFirst` names the columns that start largest first, a count for one).
 */
export function sortClick<K extends string>(now: SortState<K>, k: K, downFirst: readonly K[] = []): SortState<K> {
  return k === now.sort ? { sort: k, desc: !now.desc } : { sort: k, desc: downFirst.includes(k) };
}

/** The rows of one page of a list held whole in the browser, and the range the footer names. */
export function pageOf<T>(rows: T[], page: number, size: number): { rows: T[]; from: number; to: number; page: number } {
  const last = Math.max(1, Math.ceil(rows.length / size));
  const at = Math.min(Math.max(1, page), last);
  const start = (at - 1) * size;
  return { rows: rows.slice(start, start + size), from: rows.length ? start + 1 : 0, to: Math.min(rows.length, start + size), page: at };
}
