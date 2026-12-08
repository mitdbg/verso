import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Funnel, X } from "@phosphor-icons/react";
import { api, FACET_KINDS, FAMILY_SHORT, facetLabel, facetList, facetOfKind, shortDataset, withFacet, yearLabel, yearRange,
  type AtlasConfig, type FamilyId, type Facets, type Filter, type Period } from "./api";
import { useLoad } from "./useLoad";

/** "300 BCE", "300 BC", "-300", "AD 14", "14 CE", "14" → signed year, null when empty, NaN when unreadable. */
export function parseYear(text: string): number | null {
  const t = text.trim().toUpperCase().replace(/\./g, "");
  if (!t) return null;
  const m = /^(AD\s*)?(-?\d{1,4})\s*(BCE|BC|CE|AD)?$/.exec(t);
  if (!m) return NaN;
  const n = Number(m[2]);
  if (m[3] === "BCE" || m[3] === "BC") return -Math.abs(n);
  return n;
}
const showYear = (value: string) => value ? yearLabel(Number(value)) : "";

export const periodsInOrder = (periods: Period[]) => [...periods].sort((a, b) => (a.start ?? 0) - (b.start ?? 0) || (a.end ?? 0) - (b.end ?? 0));

/**
 * What choosing a period counts, in a sentence: the regional periods that fall
 * inside it are counted with it; ones that only partly overlap are not.
 */
export function periodNote(period: Period, all: Period[]): { counted: string; left: Period[] } {
  const name = (id: string) => all.find(p => p.id === id);
  const inc = (period.includes || []).map(name).filter((p): p is Period => !!p);
  const left = (period.partial || []).map(name).filter((p): p is Period => !!p);
  return { counted: inc.length ? `${period.short} also counts records dated to ${inc.map(p => p.short).join(" and ")}.` : "", left };
}

/** Which controls a view's filter bar shows. Places filters by record type; Objects is one type; Texts only by date. */
export type FilterScope = "places" | "objects" | "texts";

/**
 * The one filter bar, shown on the lists and on a place: record type, period or
 * years (the same filter the timeline on the map sets), the properties of the
 * chosen type, and every active filter as a chip with its own remove button.
 */
