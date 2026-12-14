/**
 * The pieces every list page of Art provenance is built from, so Records, Review, Places and Sources look and answer
 * alike: one search box, one title line, one row of tabs, one kind of filter button, one sortable heading, one footer,
 * one empty state. A page chooses what goes in them; it does not draw its own.
 */
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode, type Ref } from "react";
import { plainClick } from "../AppHeader";
import { LIVE_PAUSE, liveWorthy } from "./listModel";

const fmt = (n: number) => n.toLocaleString("en-US");

export const Glass = ({ size = 15 }: { size?: number }) => <svg aria-hidden="true" width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6"><circle cx="7" cy="7" r="5" /><path d="M11 11l4 4" /></svg>;
export const Caret = () => <svg aria-hidden="true" width="10" height="10" viewBox="0 0 10 10" fill="none" stroke="currentColor" strokeWidth="1.5"><path d="M2 4l3 3 3-3" /></svg>;
export const Cross = () => <svg aria-hidden="true" width="10" height="10" viewBox="0 0 10 10" fill="none" stroke="currentColor" strokeWidth="1.5"><path d="M2 2l6 6M8 2l-6 6" /></svg>;

/**
 * Words typed into a search box that the list follows. The list is asked after a short rest in the typing, at once on
 * Enter. The first change after a rest (Enter, leaving the box, or a pause long enough to have read the list) is a
 * new step of Back; the changes that follow replace it, so Back returns to the search before this one and not to each
 * letter of it.
 */
const READ_PAUSE = 2000;
export function useLive(q: string, apply: (words: string, push: boolean) => void) {
  const [typed, setTyped] = useState(q);
  const rested = useRef(true);
  const now = useRef(q); now.current = q;
  const to = useRef(apply); to.current = apply;
  // Back, Forward or a link put that address's words in the box. Words this box sent itself are already in it, and
  // the reader may have typed on since: those are never rewritten.
  const sent = useRef(q);
  const last = useRef(0);
  // Arriving at an address is a rest: what is typed next is a new step, and never replaces the page gone back to.
  useEffect(() => { if (q !== sent.current) { sent.current = q; rested.current = true; setTyped(q); } }, [q]);
  const send = useCallback((words: string) => {
    if (words === now.current) return;
    now.current = words; sent.current = words;
    to.current(words, rested.current || Date.now() - last.current > READ_PAUSE);
    rested.current = false; last.current = Date.now();
  }, []);
  useEffect(() => {
    const words = typed.trim();
    if (words === now.current || !liveWorthy(words)) return;
    const timer = setTimeout(() => send(words), LIVE_PAUSE);
    return () => clearTimeout(timer);
  }, [typed, send]);
  return {
    typed, setTyped,
    /** Enter: ask now, and let the next change be a new step. */
    enter: () => { send(typed.trim()); rested.current = true; },
    clear: () => { setTyped(""); send(""); },
    /** The box was left: the next change is a new step. */
    rest: () => { rested.current = true; },
  };
}

/**
 * The search box, the same wherever one appears: a glass, the words, a cross that clears them. Escape clears the words,
 * or leaves the box when it is empty. `look` only sizes it: "bar" in the dark header, "page" on the start page,
 * "menu" inside a filter's list.
 */
