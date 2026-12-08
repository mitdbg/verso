/** Small shared pieces: family marks, place names, loading skeletons, error and empty notes. */
import { useId, useState, type ReactNode } from "react";
import { Info } from "@phosphor-icons/react";
import type { FamilyId, PlaceNames } from "./api";
import { FAMILY_COLORS } from "./palette";

export function FamilyDot({ family }: { family: FamilyId | null | undefined }) {
  return <span className="at-dot" aria-hidden="true" style={{ background: family ? FAMILY_COLORS[family] : FAMILY_COLORS.other }} />;
}

/** Mark a doubtful name or identification as a word, not punctuation. */
export function Uncertain() {
  return <span className="at-uncertain" title="This name or identification is marked uncertain">uncertain</span>;
}

/** A place's primary name, with "uncertain" when flagged doubtful. */
export function PlaceName({ name, uncertain }: { name: string; uncertain?: boolean }) {
  return <>{name}{uncertain && <> <Uncertain /></>}</>;
}

/** "Also Pemje, el-Bahnasa" under a place title. */
export function AlsoCalled({ names }: { names: PlaceNames | undefined }) {
  if (!names?.alt.length) return null;
  return <p className="at-also">Also {names.alt.map((a, i) => <span key={a.name}>{i > 0 && ", "}{a.name}{a.uncertain && <> <Uncertain /></>}</span>)}
    {names.qualifier && <span className="at-muted"> · {names.qualifier}</span>}</p>;
}

/**
 * A placeholder in the shape of what is loading, so nothing moves when it arrives:
 * `list` is rows of the one list row (kind line, title, detail line), `detail` a
 * page's facts box, count chips and first rows, `lines` plain text lines.
 */
export function Skeleton({ rows = 4, label = "Loading", kind = "list" }: { rows?: number; label?: string; kind?: "list" | "detail" | "lines" }) {
  const bar = (width: number, className = "") => <span className={className} style={{ width: `${width}%` }} />;
  const row = (i: number) => <div key={i} className="at-skeleton-row">{bar(22 + ((i * 13) % 18), "is-small")}{bar(48 + ((i * 17) % 40), "is-title")}{bar(34 + ((i * 23) % 36), "is-small")}</div>;
  if (kind === "lines") return <div className="at-skeleton is-lines" role="status" aria-label={label}>
    {Array.from({ length: rows }, (_, i) => <div key={i} className="at-skeleton-line">{bar(55 + ((i * 17) % 40))}</div>)}
  </div>;
  if (kind === "detail") return <div className="at-skeleton" role="status" aria-label={label}>
    <div className="at-skeleton-facts">{[0, 1, 2].map(i => <div key={i}>{bar(100, "is-small")}{bar(40 + ((i * 29) % 45))}</div>)}</div>
    <div className="at-skeleton-chips"><span /><span /></div>
    <div className="at-skeleton-rows">{Array.from({ length: Math.max(1, rows - 4) }, (_, i) => row(i))}</div>
  </div>;
  return <div className="at-skeleton" role="status" aria-label={label}><div className="at-skeleton-rows">{Array.from({ length: rows }, (_, i) => row(i))}</div></div>;
}

export function ErrorNote({ what, error, onRetry }: { what: string; error: string; onRetry?: () => void }) {
  return <div className="at-error" role="alert">
    <p><strong>{what} could not be loaded.</strong> {error}</p>
    {onRetry && <button type="button" className="at-button at-button-quiet" onClick={onRetry}>Try again</button>}
  </div>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="at-empty">{children}</div>;
}

/**
 * A list this version of the graph holds nothing for (coin hoards, people before they were
 * added): says so plainly, and what the list will hold when a version of the graph has it.
 */
export function NotInGraph({ what, will, children }: { what: string; will: string; children?: ReactNode }) {
  return <div className="at-empty at-empty-absent">
    <p><strong>This version of the graph holds no {what}.</strong></p>
    <p>{will}</p>
    {children}
  </div>;
}

/** A page for an identifier this graph version does not hold: say so, and offer the two ways on. */
export function NotFound({ what, id, onPlaces, onSearch }: { what: string; id: string; onPlaces: () => void; onSearch: () => void }) {
  return <div className="at-empty at-empty-absent" role="alert">
    <p><strong>This version of the graph holds no {what} with this identifier.</strong></p>
    <p>The link may come from another version of the graph, or the identifier may be mistyped: <code>{id}</code></p>
    <p><button type="button" className="at-link" onClick={onPlaces}>Browse the places</button> · <button type="button" className="at-link" onClick={onSearch}>Search for it by name</button></p>
  </div>;
}

/** A short definition behind an info button, for terms that are genuinely unclear. */
export function InfoTip({ label, children }: { label: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return <span className="at-infotip">
    <button type="button" className="at-infotip-button" aria-expanded={open} aria-controls={id} aria-label={`About ${label}`}
      onClick={() => setOpen(o => !o)} onBlur={() => setOpen(false)}
      onKeyDown={event => { if (event.key === "Escape" && open) { event.stopPropagation(); setOpen(false); } }}><Info size={15} aria-hidden="true" /></button>
    {open && <span id={id} role="note" className="at-infotip-body">{children}</span>}
  </span>;
}

export function Section({ title, aside, info, children }: { title: string; aside?: ReactNode; info?: ReactNode; children: ReactNode }) {
  const id = useId();
  return <section className="at-section" aria-labelledby={id}>
    <div className="at-section-head"><h3 id={id}>{title}{info && <InfoTip label={title}>{info}</InfoTip>}</h3>{aside}</div>
    {children}
  </section>;
}
