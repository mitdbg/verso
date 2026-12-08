import { useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from "react";
import { CaretDown, CaretUp, X } from "@phosphor-icons/react";
import { FAMILY_SINGULAR, yearLabel, yearRange, type FamilyId, type Filter, type Period, type Timeline, type ViewPeriod } from "./api";
import { binLabel } from "./Histogram";
import { FAMILY_COLORS } from "./palette";

/** Shorter names along the axis, where the band is narrow. */
const SHORTER: Record<string, string> = { "Early Roman Empire": "Roman", "Late Period Egypt": "Late Period", "Ptolemaic Egypt": "Ptolemaic",
  "Roman Egypt": "Roman", "Middle Geometric": "Geometric", "Early Geometric": "Geometric", "Macedonian Egypt": "Macedonian" };

type StripTimeline = Timeline & { broad?: number; broad_years?: number };

/**
 * The timeline along the bottom of the map. It counts what the map shows: records at the places
 * in view, of the types that are on, each record once (the service's view summary). A record
 * dated within three centuries counts in each century it overlaps, as the year filter does; a
 * broader date is spread thinly over its span and drawn faint, so a culture's 7,000 years do not
 * stand as full bars. The periods named along the axis are those the records in view carry.
 * Drag across the bars, choose a period, or use the arrow keys to set the years for map and list.
 *
 * On the Objects lists it shows that list's own records instead (mapped or not), named by `caption`.
 */
export interface StripWords {
  /** What the bars count, and the unit of a bar ("records", "century"). */
  noun: [string, string]; per: string; many?: [string, string]; year: (y: number) => string; label: (start: number, end: number) => string;
  colors: Record<string, string>;
  /** The years one bar spans. */
  binYears: number;
  /** Draw every bar from the first to the last, even where the early ones hold few. */
  keepAll?: boolean;
}
const ANCIENT_WORDS: StripWords = { noun: ["record", "records"], per: "century", year: y => yearLabel(y), label: binLabel, colors: FAMILY_COLORS, binYears: 100 };

export function TimeStrip({ timeline, filter, periods, allPeriods, onChange, compact, types, loading, caption, note, error, typeFilter, words = ANCIENT_WORDS }: {
  words?: StripWords;
  /** A record-type filter (from a link) leaves none of the types on the map: clear it. */
  typeFilter?: () => void;
  /** The answer could not be loaded: the strip says so, with this to try again. */
  error?: () => void;
  timeline: StripTimeline | null; filter: Filter; periods: ViewPeriod[]; allPeriods: Period[];
  onChange: (next: Partial<Filter>) => void; compact: boolean; types: string[]; loading: boolean;
  /** What the bars count when it is not the map's view (the Objects lists). */
  caption?: string;
  /** A filter the page does not show (a record type or property set elsewhere), with a way to clear it. */
  note?: ReactNode;
}) {
  const [choice, setChoice] = useState<boolean | null>(null);
  const open = choice ?? true;
  const period = allPeriods.find(p => p.id === filter.period);
  const from = filter.from ? Number(filter.from) : period?.start ?? null;
  const to = filter.to ? Number(filter.to) : period?.end ?? null;
  const dated = !!(filter.period || filter.from || filter.to);
  const chosen = period ? period.short : from !== null && to !== null ? (words === ANCIENT_WORDS ? yearRange(from, to) : `${words.year(from)}–${words.year(to)}`) : from !== null ? `from ${words.year(from)}` : to !== null ? `until ${words.year(to)}` : "All dates";
  const what = types.length === 1 ? (words === ANCIENT_WORDS ? FAMILY_SINGULAR[types[0] as FamilyId][1] : words.noun[1]) : words.noun[1];
  const Want = `${what[0].toUpperCase()}${what.slice(1)}`;
  const rule = caption || (compact ? `${Want} in view` : `${Want} in this map view, per ${words.per}`);
  return <section className={`at-strip at-strip2${open ? " is-open" : ""}`} aria-label="Timeline">
    <div className="at-strip-head">
      <button type="button" className="at-strip-toggle" aria-expanded={open} onClick={() => setChoice(!open)} title={open ? "Hide the timeline" : "Show the timeline"}>
        <strong>{chosen}</strong>{open ? <CaretDown size={12} aria-hidden="true" /> : <CaretUp size={12} aria-hidden="true" />}
      </button>
      {dated && <button type="button" className="at-strip-clear" onClick={() => onChange({ period: "", from: "", to: "" })} aria-label="Clear the dates" title="Clear the dates"><X size={12} aria-hidden="true" /></button>}
      {open && <span className="at-strip-rule">{rule}{!compact && timeline?.broad ? <> · <i className="at-faint-key" aria-hidden="true" />{`broad dates (over ${timeline.broad_years || 300} years) spread thin`}</> : null}
        {!compact && timeline?.undated ? ` · ${timeline.undated.toLocaleString()} undated not shown` : null}</span>}
      {note && <span className="at-strip-note2">{note}</span>}
    </div>
    {open && <div className="at-strip-body">
      {error ? <p className="at-strip-empty at-warn" role="alert">The timeline could not be loaded. <button type="button" className="at-link" onClick={error}>Try again</button></p>
        : !types.length && typeFilter ? <p className="at-muted at-strip-empty">The record-type filter hides every type on the map. <button type="button" className="at-link" onClick={typeFilter}>Clear the record-type filter</button></p>
        : !types.length ? <p className="at-muted at-strip-empty">No record types are on the map. Turn some on under Layers.</p>
        : timeline ? <ViewHistogram data={timeline} from={from} to={to} periods={periods} compact={compact} loading={loading}
        onRange={(a, b) => onChange({ from: String(a), to: String(b), period: "" })} onPeriod={id => onChange({ period: id, from: "", to: "" })}
        onClear={() => onChange({ from: "", to: "", period: "" })} noun={types.length === 1 && words === ANCIENT_WORDS ? FAMILY_SINGULAR[types[0] as FamilyId] : words.noun} words={words} />
        : <span className="at-strip-loading" role="status" aria-label="Loading the timeline" />}
    </div>}
  </section>;
}

/** The centuries worth drawing: those holding records (and a margin), at least ten. */
export function visibleRange(bins: Timeline["bins"]): [number, number] {
  const weight = bins.map(b => b.total + (b.spread || 0));
  const floor = Math.max(0.5, Math.max(0, ...weight) * 0.004);
  let lo = weight.findIndex(w => w >= floor), hi = weight.length - 1 - [...weight].reverse().findIndex(w => w >= floor);
  if (lo < 0) { lo = 0; hi = bins.length - 1; }
  lo = Math.max(0, lo - 1); hi = Math.min(bins.length - 1, hi + 1);
  while (hi - lo + 1 < 10 && !(lo === 0 && hi === bins.length - 1)) { if (lo > 0) lo--; if (hi - lo + 1 < 10 && hi < bins.length - 1) hi++; }
  return [lo, hi];
}

/**
 * The years named under the bars: round years (a multiple of the bar's years times a step that leaves room), each at
 * the left edge of the bar that starts there, left to right. Bars are drawn equally wide, so a label is placed by its
 * bar, not by its year: a first bar cut short by the first year (1683–1699 in bars of 20) would otherwise shift every
 * label off its bar.
 */
export function axisTicks(bins: { start: number; end: number }[], binYears: number, compact: boolean): { year: number; left: number }[] {
  const n = bins.length;
  if (!n) return [];
  const every = [1, 2, 4, 5, 10, 20].find(e => n / e <= (compact ? 4 : 10)) || 20;
  const step = binYears * every;
  return bins.map((b, i) => ({ year: b.start, left: (i / n) * 100 }))
    .filter(t => ((t.year % step) + step) % step === 0 && t.left < 92)
    .sort((a, b) => a.year - b.year);
}

function ViewHistogram({ data, from, to, periods, compact, loading, onRange, onPeriod, onClear, noun, words }: {
  words: StripWords;
  data: StripTimeline; from: number | null; to: number | null; periods: ViewPeriod[]; compact: boolean; loading: boolean;
  onRange: (a: number, b: number) => void; onPeriod: (id: string) => void; onClear: () => void; noun: [string, string];
}) {
  const track = useRef<HTMLDivElement>(null);
  const [drag, setDrag] = useState<[number, number] | null>(null);
  const moving = useRef<{ anchor: number; moved: boolean; x: number } | null>(null);
  if (!data.bins.some(b => b.total || (b.spread || 0) >= 0.01)) return <p className="at-muted at-strip-empty">
    No dated records of the types on the map in this view. Move the map, or turn on more types under Layers.</p>;
  const [lo, hi] = words.keepAll ? [0, data.bins.length - 1] : visibleRange(data.bins);
  const bins = data.bins.slice(lo, hi + 1);
  const n = bins.length;
  const axisStart = bins[0].start, axisEnd = bins[n - 1].end + 1;
  const x = (year: number) => Math.min(100, Math.max(0, ((year - axisStart) / (axisEnd - axisStart)) * 100));
  const top = Math.max(1, ...bins.map(b => b.total + (b.spread || 0)));
  const families = (Object.keys(words.colors) as FamilyId[]).filter(f => bins.some(b => b.counts[f] || b.spread_counts?.[f]));
  const sel = (() => {
    if (from === null && to === null) return null;
    let a = 0, b = n - 1;
    if (from !== null) { a = bins.findIndex(bin => bin.end >= from); if (a < 0) a = n - 1; }
    if (to !== null) { b = -1; bins.forEach((bin, i) => { if (bin.start <= to) b = i; }); if (b < 0) b = 0; }
    return [Math.min(a, b), Math.max(a, b)] as [number, number];
  })();
  const shown = drag ?? sel;
  const at = (clientX: number) => {
    const box = track.current?.getBoundingClientRect();
    if (!box || !box.width) return 0;
    return Math.min(n - 1, Math.max(0, Math.floor(((clientX - box.left) / box.width) * n)));
  };
  const commit = (a: number, b: number) => { const l = Math.min(a, b), h = Math.max(a, b); onRange(bins[l].start, bins[h].end); };
  const down = (event: PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    moving.current = { anchor: at(event.clientX), moved: false, x: event.clientX };
    track.current?.setPointerCapture(event.pointerId);
  };
  const move = (event: PointerEvent<HTMLDivElement>) => {
    const m = moving.current;
    if (!m) return;
    if (Math.abs(event.clientX - m.x) > 3) m.moved = true;
    if (m.moved) { const i = at(event.clientX); setDrag([Math.min(m.anchor, i), Math.max(m.anchor, i)]); }
  };
  const up = (event: PointerEvent<HTMLDivElement>) => {
    const m = moving.current;
    moving.current = null;
    if (!m) return;
    const i = at(event.clientX);
    setDrag(null);
    if (m.moved) commit(m.anchor, i);
    else if (shown && shown[0] === i && shown[1] === i) onClear(); else commit(i, i);
  };
  // Left and Right move the range a century; Shift with them widens or narrows it from the end; Escape clears.
  const key = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Escape" && sel) { event.preventDefault(); onClear(); return; }
    const step = event.key === "ArrowLeft" ? -1 : event.key === "ArrowRight" ? 1 : 0;
    if (!step) return;
    event.preventDefault();
    if (!sel) { const i = step < 0 ? n - 1 : 0; commit(i, i); return; }   // the first press chooses one century
    const cur = sel;
    if (event.shiftKey) { const b = Math.min(n - 1, Math.max(cur[0], cur[1] + step)); commit(cur[0], b); return; }
    const width = cur[1] - cur[0];
    const a = Math.min(n - 1 - width, Math.max(0, cur[0] + step));
    commit(a, a + width);
  };
  const ticks = axisTicks(bins, words.binYears, compact);
  const label = (b: typeof bins[number]) => `${words.label(b.start, b.end)}: ${b.total.toLocaleString()} ${b.total === 1 ? noun[0] : noun[1]} dated in or near ${words.per === "century" ? "this century" : "these years"}${b.spread && b.spread >= 0.5 ? `, plus about ${Math.round(b.spread).toLocaleString()} spread from broad dates` : ""}`;
  const range = shown ? words.label(bins[shown[0]].start, bins[shown[1]].end) : "all years";
  return <figure className={`at-vhist${loading ? " is-updating" : ""}`}>
    <div className="at-vhist-track" ref={track} style={{ height: compact ? 40 : 52 }} tabIndex={0} role="slider"
      aria-label="Years shown on the map. Left and Right move the range, Shift widens it, Escape clears; drag across the bars to choose years."
      aria-valuetext={range} aria-valuemin={axisStart} aria-valuemax={axisEnd - 1} aria-valuenow={shown ? bins[shown[0]].start : axisStart}
      onPointerDown={down} onPointerMove={move} onPointerUp={up} onKeyDown={key} onPointerCancel={() => { moving.current = null; setDrag(null); }}>
      {bins.map((b, i) => {
        const inside = !shown || (i >= shown[0] && i <= shown[1]);
        const solid = (b.total / top) * 100, faint = ((b.spread || 0) / top) * 100;
        return <span key={b.start} className={`at-vbar${inside ? "" : " is-out"}`} title={label(b)}>
          {faint >= 0.5 && <span className="at-vbar-faint" style={{ height: `${faint}%` }}>{families.map(f => b.spread_counts?.[f] ? <i key={f} style={{ flexGrow: b.spread_counts[f], background: words.colors[f] }} /> : null)}</span>}
          <span className="at-vbar-solid" style={{ height: `${b.total ? Math.max(2, solid) : 0}%` }}>{families.map(f => b.counts[f] ? <i key={f} style={{ flexGrow: b.counts[f], background: words.colors[f] }} /> : null)}</span>
        </span>;
      })}
      {shown && <span className="at-vhist-range" aria-hidden="true" style={{ left: `${(shown[0] / n) * 100}%`, width: `${((shown[1] - shown[0] + 1) / n) * 100}%` }} />}
    </div>
    {periods.length > 0 && <div className="at-vhist-periods" role="group" aria-label="Periods in view">
      {periods.filter(p => p.end > axisStart && p.start < axisEnd).map(p => {
        const l = x(p.start), r = x(p.end);
        const short = SHORTER[p.short] || p.short;
        const wide = (r - l) * (compact ? 3.2 : 9) > short.length * 6.5;
        return <button key={p.id} type="button" className="at-vperiod" style={{ left: `${l}%`, width: `${Math.max(0.5, r - l)}%` }} title={`${p.label}: show these years`}
          aria-label={`${p.short}, ${yearRange(p.start, p.end)}: show these years`} onClick={() => onPeriod(p.id)}>{wide ? short : ""}</button>;
      })}
    </div>}
    <div className="at-vhist-axis" aria-hidden="true">
      {ticks.map(t => <span key={t.year} style={{ left: `${t.left}%` }}>{words.year(t.year || 1)}</span>)}
    </div>
  </figure>;
}