export function SearchBox({ value, onChange, onEnter, onClear, onRest, placeholder, label, look, hint, autoFocus, inputRef, children }: {
  value: string; onChange: (text: string) => void; onEnter?: () => void; onClear?: () => void; onRest?: () => void;
  placeholder: string; /** What it searches, for a screen reader. */ label: string; look: "bar" | "page" | "menu";
  /** A key that brings the cursor here, shown while the box is empty. */ hint?: string; autoFocus?: boolean; inputRef?: Ref<HTMLInputElement>; children?: ReactNode;
}) {
  const clear = () => { if (onClear) onClear(); else onChange(""); };
  return <form className={`pv-sbox pv-sbox-${look}`} role="search" onSubmit={e => { e.preventDefault(); onEnter?.(); }}>
    <Glass size={look === "page" ? 18 : look === "menu" ? 13 : 15} />
    <input ref={inputRef} aria-label={label} placeholder={placeholder} value={value} autoFocus={autoFocus} autoComplete="off" spellCheck={false}
      onChange={e => onChange(e.target.value)} onBlur={onRest}
      onKeyDown={e => { if (e.key !== "Escape") return; if (value) { e.preventDefault(); e.stopPropagation(); clear(); } else e.currentTarget.blur(); }} />
    {value ? <button type="button" className="pv-sbox-clear" aria-label="Clear the search" onMouseDown={e => e.preventDefault()} onClick={clear}><Cross /></button> : hint ? <kbd>{hint}</kbd> : null}
    {children}
  </form>;
}

/** A list page's title: what is listed, the count line under it, and the page's actions at the right. */
export function ListHead({ title, line, detail, children }: { title: string; line: string; /** The count line in full words, for its tooltip. */ detail?: string; children?: ReactNode }) {
  return <div className="pv-bar">
    <div className="pv-bar-title"><h1>{title}</h1><p className="pv-sub" role="status" title={detail}>{line}</p></div>
    {children}
  </div>;
}

export interface Tab { key: string; label: string; count?: number }
/**
 * The one split of a list into kinds, as underlined tabs on one line: All first, then the largest kinds with how many
 * each holds. The kinds that do not fit are in a "More" menu with their counts, so the row never wraps into a block.
 * A tab is a link, so it opens in a new window like any other; choosing the tab in use returns to All.
 */
