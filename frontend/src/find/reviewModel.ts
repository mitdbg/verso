/**
 * Review: the address of the page that lists what the checks found, and the few things it works out from the
 * service's answers. A finding is a place to look; nothing here turns it into a verdict.
 */
import type { CheckInfo, Finding, FindingsSummary } from "../api";

export const REVIEW_PATH = "/provenance/review";
export const isReviewPath = (pathname: string) => pathname.replace(/\/+$/, "") === REVIEW_PATH;
export const REVIEW_PAGE = 50;

export type ReviewMode = "matches" | "findings" | "visual" | "candidates" | "ocr" | "activity";
export interface ReviewState { /** Review tab: unified candidate matches, provenance flags, legacy visual/candidates/ocr aliases, or personal activity. */ mode?: ReviewMode; /** A check, by the short name the service lists findings under; "" for all. */ check: string; q: string; page: number; /** The finding or link open beside the list. */ id: string }
export const EMPTY_REVIEW: ReviewState = { check: "", q: "", page: 1, id: "" };
export function parseReview(search: string): ReviewState {
  const p = new URLSearchParams(search);
  const text = (k: string) => (p.get(k) || "").trim();
  const rawMode = text("mode");
  const base: ReviewState = { check: /^[a-z-]{1,40}$/.test(text("check")) ? text("check") : "", q: text("q"), id: text("id"),
    page: /^\d{1,5}$/.test(text("page")) && Number(text("page")) > 0 ? Number(text("page")) : 1 };
  if (rawMode === "matches" || rawMode === "findings" || rawMode === "visual" || rawMode === "candidates" || rawMode === "ocr" || rawMode === "activity") base.mode = rawMode;
  return base;
}
export function reviewUrl(s: ReviewState): string {
  const p = new URLSearchParams();
  if (s.mode && (s.mode !== "findings" || !s.check)) p.set("mode", s.mode);
  if (s.check) p.set("check", s.check);
  if (s.q) p.set("q", s.q);
  if (s.page > 1) p.set("page", String(s.page));
  if (s.id) p.set("id", s.id);
  const text = p.toString();
  return REVIEW_PATH + (text ? `?${text}` : "");
}

/** The checks that found something, most findings first: one tab each. */
export function checkTabs(summary: Pick<FindingsSummary, "checks"> | null): { slug: string; key: string; name: string; count: number }[] {
  return (summary?.checks || []).filter(c => c.counts.finding > 0).sort((a, b) => b.counts.finding - a.counts.finding)
    .map(c => ({ slug: c.slug, key: c.key, name: c.name, count: c.counts.finding }));
}
/**
 * The tabs under a search: each check with the findings it has for the words, and only the checks that have any (the
 * check in use stays, at nothing, so it can be left). Without the service's counts for the words, the tabs are as they were.
 */
export function tabsFor(tabs: ReturnType<typeof checkTabs>, byCheck: Record<string, number> | undefined, current: string): ReturnType<typeof checkTabs> {
  if (!byCheck) return tabs;
  return tabs.map(t => ({ ...t, count: byCheck[t.key] ?? 0 })).filter(t => t.count > 0 || t.slug === current);
}
/** A check's name, from the key a finding carries. */
export const checkName = (key: string, checks: Pick<CheckInfo, "key" | "name">[] | undefined) => checks?.find(c => c.key === key)?.name || key;
/** How much a check could decide: "421 of 978 compared". */
export const decidedLine = (c: Pick<CheckInfo, "asked" | "decided">) => `${(c?.decided ?? 0).toLocaleString("en-US")} of ${(c?.asked ?? 0).toLocaleString("en-US")} compared`;

/**
 * The record a finding is about, as the record pages name it. The findings name a Wikidata item by its Q number, a
 * French notice by its MNR number, and a museum's record as "<museum>-<its id>".
 */
export function recordIdOf(artifact: string): string {
  if (/^(?:notice|card|museum|wikidata|ledger|photo|commission_ruling|lostart_report|knoedler|cma_open|cleveland_open|aic_open|smk_open|met_open|err_card|dhm_ccp|mae209sup|pinakothek):/.test(artifact)) return artifact;
  if (/^Q\d+$/.test(artifact)) return `wikidata:${artifact}`;
  if (/^MNR/i.test(artifact)) return `notice:${artifact}`;
  const m = /^([a-z]+)-(.+)$/.exec(artifact);
  return m ? `museum:${m[1]}:${m[2]}` : "";
}
/** Every record a finding shows, for Compare: its subject first, then each side's record and cards; each once. */
export function recordsOf(f: Pick<Finding, "artifact" | "sides">): string[] {
  const ids = [
    recordIdOf(f.artifact),
    ...(f.sides || []).flatMap(s => [
      (s as unknown as { record?: string }).record || "",
      ...(s.cards || []).map(c => `card:${c.naid}`),
    ]),
  ].filter(Boolean);
  return [...new Set(ids)];
}
/** The years a history leaves open inside the years checked, as written ranges. */
export const openYears = (w: Finding["window"]): string => (w?.open || []).map(([a, b]) => a === b ? String(a) : `${a}–${b}`).join(", ");
