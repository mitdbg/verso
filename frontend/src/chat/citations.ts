import type { AtlasAction } from "./types";
import { EMPTY_ROUTE, routeUrl, viewOfId } from "../route";

/** Citations in answers: node ids in square brackets, turned into links to Atlas pages. */

const ID = String.raw`[a-z][a-z0-9_]*:[^\]\s,;]+`;
/** [pleiades:736983] or [papyri:hgv/5836; pleiades:786021], not a Markdown link [text](url). */
export const CITATION = new RegExp(String.raw`\[(${ID}(?:\s*[;,]\s*${ID})*)\](?!\()`, "g");

export function splitIds(group: string): string[] {
  return group.split(/\s*[;,]\s*/).map(s => s.trim().replace(/[.)]+$/, "")).filter(Boolean);
}

/** Every cited id in order of first appearance. */
export function citedIds(text: string): string[] {
  const seen = new Set<string>();
  for (const m of text.matchAll(CITATION)) for (const id of splitIds(m[1])) seen.add(id);
  return [...seen];
}

/** The Atlas URL for a node: its id says which page shows it. */
export function hrefFor(id: string): string {
  return routeUrl({ ...EMPTY_ROUTE, view: viewOfId(id), id });
}

export const CITE_PREFIX = "#cite=";

/**
 * Rewrite citations as Markdown links whose href carries the id; the link
 * component renders them as Atlas links. Code spans and fences are left alone.
 */
export function linkCitations(text: string): string {
  const parts = text.split(/(```[\s\S]*?```|`[^`\n]*`)/);
  return parts.map((part, i) => i % 2 ? part : part.replace(CITATION, (_m, group: string) =>
    splitIds(group).map(id => `[${id}](${CITE_PREFIX}${encodeURIComponent(id)})`).join("; "))).join("");
}

export const UNCHECKED_PREFIX = "#unchecked=";

/**
 * Mark the numbers the server could not find in any lookup: each becomes a link whose href says so, which the
 * answer renders as a "not checked" mark. Citations, links and code are left alone; a number is marked where it
 * stands alone, not inside an id or a longer number.
 */
export function markUnchecked(text: string, numbers: string[] | undefined): string {
  const wanted = [...new Set(numbers || [])].filter(n => /^[\d.,\u00a0\u202f ]+$/.test(n)).sort((a, b) => b.length - a.length);
  if (!wanted.length) return text;
  const escaped = wanted.map(n => n.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const number = new RegExp(String.raw`(?<![\w.,:/#=-])(${escaped.join("|")})(?![\w])(?![.,]\d)`, "g");
  // Leave Markdown links, citations in brackets, code and URLs as they are.
  const parts = text.split(/(```[\s\S]*?```|`[^`\n]*`|\[[^\]\n]*\]\([^)\n]*\)|\[[^\]\n]*\]|https?:\/\/\S+)/);
  return parts.map((part, i) => i % 2 ? part : part.replace(number, (_m, n: string) => `[${n}](${UNCHECKED_PREFIX}number)`)).join("");
}

export function citeIdFromHref(href: string | undefined): string | null {
  if (!href || !href.startsWith(CITE_PREFIX)) return null;
  try { return decodeURIComponent(href.slice(CITE_PREFIX.length)); } catch { return null; }
}

/** The action a citation click asks for: open the record, place, work or author (the shell also marks it on the map). */
export function citeAction(id: string): AtlasAction {
  return id.startsWith("pleiades:") ? { name: "open_place", args: { id } }
    : id.startsWith("work:") ? { name: "open_work", args: { id } }
    : id.startsWith("author:") ? { name: "open_author", args: { id } }
    : { name: "open_record", args: { id } };
}

export const shortGeneration = (g?: string) => {
  const m = g?.match(/gen:(\d{4})(\d{2})(\d{2})T/);
  return m ? `${m[1]}-${m[2]}-${m[3]}` : g || "unknown";
};