export function Tabs({ label, tabs, current, all, hrefOf, onPick, first = 6 }: {
  label: string; tabs: Tab[]; current: string; /** How many All holds. */ all?: number; hrefOf: (key: string) => string; onPick: (key: string) => void; /** Tabs shown before "More". */ first?: number;
}) {
  // Where the menu opens: under its button, kept inside the window. Null while it is closed.
  const [at, setAt] = useState<{ left: number; top: number } | null>(null);
  const open = at !== null;
  const box = useRef<HTMLDivElement>(null);
  const toggle = () => {
    if (open || !box.current) { setAt(null); return; }
    const r = box.current.getBoundingClientRect();
    setAt({ left: Math.max(8, Math.min(r.left, innerWidth - 348)), top: r.bottom + 4 });      // 340 wide and 8 from the window's edge
  };
  useEffect(() => {
    if (!open) return;
    const close = () => setAt(null);
    const away = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) close(); };
    // Escape closes the menu and puts the focus back on its button, where the reader was.
    const esc = (e: globalThis.KeyboardEvent) => { if (e.key === "Escape") { close(); box.current?.querySelector("button")?.focus(); } };
    addEventListener("mousedown", away); addEventListener("keydown", esc); addEventListener("resize", close);
    return () => { removeEventListener("mousedown", away); removeEventListener("keydown", esc); removeEventListener("resize", close); };
  }, [open]);
  // How many tabs the row has room for: at most `first`, fewer where their names are long or the window narrow.
  // Whenever what the row shows could change width (the kinds, their counts, the tab in use, All's count, the row's
  // own width) it starts again from `first` and gives up one tab at a time until the last one drawn is inside the
  // row. Both steps run before the browser paints, so the reader never sees the row being tried.
  const row = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState(first);
  const [width, setWidth] = useState(0);
  const names = tabs.map(t => `${t.key}:${t.count ?? ""}`).join("|");
  useLayoutEffect(() => {
    const el = row.current;
    if (!el) return;
    const watch = new ResizeObserver(() => setWidth(el.clientWidth));
    watch.observe(el);
    return () => watch.disconnect();
  }, []);
  const drawn = `${first}|${names}|${current}|${all ?? ""}|${width}`;
  const measured = useRef("");
  useLayoutEffect(() => {
    const el = row.current;
    if (!el) return;
    if (measured.current !== drawn) {
      measured.current = drawn;
      if (room !== first) { setRoom(first); return; }      // start again from the most; this effect runs again at once
    }
    if (room <= 1) return;
    const links = Array.from(el.querySelectorAll<HTMLElement>("a[data-tab]"));
    if (links.some(a => a.offsetLeft + a.offsetWidth > el.clientWidth + 1)) setRoom(room - 1);
  }, [drawn, room, first]);
  // The tab in use is always on the row, wherever it falls in the order.
  const head = tabs.slice(0, Math.min(first, room));
  const shown = current && !head.some(t => t.key === current) ? [...head.slice(0, Math.max(0, head.length - 1)), ...tabs.filter(t => t.key === current)] : head;
  const rest = tabs.filter(t => !shown.includes(t));
  const link = (key: string, text: string, count: number | undefined) => <a key={key || "all"} data-tab={key || undefined} href={hrefOf(key)} aria-current={current === key ? "true" : undefined}
    onClick={e => { if (!plainClick(e)) return; e.preventDefault(); onPick(current === key ? "" : key); }}>{text}{count !== undefined && <span>{fmt(count)}</span>}</a>;
  return <nav className="pv-tabs" aria-label={label}>
    <div className="pv-tabs-row" ref={row}>
      {link("", "All", all)}
      {shown.map(t => link(t.key, t.label, t.count))}
    </div>
    {/* The button's place is kept even when every tab fits, so the row's width (and what fits in it) never depends on it. */}
    <div className="pv-tabs-more" ref={box} style={rest.length ? undefined : { visibility: "hidden" }} aria-hidden={rest.length ? undefined : true}
      onBlur={e => { if (open && !e.currentTarget.contains(e.relatedTarget as Node | null)) setAt(null); }}>
      <button type="button" className={`pv-tabs-morebtn${open ? " is-open" : ""}`} aria-expanded={open} tabIndex={rest.length ? undefined : -1} onClick={toggle}>More<span>{fmt(rest.length)}</span><Caret /></button>
      {at && rest.length > 0 && <div className="pv-menu pv-menu-fixed" style={at} role="group" aria-label={`More: ${label}`}>
        {rest.map(t => <a key={t.key} className="pv-choice" href={hrefOf(t.key)} onClick={e => { if (!plainClick(e)) return; e.preventDefault(); setAt(null); onPick(t.key); }}>
          <span>{t.label}</span>{t.count !== undefined && <span className="pv-count">{fmt(t.count)}</span>}</a>)}
      </div>}
    </div>
  </nav>;
}

/** A filter as a button: its name, or what it is set to with a cross that clears it. The button opens its choices under it. */
export function FilterButton({ name, value, onClear, children }: { name: string; value: string; onClear: () => void; children: (close: () => void) => ReactNode }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    const esc = (e: globalThis.KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    addEventListener("mousedown", away); addEventListener("keydown", esc);
    return () => { removeEventListener("mousedown", away); removeEventListener("keydown", esc); };
  }, [open]);
  return <div className="pv-filter" ref={box}>
    <button type="button" className={`pv-chip${value ? " is-on" : ""}${open ? " is-open" : ""}`} aria-expanded={open} onClick={() => setOpen(o => !o)}>
      {value ? <><span className="pv-chip-name">{name}</span>{value}</> : <>{name}<Caret /></>}
    </button>
    {value && <button type="button" className="pv-chip-clear" aria-label={`Remove the filter ${name}`} onClick={() => { setOpen(false); onClear(); }}><Cross /></button>}
    {open && <div className="pv-menu" role="group" aria-label={name}>{children(() => setOpen(false))}</div>}
  </div>;
}
/** A filter that is only on or off, drawn as the other filters are. */
export function FilterToggle({ name, on, count, onToggle }: { name: string; on: boolean; /** The entries it would leave. */ count?: number; onToggle: () => void }) {
  return <div className="pv-filter">
    <button type="button" className={`pv-chip${on ? " is-on" : ""}`} aria-pressed={on} onClick={onToggle}>{name}{!on && count !== undefined && <span className="pv-chip-count">{fmt(count)}</span>}</button>
    {on && <button type="button" className="pv-chip-clear" aria-label={`Remove the filter ${name}`} onClick={onToggle}><Cross /></button>}
  </div>;
}
/** The row of filters above a list, with one way to clear them all. */
export function Filters({ set, onClearAll, children }: { /** How many filters are set: one has its own cross, two or more also get "Clear filters". */ set: number; onClearAll: () => void; children: ReactNode }) {
  return <div className="pv-chips" role="region" aria-label="Filters">
    {children}
    {set > 1 && <button type="button" className="pv-link" onClick={onClearAll}>Clear filters</button>}
  </div>;
}

