/**
 * The one list row, the one pager and the one list toolbar. Every list in Atlas
 * (places, texts, objects, search results, a page's evidence) is built from these.
 */
import { Fragment, useEffect, useState, type KeyboardEvent, type ReactNode } from "react";
import { Check, Copy, FunnelSimple } from "@phosphor-icons/react";
import { PAGE, type FamilyId } from "./api";
import { FamilyDot } from "./ui";

export interface Chip { text: string; tone?: "plain" | "culture" | "warn" | "match" }

export interface RowData {
  /** What opens: a place, or a record, work, author or source by id; `onClick` for anything else. */
  id: string; opens?: "place" | "page";
  family?: FamilyId | null;
  /** A colour for the dot, where the kinds are not the Ancient world's record types. */
  dot?: string;
  /** Line 1: "Papyrus · 100–199 CE · Roman Egypt", with a count or badge at the right. */
  kind: string; dates?: string | null; period?: string | null; right?: ReactNode;
  /** Line 2, in the reading face. */
  title: ReactNode; lang?: string;
  /** Line 3: reference · language · find place. */
  secondary?: ReactNode;
  excerpt?: ReactNode;
  chips?: Chip[];
  /** A thin bar under the row (the mix of record types at a place). */
  bar?: ReactNode;
  /** A small heading the row opens a part of the list with ("States this number exactly (3)"). */
  heading?: string;
}

export function Row({ row, onOpen, tabStop = true }: { row: RowData; onOpen: (row: RowData) => void;
  /** Whether Tab stops on this row. A list is one Tab stop: Up and Down move between its rows. */
  tabStop?: boolean }) {
  const target = row.opens === "place" ? { "data-place": row.id } : row.opens === "page" ? { "data-open": row.id } : {};
  return <li className="at-row">
    <button type="button" data-row data-row-id={row.id} {...target} tabIndex={tabStop ? 0 : -1} onClick={() => onOpen(row)}>
      <span className="at-row-kicker">
        <span className="at-row-kind">{row.dot ? <span className="at-dot" aria-hidden="true" style={{ background: row.dot }} /> : <FamilyDot family={row.family} />}{[row.kind, row.dates, row.period].filter(Boolean).join(" · ")}</span>
        {row.right !== undefined && row.right !== null && <span className="at-row-right">{row.right}</span>}
      </span>
      <span className="at-row-title" lang={row.lang}>{row.title}</span>
      {row.secondary && <span className="at-row-meta">{row.secondary}</span>}
      {row.excerpt && <span className="at-excerpt">{row.excerpt}</span>}
      {row.chips && row.chips.length > 0 && <span className="at-row-chips">{row.chips.map(c =>
        <span key={c.text} className={`at-reason${c.tone && c.tone !== "plain" ? ` at-reason-${c.tone}` : ""}`}>{c.text}</span>)}</span>}
      {row.bar}
    </button>
  </li>;
}

/** Up, Down, Home and End move between the rows of one list. */
function onListKeys(event: KeyboardEvent<HTMLElement>) {
  if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key) || event.altKey || event.metaKey || event.ctrlKey) return;
  const buttons = [...event.currentTarget.querySelectorAll<HTMLButtonElement>("[data-row]")];
  const i = buttons.indexOf(document.activeElement as HTMLButtonElement);
  if (i < 0) return;
  const next = buttons[event.key === "Home" ? 0 : event.key === "End" ? buttons.length - 1 : event.key === "ArrowDown" ? Math.min(buttons.length - 1, i + 1) : Math.max(0, i - 1)];
  if (next) { event.preventDefault(); next.focus(); }
}

/**
 * A list of rows. It is one Tab stop: Tab reaches the row last focused (the first
 * to begin with) and leaves the list; Up, Down, Home and End move within it.
 */
export function Rows({ rows, onOpen, label, ordered }: { rows: RowData[]; onOpen: (row: RowData) => void; label?: string; ordered?: boolean }) {
  const List = ordered ? "ol" : "ul";
  const [current, setCurrent] = useState<string | null>(null);
  const stop = rows.some(r => r.id === current) ? current : rows[0]?.id;
  return <List className="at-rows" aria-label={label} onKeyDown={onListKeys}
    onFocus={event => { const id = (event.target as HTMLElement).closest<HTMLElement>("[data-row]")?.dataset.rowId; if (id !== undefined) setCurrent(id); }}>
    {rows.map(r => r.heading ? <Fragment key={r.id}><li className="at-suggest-group" role="presentation">{r.heading}</li><Row row={r} onOpen={onOpen} tabStop={r.id === stop} /></Fragment>
      : <Row key={r.id} row={r} onOpen={onOpen} tabStop={r.id === stop} />)}</List>;
}

