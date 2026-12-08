/**
 * A work's path: the places its records name for it, in order, each with the record's own words (works.py's stops).
 * Every step says what kind of statement puts the work there, because a record's place is not always where the work
 * was: it may be an owner's town or the city of a sale. A year read by pattern from a sentence orders the steps and is
 * never printed: the sentence is beside the step. Where a check found two records differ, the check's own sentence
 * says so, in the one red the page has.
 */
import type { ReactNode } from "react";
import { Section } from "./ui";
import type { FileRecord, StopRow, WorkDifference, WorkStop } from "./provenanceWorks";

export const fileAnchor = (id: string) => `file-${id.replace(/[^A-Za-z0-9_-]/g, "-")}`;
/** Move the panel to a part of the page. A button, not a link: the address's fragment is the map's view. */
export const jumpTo = (anchor: string) => { const el = document.getElementById(anchor); el?.scrollIntoView({ block: "start" }); el?.querySelector<HTMLElement>("h3")?.focus({ preventScroll: true }); };

/** What kind of statement puts the work at a step, in the order the step's rows give them. */
export function stepRoles(stop: WorkStop): string[] {
  const out: string[] = [];
  const add = (word: string) => { if (!out.includes(word)) out.push(word); };
  if (stop.paper) add(`on paper only: “${stop.paper}”`);
  for (const r of stop.rows) {
    if (r.date_how === "now") add("held now");
    else if (r.layer === "exit") add("sent here from the collecting point");
    else if (r.layer === "depot") add(stop.place?.kind === "collecting" || r.field === "Series" ? "collecting point" : "depot");
    else if (r.layer === "museum") add("museum");
    // An auction sale's record names the city of the sale.
    else if (r.layer === "sale") add("sale");
    // A place read from an ownership text (an owner's town, a sale) has no word of its own: the lead above the steps says what it is.
  }
  return out;
}

/** How much of a sentence an earlier step already showed in full is repeated around the place it names here. */
const WINDOW = 80;
/** Cut at a space, so no word is broken; the cut is marked. */
const cutStart = (text: string, from: number) => { if (from <= 0) return ["", text] as const; const at = text.indexOf(" ", from); return ["… ", text.slice(at < 0 ? from : at + 1)] as const; };
const cutEnd = (text: string, to: number) => { if (to >= text.length) return [text, ""] as const; const at = text.lastIndexOf(" ", to); return [text.slice(0, at < 0 ? to : at), " …"] as const; };

/**
 * A sentence with the place it names set strong, where the record writes that place. Nothing else is marked. A sentence
 * an earlier step showed in full is cut to the words around this step's place, with the cuts marked.
 */
function Sentence({ row, repeated }: { row: StopRow; repeated: boolean }) {
  const words = row.words || "", written = row.written || "";
  const at = written ? words.indexOf(written) : -1;
  if (at < 0) return <q className="at-path-words" lang={row.lang ?? undefined}>{words}</q>;
  const [lead, before] = repeated ? cutStart(words.slice(0, at), at - WINDOW) : ["", words.slice(0, at)];
  const rest = words.slice(at + written.length);
  const [after, tail] = repeated ? cutEnd(rest, WINDOW) : [rest, ""];
  return <q className="at-path-words" lang={row.lang ?? undefined}>{lead}{before}<strong>{written}</strong>{after}{tail}</q>;
}

/** A row read from a field of the record, or from the machine reading of a card. These are the export's words for a field, not the record's sentence, so they are set in Atlas's own face. */
function FieldLine({ row }: { row: StopRow }) {
  const words = row.words || "", dates = row.date_words || "";
  const extra = dates && !/^held now$/i.test(dates) && !words.includes(dates) ? dates : "";
  return <span className="at-path-field"><span>{words}</span>{extra && <span>{extra}</span>}</span>;
}

const fromText = (row: StopRow) => row.how === "text" || /^(Ownership step|Historique|Localisation|Établissement|Autres)/.test(row.field);
const machineRead = (row: StopRow) => row.how === "machine" || row.how === "series";

function Row({ row, source, repeated }: { row: StopRow; source: ReactNode; repeated: boolean }) {
  const undated = fromText(row) && /^No date/.test(row.date_words || "") ? "No date in this sentence." : "";
  const notes = [machineRead(row) ? "dates from the machine reading of the card" : "", undated].filter(Boolean).join(" · ");
  return <div className="at-path-row">
    {fromText(row) ? <Sentence row={row} repeated={repeated} /> : <FieldLine row={row} />}
    {(source || notes) && <span className="at-from">{source}{source && notes ? " · " : ""}{notes}</span>}
  </div>;
}

/** A step's rows, one for each thing a record says: a sentence that names the step's place twice is shown once. */
const ownRows = (s: WorkStop) => s.rows.filter((r, i, all) => {
  if (!r.words) return !!r.written;
  return all.findIndex(x => x.record_id === r.record_id && x.words === r.words) === i;
});

