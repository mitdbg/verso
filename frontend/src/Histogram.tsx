import { useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { COIN_FAMILIES, FAMILY_LABELS, FAMILY_SINGULAR, MAP_FAMILIES, plural, yearLabel, type FamilyId, type Timeline, type TimelineBin } from "./api";
import { FAMILY_COLORS } from "./palette";

/** "400–301 BCE", "1–99 CE": a bin's years as a reader writes them (there is no year 0). */
export function binLabel(start: number, end: number): string {
  const a = start === 0 ? 1 : start, b = end === 0 ? -1 : end;
  if (a < 0 && b < 0) return `${-a}–${-b} BCE`;
  if (a > 0 && b > 0) return `${a}–${b} CE`;
  return `${yearLabel(a)} – ${yearLabel(b)}`;
}

/** How a timeline counts, in one sentence. Every histogram and the lists it filters use this rule. */
export const COUNT_RULE = "A record counts in every century its date range overlaps, so a bar matches the list its years open.";

/** The bins a year range covers: [first, last] indices, or null when there is no range. */
export function selection(bins: TimelineBin[], from: number | null, to: number | null): [number, number] | null {
  if ((from === null && to === null) || !bins.length) return null;
  let first = 0, last = bins.length - 1;
  if (from !== null) { first = bins.findIndex(b => b.end >= from); if (first < 0) first = bins.length - 1; }
  if (to !== null) { last = -1; bins.forEach((b, i) => { if (b.start <= to) last = i; }); if (last < 0) last = 0; }
  return [Math.min(first, last), Math.max(first, last)];
}



/**
 * Dated records per century, stacked by record type. The one histogram: the
 * timeline strip on the map, a page's When section and both sides of a
 * comparison draw this component over the same bins, so they can be compared.
 *
 * With `onRange` it sets the years: choose a bar, drag across bars, or move
 * either handle (pointer or arrow keys).
 */
export function Histogram({ data, from, to, onRange, onClear, max, height = 72, caption = true, label = "Dated records by century", narrow, calendar }: {
  data: Timeline; from: number | null; to: number | null;
  onRange?: (start: number, end: number) => void; onClear?: () => void;
  /** The count the tallest bar stands for, when two histograms share a scale. */
  max?: number; height?: number; caption?: boolean; label?: string;
  /** In a narrow column the axis names fewer years. */
  narrow?: boolean;
  /**
   * The bins are modern calendar years, not centuries of antiquity (a museum's acquisitions per
   * decade): years are written plainly ("1920–1929") and the caption is `note`, since a record
   * then counts in one bin only.
   */
  calendar?: { note: string };
}) {
  const track = useRef<HTMLDivElement>(null);
  const [drag, setDrag] = useState<[number, number] | null>(null);
  const moving = useRef<{ anchor: number; moved: boolean; handle: boolean; x: number } | null>(null);
  const bins = data.bins;
  if (!bins.length || !data.dated) return <p className="at-muted">No dated records{data.undated ? ` (${data.undated.toLocaleString()} undated)` : ""}.</p>;
  const top = Math.max(max ?? 0, ...bins.map(b => b.total), 1);
  const families = [...new Set([...MAP_FAMILIES, ...COIN_FAMILIES])].filter(f => bins.some(b => b.counts[f]));
  const year = (y: number) => calendar ? String(y) : yearLabel(y || 1);
  const span = (b: TimelineBin) => calendar ? `${b.start}–${b.end}` : binLabel(b.start, b.end);
  const chosen = drag ?? selection(bins, from, to);
  const n = bins.length;
  const at = (clientX: number) => {
    const box = track.current?.getBoundingClientRect();
    if (!box || !box.width) return 0;
    return Math.min(n - 1, Math.max(0, Math.floor(((clientX - box.left) / box.width) * n)));
  };
  const commit = (a: number, b: number) => {
    const lo = Math.min(a, b), hi = Math.max(a, b);
    if (lo === 0 && hi === n - 1 && onClear) onClear(); else onRange?.(bins[lo].start, bins[hi].end);
  };
  const down = (event: PointerEvent<HTMLDivElement>, handle?: 0 | 1) => {
    if (!onRange || event.button !== 0) return;
    const current = chosen ?? [0, n - 1];
    const anchor = handle === undefined ? at(event.clientX) : current[handle === 0 ? 1 : 0];
    moving.current = { anchor, moved: false, handle: handle !== undefined, x: event.clientX };
    track.current?.setPointerCapture(event.pointerId);
    if (handle !== undefined) { event.stopPropagation(); setDrag(current); }
  };
  const move = (event: PointerEvent<HTMLDivElement>) => {
    const m = moving.current;
    if (!m) return;
    if (Math.abs(event.clientX - m.x) > 3) m.moved = true;
    if (!m.moved) return;
    const i = at(event.clientX);
    setDrag([Math.min(m.anchor, i), Math.max(m.anchor, i)]);
  };
  const up = (event: PointerEvent<HTMLDivElement>) => {
    const m = moving.current;
    moving.current = null;
    if (!m) return;
    const i = at(event.clientX);
    setDrag(null);
    if (m.moved) commit(m.anchor, i);
    else if (m.handle) return;   // a handle pressed and released without a drag changes nothing
    else if (bins[i].total) {
      // A plain click chooses one century; clicking the chosen one again clears the years.
      const only = chosen && chosen[0] === i && chosen[1] === i;
      if (only && onClear) onClear(); else commit(i, i);
    }
  };
  const key = (event: KeyboardEvent<HTMLButtonElement>, handle: 0 | 1) => {
    const step = event.key === "ArrowLeft" ? -1 : event.key === "ArrowRight" ? 1 : event.key === "PageDown" ? -5 : event.key === "PageUp" ? 5 : 0;
    if (!step) return;
    event.preventDefault();
    const current = chosen ?? [0, n - 1];
    const next: [number, number] = [...current];
    next[handle] = Math.min(n - 1, Math.max(0, current[handle] + step));
    if (next[0] > next[1]) return;
    commit(next[0], next[1]);
  };
  // The bars are one Tab stop: Left, Right, Home and End move between the centuries that hold records.
  const filled = bins.map((b, i) => b.total ? i : -1).filter(i => i >= 0);
  const tabBar = chosen && bins[chosen[0]]?.total ? chosen[0] : filled[0];
  const barKey = (event: KeyboardEvent<HTMLButtonElement>, i: number) => {
    const at = filled.indexOf(i);
    const to = event.key === "ArrowLeft" ? filled[at - 1] : event.key === "ArrowRight" ? filled[at + 1] : event.key === "Home" ? filled[0] : event.key === "End" ? filled[filled.length - 1] : undefined;
    if (to === undefined || at < 0) return;
    event.preventDefault();
    (event.currentTarget.parentElement?.children[to] as HTMLElement | undefined)?.focus();
  };
  const pct = (i: number) => `${(i / n) * 100}%`;
  const every = calendar ? (n > 12 ? 2 : 1) : narrow ? 20 : n > 24 ? 10 : 5;
  // No year is named so near the right edge that it would be cut off.
  const ticks = bins.map((b, i) => ({ b, i })).filter(({ b, i }) => (b.start / (data.width || 100)) % every === 0 && i / n < (narrow ? 0.8 : 0.86));
  const barLabel = (b: TimelineBin) => `${span(b)}: ${families.filter(f => b.counts[f]).map(f => plural(b.counts[f] as number, FAMILY_SINGULAR[f])).join(", ") || "no records"}`;
  const handles = onRange ? (chosen ?? [0, n - 1]) : null;

  return <figure className={`at-hist${onRange ? " is-live" : ""}`}>
    <div className="at-hist-track" ref={track} style={{ height }} onPointerDown={e => down(e)} onPointerMove={move} onPointerUp={up}
      onPointerCancel={() => { moving.current = null; setDrag(null); }}>
      <div className="at-hist-bars" role={onRange ? "group" : "img"} aria-label={calendar ? `${label}. ${calendar.note}` : `${label}. ${COUNT_RULE}`}>
        {bins.map((b, i) => {
          const inside = !chosen || (i >= chosen[0] && i <= chosen[1]);
          const text = barLabel(b);
          const stack = <span className="at-hist-stack" style={{ height: `${b.total ? Math.max(3, (b.total / top) * 100) : 0}%` }}>
            {families.map(f => b.counts[f] ? <span key={f} style={{ flexGrow: b.counts[f], background: FAMILY_COLORS[f] }} /> : null)}</span>;
          return onRange
            ? <button key={b.start} type="button" className={`at-hist-bar${inside ? "" : " is-out"}`} title={text} aria-label={text}
              aria-pressed={!!chosen && inside} aria-disabled={!b.total} tabIndex={i === tabBar ? 0 : -1} onKeyDown={e => barKey(e, i)}
              // Pointer presses are handled on the track (they may become a drag); this is the keyboard and assistive technology.
              onClick={e => { if (e.detail === 0 && b.total) commit(i, i); }}>{stack}</button>
            : <span key={b.start} className={`at-hist-bar${inside ? "" : " is-out"}`} title={text}>{stack}</span>;
        })}
      </div>
      {handles && chosen && <span className="at-hist-range" aria-hidden="true" style={{ left: pct(handles[0]), width: pct(handles[1] - handles[0] + 1) }} />}
      {handles && ([0, 1] as const).map(h => <button key={h} type="button" className="at-hist-handle" role="slider"
        style={{ left: pct(h === 0 ? handles[0] : handles[1] + 1) }}
        aria-label={h === 0 ? "From year" : "To year"} aria-valuemin={bins[0].start} aria-valuemax={bins[n - 1].end}
        aria-valuenow={h === 0 ? bins[handles[0]].start : bins[handles[1]].end}
        aria-valuetext={yearLabel(h === 0 ? bins[handles[0]].start || 1 : bins[handles[1]].end)}
        onPointerDown={e => down(e as unknown as PointerEvent<HTMLDivElement>, h)} onKeyDown={e => key(e, h)} />)}
    </div>
    <div className="at-hist-axis" aria-hidden="true">
      {ticks.map(({ b, i }) => <span key={b.start} style={{ left: pct(i) }}>{year(b.start)}</span>)}
    </div>
    {caption && <figcaption className="at-hist-caption">
      {families.length > 1 && <span className="at-legend-inline">{families.map(f => <span key={f}><i style={{ background: FAMILY_COLORS[f as FamilyId] }} />{FAMILY_LABELS[f]}</span>)}</span>}
      {calendar ? <span>{calendar.note}</span> : <span title={COUNT_RULE}>{data.dated.toLocaleString()} dated{data.undated ? ` · ${data.undated.toLocaleString()} undated` : ""} · counted in every century a record’s dates overlap</span>}
    </figcaption>}
  </figure>;
}