/** Copy text; reports "copied" for two seconds. */
export function useCopy(): [boolean, (text: string) => void] {
  const [copied, setCopied] = useState(false);
  const copy = (text: string) => {
    navigator.clipboard.writeText(text).then(() => { setCopied(true); setTimeout(() => setCopied(false), 2000); }, () => setCopied(false));
  };
  return [copied, copy];
}

export function CopyButton({ text, label, done = "Copied", title, className = "at-link" }: { text: () => string; label: string; done?: string; title?: string; className?: string }) {
  const [copied, copy] = useCopy();
  return <button type="button" className={className} title={title} onClick={() => copy(text())} aria-live="polite">
    {copied ? <><Check size={13} aria-hidden="true" /> {done}</> : <><Copy size={13} aria-hidden="true" /> {label}</>}</button>;
}

/** Rows as tab-separated text, for pasting into a spreadsheet. */
export const tsv = (rows: (string | number | null | undefined)[][]) =>
  rows.map(r => r.map(c => String(c ?? "").replace(/[\t\n]+/g, " ")).join("\t")).join("\n");

/**
 * "1–25 of 4,859", Previous, Next, Copy table. `total` null means the count is
 * not known yet (`more` then says whether Next leads anywhere).
 */
export function Pager({ offset, shown, total, more, limit = PAGE, onOffset, table, tableNote, label, counting }: {
  offset: number; shown: number; total: number | null; more?: boolean; limit?: number;
  onOffset: (offset: number) => void; table?: () => (string | number | null | undefined)[][];
  tableNote?: string; label: string; counting?: boolean;
}) {
  const last = offset + shown;
  const hasNext = total !== null ? last < total : !!more;
  // A new page is read from its first row: bring the top of the list into view.
  const turn = (next: number, from: HTMLElement) => {
    const list = from.closest<HTMLElement>(".at-evidence, .at-view, .at-result-group");
    onOffset(next);
    requestAnimationFrame(() => list?.scrollIntoView({ block: "start" }));
  };
  return <nav className="at-pager" aria-label={`${label}: pages`}>
    <span className="at-pager-count">{shown === 0 ? "0" : `${(offset + 1).toLocaleString()}–${last.toLocaleString()}`}
      {total !== null ? ` of ${total.toLocaleString()}` : counting ? " · counting" : ""}</span>
    <button type="button" className="at-button at-button-quiet at-button-small" disabled={offset === 0} onClick={event => turn(Math.max(0, offset - limit), event.currentTarget)}>Previous</button>
    <button type="button" className="at-button at-button-quiet at-button-small" disabled={!hasNext} onClick={event => turn(offset + limit, event.currentTarget)}>Next</button>
    {table && <CopyButton text={() => tsv(table())} label="Copy table" title={tableNote || "Copies the rows shown, tab-separated"} />}
  </nav>;
}

/** A list's own filter box and sort. The box waits for a pause in typing. */
export function ListTools({ find, onFind, placeholder, sort, sorts, onSort, sortInfo, children }: {
  find?: string; onFind?: (text: string) => void; placeholder?: string;
  sort?: string; sorts?: [string, string][]; onSort?: (sort: string) => void;
  /** An info button that explains the order, kept beside the select. */
  sortInfo?: ReactNode; children?: ReactNode;
}) {
  const [draft, setDraft] = useState(find || "");
  const [seen, setSeen] = useState(find || "");
  if (seen !== (find || "")) { setSeen(find || ""); setDraft(find || ""); }
  useEffect(() => {
    if (!onFind || draft === (find || "")) return;
    const timer = setTimeout(() => onFind(draft), 300);
    return () => clearTimeout(timer);
  }, [draft, find, onFind]);
  return <div className="at-list-tools">
    {onFind && <label className="at-list-filter"><FunnelSimple size={14} aria-hidden="true" /><span className="at-sr">{placeholder}</span>
      <input type="text" className="at-input" placeholder={placeholder} value={draft} onChange={e => setDraft(e.target.value)} /></label>}
    {sorts && sorts.length > 1 && onSort && <span className="at-list-sort"><label><span className="at-sr">Order</span>
      <select className="at-input" value={sort || sorts[0][0]} onChange={e => onSort(e.target.value === sorts[0][0] ? "" : e.target.value)}>
        {sorts.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
      </select></label>{sortInfo}</span>}
    {children}
  </div>;
}

export const pageOffset = (page: string) => (Math.max(1, Number(page) || 1) - 1) * PAGE;
export const offsetPage = (offset: number) => offset <= 0 ? "" : String(Math.floor(offset / PAGE) + 1);
