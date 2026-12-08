import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Stack, X } from "@phosphor-icons/react";
import type { AtlasMode } from "./mapMode";
import type { RoadState } from "./AtlasMap";
import { FAMILY_LABELS } from "./api";
import { FAMILY_COLORS } from "./palette";
import type { MapType } from "./route";

export interface LayerState { mode: AtlasMode; roads: boolean; relief: boolean; labels: boolean; culture: boolean; hoards: boolean }

/** What each type's switch says under its name, only where the name alone could mislead. */
const TYPE_NOTE: Partial<Record<MapType, string>> = {
  objects: "Only objects with a recorded find place. Objects placed by culture are listed, not mapped.",
  finds: "Open Context excavation records; many, and mostly prehistoric.",
};
const compactCount = (n: number) => n >= 10000 ? `${Math.round(n / 1000)}k` : n >= 1000 ? `${(Math.round(n / 100) / 10).toLocaleString()}k` : n.toLocaleString();

/**
 * One control for the map: the record types drawn (each switch is also the key: its colour, its
 * name and how many records of it are in view), the basemap and overlays, and "How to read the
 * map" on demand. Closed by default, so nothing covers the map until the reader asks.
 * Drawn on the page, not inside the map, so nothing clips it; a sheet on a phone.
 */
export function MapLayersControl<T extends string = MapType>({ layers, onChange, roadState, compact, types, held, onTypes, inView, tilted, howTo, countsError, labels = FAMILY_LABELS as unknown as Record<string, string>, colors = FAMILY_COLORS, notes = TYPE_NOTE as Record<string, string>, countNote = "Numbers are the records at the places in view, each counted once.", overlays }: {
  /** Words and colours of the kinds that have a switch. */
  labels?: Record<string, string>; colors?: Record<string, string>; notes?: Partial<Record<string, string>>; countNote?: string;
  /** Optional map overlay switches. */
  overlays?: ReactNode;
  /** The counts in view could not be loaded: say so, with this to try again. */
  countsError?: () => void;
  layers: LayerState; onChange: (next: Partial<LayerState>) => void; roadState: RoadState; onRetryRoads: () => void;
  compact?: boolean;
  /** Record types drawn on the map, the types this graph holds, and records of each type in the current view. */
  types: T[]; held: T[]; onTypes: (next: T[]) => void; inView: Partial<Record<T, number>> | null;
  tilted?: boolean;
  /** "How to read the map": the marks explained (MapLegend, base part). */
  howTo: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const [style, setStyle] = useState<CSSProperties>({ visibility: "hidden" });
  const close = (refocus = true) => { setOpen(false); if (refocus) requestAnimationFrame(() => trigger.current?.focus()); };
  useLayoutEffect(() => {
    if (!open) return;
    const place = () => {
      const anchor = trigger.current?.getBoundingClientRect(), box = panel.current;
      if (!anchor || !box) return;
      const edge = 8, gap = 8, width = Math.min(300, innerWidth - edge * 2);
      if (compact) { setStyle({ position: "fixed", left: edge, right: edge, bottom: edge, maxHeight: innerHeight - 72, visibility: "visible" }); return; }
      setStyle({ position: "fixed", width, left: Math.max(edge, Math.min(innerWidth - width - edge, anchor.right - width)),
        top: anchor.bottom + gap, maxHeight: innerHeight - anchor.bottom - gap - edge, visibility: "visible" });
    };
    place();
    addEventListener("resize", place);
    return () => removeEventListener("resize", place);
  }, [open, compact, roadState, layers.mode]);
  useEffect(() => {
    if (!open) return;
    panel.current?.querySelector<HTMLElement>("input")?.focus();
    const outside = (event: PointerEvent) => {
      if (!panel.current?.contains(event.target as Node) && !trigger.current?.contains(event.target as Node)) setOpen(false);
    };
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape") { event.stopPropagation(); close(); } };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape, true);
    return () => { document.removeEventListener("pointerdown", outside); document.removeEventListener("keydown", escape, true); };
  }, [open]);
  const check = (key: keyof Omit<LayerState, "mode">, label: string) =>
    <label className="at-switch"><input type="checkbox" checked={layers[key]} onChange={event => onChange({ [key]: event.target.checked })} /><span>{label}</span></label>;
  const shown = held.filter(t => types.includes(t));
  return <>
    <button ref={trigger} type="button" className="at-map-button at-layers-trigger" aria-expanded={open} aria-controls="at-layers-panel" onClick={() => setOpen(!open)}
      title={held.length ? "Record types on the map, basemap, and how to read the map" : "Basemap, and how to read the map"}>
      <Stack size={16} aria-hidden="true" /><span>Layers</span>
      <span className="at-layers-dots" aria-hidden="true">{shown.map(t => <i key={t} style={{ background: colors[t] }} />)}</span>
    </button>
    {open && createPortal(<div ref={panel} style={style} id="at-layers-panel" className={`at-layers at-layers2${compact ? " is-sheet" : ""}`} role="dialog" aria-label="Map layers">
      <div className="at-layers-head"><strong>On the map</strong>
        <button type="button" aria-label="Close map layers" title="Close" onClick={() => close()}><X size={16} aria-hidden="true" /></button></div>
      {/* A map whose marks are one kind has no types to switch: the basemap and the key are all it offers. */}
      {held.length > 0 && <fieldset className="at-types"><legend className="at-sr">Record types</legend>
        {held.map(t => {
          const on = types.includes(t);
          return <label key={t} className={`at-type${on ? " is-on" : ""}`}>
            <input type="checkbox" checked={on} onChange={() => onTypes(on ? types.filter(x => x !== t) : [...types, t])} />
            <i className="at-type-swatch" style={{ background: on ? colors[t] : "transparent", borderColor: colors[t] }} aria-hidden="true" />
            <span className="at-type-name">{labels[t]}{on && notes[t] && <small>{notes[t]}</small>}</span>
            <span className="at-type-count" title="Records of this type at places in the current view">{inView ? compactCount((inView[t] as number | undefined) || 0) : ""}</span>
          </label>;
        })}
        {countsError ? <p className="at-types-note at-warn" role="alert">The counts in view could not be loaded. <button type="button" className="at-link" onClick={countsError}>Try again</button></p>
          : <p className="at-types-note">{countNote}</p>}
      </fieldset>}
      <details className="at-layers-more" open={held.length === 0 || undefined}>
        <summary>Basemap and overlays</summary>
        <div className="at-seg" role="radiogroup" aria-label="Basemap">{([["historical", "Historical"], ["satellite", "Satellite"], ["topographic", "Topographic"]] as [AtlasMode, string][]).map(([value, label]) =>
          <label key={value}><input type="radio" name="at-basemap" value={value} checked={layers.mode === value} onChange={() => onChange({ mode: value })} /><span>{label}</span></label>)}</div>
        {check("relief", "Terrain")}
        <label className="at-switch"><input type="checkbox" checked={!!tilted} onChange={event => dispatchEvent(new CustomEvent("atlas:tilt", { detail: event.target.checked }))} /><span>3D view (or right-drag the map)</span></label>
        {overlays}
      </details>
      <details className="at-layers-more">
        <summary>How to read the map</summary>
        {howTo}
      </details>
    </div>, document.body)}
  </>;
}