/** One choice in a filter's list, with the entries it would leave. */
export function Choice({ label, note, count, on, onPick }: { label: string; note?: string; count?: number; on: boolean; onPick: () => void }) {
  return <button type="button" className={`pv-choice${on ? " is-on" : ""}`} aria-pressed={on} onClick={onPick}>
    <span>{label}{note && <small> {note}</small>}</span>{count !== undefined && <span className="pv-count">{fmt(count)}</span>}
  </button>;
}
/** A list of named things to choose one from, with the search box that narrows it. */
export function NamedChoices({ items, chosen, placeholder, onPick, first = 10 }: { items: { id: string; name: string; note?: string; count?: number }[]; chosen: string; placeholder: string; onPick: (id: string) => void; first?: number }) {
  const [text, setText] = useState("");
  const said = text.trim().toLowerCase();
  const shown = (said ? items.filter(i => i.name.toLowerCase().includes(said)) : items).slice(0, said ? 30 : first);
  return <>
    {items.length > first && <SearchBox look="menu" label={placeholder} placeholder={placeholder} value={text} onChange={setText} autoFocus />}
    {shown.map(i => <Choice key={i.id} label={i.name} note={i.note} count={i.count} on={i.id === chosen} onPick={() => onPick(i.id === chosen ? "" : i.id)} />)}
    {!shown.length && <p className="pv-menu-none">No matches</p>}
    {!said && items.length > first && <p className="pv-menu-none">{fmt(items.length - first)} more. Type to search.</p>}
  </>;
}

/**
 * A column heading that sorts: an arrow up for A to Z or smallest first, down for the reverse. An order that runs one
 * way only (`fixed`, best match first) is shown but is not a button once it is in use.
 */
export function SortHead({ label, on, desc, onSort, className, fixed }: { label: string; on: boolean; desc: boolean; onSort: () => void; className?: string; fixed?: boolean }) {
  if (fixed && on) return <th className={className} aria-sort="descending"><span className="pv-sort">{label}<span className="pv-sort-mark" aria-hidden="true">↓</span></span></th>;
  return <th className={className} aria-sort={on ? (desc ? "descending" : "ascending") : undefined}>
    <button type="button" className="pv-sort" onClick={onSort} title={on ? "Reverse the order" : `Sort by ${label.toLowerCase()}`}>{label}<span className="pv-sort-mark" aria-hidden="true">{on ? (desc ? "↓" : "↑") : ""}</span></button>
  </th>;
}

/** The foot of a list: which rows are shown of how many, and the way to the next and the previous page. */
export function Foot({ from, to, total, onPrev, onNext, children }: { from: number; to: number; total: number; /** Absent on the first page. */ onPrev?: () => void; /** Absent on the last. */ onNext?: () => void; children?: ReactNode }) {
  return <div className="pv-foot">
    <span>{fmt(from)}–{fmt(to)} of {fmt(total)}</span>
    {children}
    {(onPrev || onNext) && <span className="pv-pager">
      <button type="button" className="pv-btn" disabled={!onPrev} onClick={onPrev}>Previous</button>
      <button type="button" className="pv-btn" disabled={!onNext} onClick={onNext}>Next</button>
    </span>}
  </div>;
}