/** A step of the path: a numbered place, or a place a record writes that the map cannot draw (a country, a name not on the place list). A sentence that names no place is no step: it stays in the record below. */
const isStep = (s: WorkStop) => s.n !== null ? s.rows.some(r => r.words || r.written) : !!s.rows[0]?.written;

export function PathSection({ stops, differences, records, onPlace, thing = "work" }: { stops: WorkStop[]; differences: WorkDifference[]; records: FileRecord[]; onPlace: (id: string) => void; /** What the page is of: "work", or a record's own kind ("auction sale"), never called a work. */ thing?: string }) {
  const shown = stops.filter(isStep);
  if (!shown.length && !differences.length) return null;
  const named = new Map(records.map(r => [r.id, [r.label, r.ref].filter(Boolean).join(" ")]));
  const link = (id: string) => named.has(id) ? <button type="button" className="at-link at-path-source" onClick={() => jumpTo(fileAnchor(id))}>{named.get(id)}</button> : id;
  // One record behind every step is named once, above the steps, not under each of them.
  const from = [...new Set(shown.flatMap(s => s.rows.map(r => r.record_id)))];
  const source = (row: StopRow) => from.length > 1 ? link(row.record_id) : null;
  const placed = shown.filter(s => s.n !== null).length;
  // A sentence that names two places is two steps: the second shows the words around its own place.
  const said = new Set<string>();
  const repeats = (row: StopRow) => { const key = `${row.record_id}|${row.words}`; const seen = said.has(key); said.add(key); return seen; };
  return <Section title="Where the records place it" aside={placed > 0 ? <span className="at-muted">numbered as on the map</span> : undefined}
    info={<>A step is a place a record names for this {thing}: a depot or collecting point on a card, an owner’s or dealer’s town, the city of a sale, a museum. The words beside it are the record’s own. Steps follow the dates the records give and, where a record gives none, the record’s own order. A year read by pattern from a sentence only orders the steps; it is not printed. A sentence that names no place is not a step: read it in the record below.</>}>
    {differences.length > 0 && <ul className="at-differs">{differences.map(f => <li key={f.id}><strong>The records differ.</strong> {f.summary} <span className="at-from">{f.name}</span></li>)}</ul>}
    {shown.length > 0 && <p className="at-path-lead">Each step is a place a record names for this {thing}, with the record’s words.{thing === "work" ? " An owner’s town or the city of a sale is not always where the work was." : ""}{from.length === 1 && <> Every step is from {link(from[0])}.</>}</p>}
    {shown.length > 0 && <ol className="at-chain at-path">{shown.map((s, i) => {
      const roles = stepRoles(s);
      return <li key={s.n ?? `u${i}`} className={s.n === null ? "is-unplaced" : undefined}>
        <div className="at-path-where">
          <span className="at-path-no at-n" aria-hidden={s.n === null}>{s.n ?? "·"}</span>
          <span className="at-path-place">
            {s.place ? <><button type="button" className="at-link" onClick={() => onPlace(s.place!.id)}>{s.place.name}</button>{s.also.map(p => <span key={p.id}> and <button type="button" className="at-link" onClick={() => onPlace(p.id)}>{p.name}</button></span>)}</>
              : <span>{s.rows[0]?.written}</span>}
            {(!s.place || roles.length > 0) && <span className="at-from">{s.place ? roles.join(" · ") : "as written; not on the map"}</span>}
          </span>
        </div>
        <div className="at-chain-body">{ownRows(s).map((r, j) => <Row key={j} row={r} source={source(r)} repeated={repeats(r)} />)}</div>
      </li>;
    })}</ol>}
  </Section>;
}

export interface PathMark { id: string; name: string; lat: number; lon: number; /** What the mark shows: its step, two steps, or the first with a plus. */ no: string; /** Every step at this place. */ steps: number[] }
/** Two places this close are one mark on the map (the Louvre and Paris): about five kilometres. */
const NEAR_DEGREES = 0.05;

/** The map's marks for a path: one per place, carrying the numbers of the steps there, so the map and the list agree. */
export function pathMarks(stops: WorkStop[]): PathMark[] {
  const marks: PathMark[] = [];
  for (const s of stops) {
    if (s.n === null || !s.place) continue;
    const place = s.place;
    const at = marks.find(m => Math.abs(m.lat - place.lat) < NEAR_DEGREES && Math.abs(m.lon - place.lon) < NEAR_DEGREES * 1.5);
    if (at) at.steps.push(s.n);
    else marks.push({ id: place.id, name: place.name, lat: place.lat, lon: place.lon, no: "", steps: [s.n] });
  }
  // A place the path returns to more than twice shows its first step and a plus: the list has every number.
  return marks.map(m => ({ ...m, no: m.steps.length > 2 ? `${m.steps[0]}+` : m.steps.join("·") }));
}