export function FilterBar({ filter, config, scope, family, periodCounts, onChange }: {
  filter: Filter; config: AtlasConfig; scope: FilterScope; periodCounts: Record<string, number> | null;
  /** The record type the Objects list shows (museum objects, coin hoards or coins). */
  family?: FamilyId;
  onChange: (next: Partial<Filter>) => void;
}) {
  const id = useId();
  const [from, setFrom] = useState(showYear(filter.from));
  const [to, setTo] = useState(showYear(filter.to));
  const [problem, setProblem] = useState("");
  useEffect(() => { setFrom(showYear(filter.from)); setTo(showYear(filter.to)); setProblem(""); }, [filter.from, filter.to]);
  const families = scope === "objects" ? [family || "objects" as FamilyId] : scope === "texts" ? [] : (filter.fam ? filter.fam.split(",") as FamilyId[] : family ? [family] : []);
  const single = families.length === 1 && families[0] !== "texts" ? families[0] : null;
  const facets = useLoad<Facets>(single ? `${single}|${filter.period}|${filter.from}|${filter.to}|${filter.facet}|${filter.ds}` : null,
    signal => api.facets(single!, filter, signal));
  const shownFacets = facets.data || (facets.previous?.family === single ? facets.previous : null);
  const applyYears = () => {
    const a = parseYear(from), b = parseYear(to);
    if (Number.isNaN(a) || Number.isNaN(b)) { setProblem("Write years like 300 BCE or 14 CE."); return; }
    if (a !== null && b !== null && a > b) { setProblem("The first year is after the last year."); return; }
    setProblem("");
    const nextFrom = a === null ? "" : String(a), nextTo = b === null ? "" : String(b);
    if (nextFrom !== filter.from || nextTo !== filter.to) onChange({ from: nextFrom, to: nextTo, period: "" });
  };
  const datasets = new Map(config.datasets.map(d => [d.id, d]));
  const period = config.periods.find(p => p.id === filter.period);
  const note = period ? periodNote(period, config.periods) : null;
  const active: { key: string; label: string; clear: Partial<Filter> }[] = [];
  if (scope === "places" && filter.fam) active.push({ key: "fam", label: families.map(f => FAMILY_SHORT[f]).join(", "), clear: { fam: "", facet: "", ds: "" } });
  if (filter.period) active.push({ key: "period", label: period?.short || "Period", clear: { period: "" } });
  if (filter.from || filter.to) active.push({ key: "years", label: filter.from && filter.to ? yearRange(Number(filter.from), Number(filter.to))
    : filter.from ? `from ${yearLabel(Number(filter.from))}` : `until ${yearLabel(Number(filter.to))}`, clear: { from: "", to: "" } });
  if (scope !== "texts") for (const f of facetList(filter.facet))
    active.push({ key: f, label: facetLabel(f), clear: { facet: withFacet(filter.facet, f.split(":")[0], "") } });
  if (scope !== "texts" && filter.ds) active.push({ key: "ds", label: shortDataset(datasets.get(filter.ds)?.title, filter.ds), clear: { ds: "" } });
  const order = Object.keys(FACET_KINDS);
  const kinds = shownFacets ? Object.entries(shownFacets.kinds).filter(([kind]) => FACET_KINDS[kind])
    .sort((a, b) => order.indexOf(a[0]) - order.indexOf(b[0])) : [];

  const control = (kind: string, values: Facets["kinds"][string]) => <label key={kind} className="at-filter2-field"><span>{FACET_KINDS[kind]}</span>
    <select value={facetOfKind(filter.facet, kind)} onChange={e => onChange({ facet: withFacet(filter.facet, kind, e.target.value) })}>
      <option value="">Any</option>
      {values.map(v => <option key={v.value} value={`${kind}:${v.value}`}>{v.label} · {v.count.toLocaleString()}</option>)}
    </select></label>;
  // The first two properties are offered at once; the rest wait under "More filters".
  const first = kinds.slice(0, 2), rest = kinds.slice(2);
  const source = shownFacets && shownFacets.datasets.length > 1 ? <label className="at-filter2-field"><span>{scope === "objects" && single === "objects" ? "Museum" : "Source"}</span>
    <select value={filter.ds} onChange={e => onChange({ ds: e.target.value })}>
      <option value="">All</option>
      {shownFacets.datasets.map(d => <option key={d.id} value={d.id}>{shortDataset(datasets.get(d.id)?.title, d.id)} · {d.count.toLocaleString()}</option>)}
    </select></label> : null;

  return <FilterChrome active={active} onRemove={a => onChange(a.clear)} onClearAll={() => onChange({ period: "", from: "", to: "", fam: "", facet: "", ds: "" })}
    fields={<>
        <label className="at-filter2-field"><span>Period</span>
          <select value={filter.period} onChange={e => onChange({ period: e.target.value, from: "", to: "" })}>
            <option value="">Any period</option>
            {periodsInOrder(config.periods).map(p => <option key={p.id} value={p.id}>
              {p.short} · {yearRange(p.start, p.end)}{periodCounts ? ` · ${(periodCounts[p.id] ?? 0).toLocaleString()}` : ""}</option>)}
          </select></label>
        <form className="at-filter2-field" onSubmit={event => { event.preventDefault(); applyYears(); }}>
          <span id={`${id}-years`}>Years</span>
          <span className="at-filter2-years" role="group" aria-labelledby={`${id}-years`}>
            <input aria-label="From year" value={from} onChange={e => setFrom(e.target.value)} onBlur={applyYears} placeholder="300 BCE" aria-describedby={problem ? `${id}-err` : undefined} />
            <span aria-hidden="true">–</span>
            <input aria-label="To year" value={to} onChange={e => setTo(e.target.value)} onBlur={applyYears} placeholder="14 CE" />
            <button type="submit" className="at-button at-button-small">Apply</button>
          </span>
        </form>
        {problem && <p id={`${id}-err`} className="at-filter-problem" role="alert">{problem}</p>}
        {first.map(([kind, values]) => control(kind, values))}
        {(rest.length > 0 || source) && <details className="at-filter2-more"><summary>More filters</summary>
          {rest.map(([kind, values]) => control(kind, values))}{source}</details>}
        {scope === "objects" && shownFacets && shownFacets.datasets.length === 1 && <p className="at-filter2-hint">{single === "objects" ? "Museum" : "Source"}: {shortDataset(datasets.get(shownFacets.datasets[0].id)?.title, shownFacets.datasets[0].id)}</p>}
        {facets.error && <p className="at-filter-problem">The properties of this record type could not be loaded. <button type="button" className="at-link" onClick={facets.retry}>Try again</button></p>}
        <p className="at-filter2-hint">Or drag across the timeline under the map.</p>
    </>}>
    {note && (note.counted || note.left.length > 0) && <p className="at-period-note">
      {note.counted}{note.counted && note.left.length > 0 && " "}
      {note.left.map(p => <span key={p.id}>{p.short} ({yearRange(p.start, p.end)}) only partly falls inside it and is not counted. </span>)}
      {note.left.length > 0 && period && period.start !== null && period.end !== null && <button type="button" className="at-link"
        onClick={() => onChange({ period: "", from: String(period.start), to: String(period.end) })}>Count by years {yearRange(period.start, period.end)} instead</button>}
    </p>}
  </FilterChrome>;
}

export interface ActiveFilter<C> { key: string; label: string; clear: C }

/**
 * The one Filter control: a button that opens the fields, every active filter as a chip with its own remove
 * button, and Clear all. Escape or a click elsewhere closes it. Either half of Atlas fills in the fields.
 */
export function FilterChrome<C>({ active, onRemove, onClearAll, fields, children }: { active: ActiveFilter<C>[]; onRemove: (a: ActiveFilter<C>) => void; onClearAll: () => void; fields: ReactNode; children?: ReactNode }) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const outside = (event: PointerEvent) => { if (!box.current?.contains(event.target as Node)) setOpen(false); };
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape") { setOpen(false); box.current?.querySelector<HTMLElement>(".at-filter2-button")?.focus(); } };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    requestAnimationFrame(() => box.current?.querySelector<HTMLElement>(".at-filter2-pop select, .at-filter2-pop input")?.focus());
    return () => { document.removeEventListener("pointerdown", outside); document.removeEventListener("keydown", escape); };
  }, [open]);
  return <div className="at-filters at-filters2" role="region" aria-label="Filters">
    <div className="at-filter2" ref={box}>
      <button type="button" className="at-filter2-button" aria-expanded={open} aria-controls={`${id}-pop`} onClick={() => setOpen(o => !o)}>
        <Funnel size={14} aria-hidden="true" />Filter{active.length ? <span className="at-filter2-n">{active.length}</span> : null}</button>
      {active.map(a => <button key={a.key} type="button" className="at-filter2-chip" onClick={() => onRemove(a)} aria-label={`Remove filter: ${a.label}`} title="Remove this filter">
        {a.label}<X size={11} aria-hidden="true" /></button>)}
      {active.length > 1 && <button type="button" className="at-link at-filters-clear" onClick={onClearAll}>Clear all</button>}
      {open && <div id={`${id}-pop`} className="at-filter2-pop" role="dialog" aria-label="Filter">{fields}</div>}
    </div>
    {children}
  </div>;
}