export interface EmptyAction { label: string; onClick?: () => void; href?: string }
/** A list with nothing in it: what was asked, and each way back to something. The last action is the main one. */
export function Empty({ title, text, actions }: { title: string; text: string; actions: EmptyAction[] }) {
  return <div className="pv-empty">
    <h2>{title}</h2>
    <p>{text}</p>
    {actions.length > 0 && <p className="pv-empty-actions">{actions.map((a, i) => { const cls = `pv-btn${i === actions.length - 1 ? " is-primary" : ""}`;
      return a.href ? <a key={a.label} className={cls} href={a.href}>{a.label}</a> : <button key={a.label} type="button" className={cls} onClick={a.onClick}>{a.label}</button>; })}</p>}
  </div>;
}

export const Problem = ({ what, retry }: { what: string; retry: () => void }) => <p className="pv-problem" role="alert">Couldn’t load {what}. <button type="button" className="pv-link" onClick={retry}>Retry</button></p>;
export const ListSkeleton = () => <div className="pv-skel-block pv-list-skel" aria-busy="true" aria-label="Loading"><i style={{ width: "30%" }} /><i style={{ width: "88%" }} /><i style={{ width: "80%" }} /><i style={{ width: "84%" }} /><i style={{ width: "60%" }} /></div>;

export type ExploreView = "list" | "map" | "places" | "collections" | "sales" | "network";

/** Unified view switcher shared across Explore (List, Map, Places, Collections, Sales, Network). */
export function ExploreSwitch({
  current,
  onList,
  onMap,
  onPlaces,
  onCollections,
  onSales,
  onNetwork,
}: {
  current: ExploreView;
  onList?: () => void;
  onMap?: () => void;
  onPlaces?: () => void;
  onCollections?: () => void;
  onSales?: () => void;
  onNetwork?: () => void;
}) {
  const item = (key: ExploreView, label: string, href: string, onClick?: () => void) =>
    onClick ? (
      <button key={key} type="button" aria-pressed={current === key} onClick={onClick}>
        {label}
      </button>
    ) : (
      <a key={key} href={href} className={current === key ? "is-on" : undefined} aria-current={current === key ? "page" : undefined}>
        {label}
      </a>
    );
  return (
    <div className="pv-seg pv-seg-words pv-explore-switch" role="group" aria-label="Explore view">
      {item("list", "List", "/provenance/find", onList)}
      {item("map", "Map", "/provenance/find?view=map", onMap)}
      {item("places", "Places", "/provenance/places", onPlaces)}
      {item("collections", "Collections", "/provenance/collections", onCollections)}
      {item("sales", "Sales", "/provenance/sales", onSales)}
      {item("network", "Network", "/provenance/network", onNetwork)}
    </div>
  );
}

/** Unified reference & QA switcher shared across Data (Sources & Coverage, Frameworks & Authorities, OCR Verification). */
export function DataSwitch({ current }: { current: "sources" | "frameworks" | "ocr" }) {
  return (
    <div className="pv-seg pv-seg-words pv-explore-switch" role="group" aria-label="Data section">
      <a href="/provenance/sources" className={current === "sources" ? "is-on" : undefined} aria-current={current === "sources" ? "page" : undefined}>
        Sources &amp; Coverage
      </a>
      <a href="/provenance/frameworks" className={current === "frameworks" ? "is-on" : undefined} aria-current={current === "frameworks" ? "page" : undefined}>
        Frameworks &amp; Authorities
      </a>
      <a href="/provenance/ocr-queue" className={current === "ocr" ? "is-on" : undefined} aria-current={current === "ocr" ? "page" : undefined}>
        OCR Verification
      </a>
    </div>
  );
}
