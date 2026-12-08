/**
 * The one detail page. A place, record, work, author, museum object and source
 * all render through `DetailPage`, in this order: kind and source, title,
 * subtitle, facts, a museum object's Provenance, counts, When, Evidence, Text
 * and Details, Possibly the same object, Provenance of other records, Linked, Cite,
 * Technical details.
 * A section with nothing to say is left out.
 */
import { useRef, useState, type ReactNode } from "react";
import { useHeadingFocus } from "./focus";
import { ArrowSquareOut } from "@phosphor-icons/react";
import { PAGE, shortDataset, type Citation, type Dataset, type FamilyId, type ListOpts } from "./api";
import { generationLabel } from "./generation";
import { CopyButton, ListTools, Pager, Rows, offsetPage, pageOffset, type RowData } from "./lists";
import { useLoad } from "./useLoad";
import { Empty, ErrorNote, FamilyDot, Section, Skeleton } from "./ui";

/** `label` names the fact (and keys it); `term`, when given, is what the reader sees instead (δ¹³C with its superscript). */
export interface Fact { label: string; value: ReactNode; term?: ReactNode }
export interface CountChip { key: string; label: string; count: number; of?: number; family?: FamilyId | null; dashed?: boolean }

/** What a list on a page keeps in the URL: its filter box, sort and page. */
export interface ListState { find: string; sort: string; page: string }
export type OnList = (next: Partial<ListState>) => void;

export function Facts({ facts, label = "Key facts", className = "at-keyfacts" }: { facts: Fact[]; label?: string; className?: string }) {
  if (!facts.length) return null;
  return <dl className={className} aria-label={label}>{facts.map(f => <div key={f.label}><dt>{f.term ?? f.label}</dt><dd>{f.value}</dd></div>)}</dl>;
}

/** "HGV/DDbDP · CC BY 3.0 · Source record": the source of anything, with its licence as a link. */
export function SourceFact({ dataset, licence, uri, uriLabel = "Source record", onSource }: {
  dataset: Dataset | null | undefined; licence?: string | null; uri?: string | null; uriLabel?: string; onSource: (id: string) => void;
}) {
  if (!dataset) return <span className="at-warn">No source is recorded for this.</span>;
  const name = licence || dataset.licence_name || dataset.licence?.split(/\s\(http|;\s/)[0];
  return <>
    <button type="button" className="at-link" data-open={dataset.id} onClick={() => onSource(dataset.id)}>{shortDataset(dataset.title, dataset.id)}</button>
    {name && <> · {dataset.licence_url ? <a href={dataset.licence_url} target="_blank" rel="noreferrer license">{name}</a> : name}</>}
    {uri && <> · <a href={uri} target="_blank" rel="noreferrer">{uriLabel} <ArrowSquareOut size={12} aria-hidden="true" /></a></>}
  </>;
}

/** A citation for something the service does not cite itself (a place, a source). */
export function citeText(parts: { title: string; source?: string | null; identifier: string; uri?: string | null; licence?: string | null; generation: string }): string {
  const version = generationLabel(parts.generation).split(",")[0];
  return [parts.title, parts.source, parts.identifier, parts.uri, parts.licence, `Verso graph, version of ${version}`]
    .filter(Boolean).map(x => String(x).replace(/\.$/, "")).join(". ") + ".";
}

export function Cite({ text, versionId, title = "Cite" }: { text: string; versionId?: string; title?: string }) {
  return <Section title={title}>
    <div className="at-cite">
      <p>{text}</p>
      <CopyButton className="at-button at-button-quiet" text={() => text} label="Copy citation" />
      {versionId && <details className="at-version">
        <summary>Graph version</summary>
        <p><span>{generationLabel(versionId)}</span><code>{versionId}</code> <CopyButton text={() => versionId} label="Copy id" /></p>
      </details>}
    </div>
  </Section>;
}

export const citeOf = (cite: Citation | undefined, fallback: string | undefined) => cite?.text || fallback || "";

/**
 * One page of a list from the service, with the list's filter box, sort and
 * pager. `initial` is a first page that arrived with the page itself, so the
 * list costs no request of its own until the reader pages or filters.
 */
export function EvidenceList<T>({ listKey, load, initial, row, onOpen, state, onList, noun, placeholder, sorts, table, tools, emptyAction, limit = PAGE }: {
  listKey: string;
  load: (opts: Required<Pick<ListOpts, "offset">> & { q: string; sort: string }, signal: AbortSignal) => Promise<{ total: number; items: T[] }>;
  initial?: { total: number; items: T[] } | null;
  row: (item: T) => RowData; onOpen: (row: RowData) => void;
  state: ListState; onList: OnList;
  /** ["papyrus", "papyri"]: what the rows are. */
  noun: [string, string];
  /** Without a placeholder the list has no filter box (the service cannot filter it). */
  placeholder?: string; sorts?: [string, string][];
  table?: { head: string[]; cells: (item: T) => (string | number | null | undefined)[] };
  tools?: ReactNode; emptyAction?: ReactNode; limit?: number;
}) {
  const offset = pageOffset(state.page);
  const first = offset === 0 && !state.find && !state.sort && !!initial;
  const page = useLoad<{ total: number; items: T[] }>(first ? null : `${listKey}|${offset}|${state.find}|${state.sort}`,
    signal => load({ offset, q: state.find, sort: state.sort }, signal));
  const shown = first ? initial! : page.data || page.previous;
  return <div className="at-evidence">
    {(placeholder || (sorts && sorts.length > 1) || tools) && <ListTools find={state.find} onFind={placeholder ? text => onList({ find: text, page: "" }) : undefined}
      placeholder={placeholder} sort={state.sort} sorts={sorts} onSort={sort => onList({ sort, page: "" })}>{tools}</ListTools>}
    {!first && page.error ? <ErrorNote what="This list" error={page.error} onRetry={page.retry} />
      : !shown ? <Skeleton rows={6} label="Loading the list" />
      : shown.total === 0 ? <Empty>
        <p>No {noun[1]}{state.find ? ` match “${state.find}”` : " here"}.</p>
        {state.find ? <p><button type="button" className="at-link" onClick={() => onList({ find: "", page: "" })}>Clear the filter box</button></p> : emptyAction}
      </Empty>
      : <div className={!first && page.loading ? "is-updating" : undefined}>
        <Rows rows={shown.items.map(row)} onOpen={onOpen} />
        <Pager offset={offset} shown={shown.items.length} total={shown.total} limit={limit} label={noun[1]}
          onOffset={next => onList({ page: offsetPage(next) })}
          table={table ? () => [table.head, ...shown.items.map(table.cells)] : undefined} />
      </div>}
  </div>;
}

/** A list the page already holds in full, paged in the browser with the same pager. */
export function LocalList<T>({ items, row, onOpen, state, onList, noun, placeholder, match, table }: {
  items: T[]; row: (item: T) => RowData; onOpen: (row: RowData) => void; state: ListState; onList: OnList;
  noun: [string, string]; placeholder?: string; match?: (item: T, needle: string) => boolean;
  table?: { head: string[]; cells: (item: T) => (string | number | null | undefined)[] };
}) {
  const needle = state.find.trim().toLowerCase();
  const kept = needle && match ? items.filter(item => match(item, needle)) : items;
  const offset = Math.min(pageOffset(state.page), Math.max(0, Math.floor((kept.length - 1) / PAGE) * PAGE));
  const page = kept.slice(offset, offset + PAGE);
  return <div className="at-evidence">
    {placeholder && match && items.length > PAGE && <ListTools find={state.find} onFind={text => onList({ find: text, page: "" })} placeholder={placeholder} />}
    {kept.length === 0 ? <Empty><p>No {noun[1]}{needle ? ` match “${state.find}”` : " here"}.</p></Empty> : <>
      <Rows rows={page.map(row)} onOpen={onOpen} />
      <Pager offset={offset} shown={page.length} total={kept.length} label={noun[1]} onOffset={next => onList({ page: offsetPage(next) })}
        table={table ? () => [table.head, ...kept.map(table.cells)] : undefined} tableNote="Copies every row, tab-separated" />
    </>}
  </div>;
}

export function DetailPage({ kind, family, source, title, titleNote, lang, subtitle, summary, facts, notes, chain, counts, active, onCount, when, evidenceTitle, evidence,
  text, details, matches, provenance, provenanceTitle = "Provenance", linked, cite, technical, technicalTitle = "Technical details", loading }: {
  /** "Papyrus · HGV/DDbDP": what this is and where it comes from. */
  kind: string; family?: FamilyId | null; source?: string | null;
  title: ReactNode; titleNote?: string; lang?: string; subtitle?: ReactNode; summary?: ReactNode;
  facts: Fact[]; notes?: ReactNode;
  /** A museum object's Provenance section (its ownership history), shown directly under the facts. */
  chain?: ReactNode;
  counts?: CountChip[]; active?: string; onCount?: (key: string) => void;
  when?: ReactNode; evidenceTitle?: string; evidence?: ReactNode;
  text?: ReactNode; details?: ReactNode;
  /** "Possibly the same object": records the matcher suggests may describe the same object (SameObject.tsx). */
  matches?: ReactNode;
  /** Rows of the Provenance block; an empty list reads "None recorded"; undefined leaves the block out. */
  provenance?: Fact[];
  /** "Provenance" is a museum object's word; other records say how they were placed. */
  provenanceTitle?: string;
  linked?: ReactNode; cite?: ReactNode; technical?: ReactNode; technicalTitle?: string;
  /** The page's data is still loading: the heading shows, with skeleton rows under it. */
  loading?: string;
}) {
  const [open, setOpen] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null);
  useHeadingFocus(heading, !loading);
  return <article className="at-detail-page" aria-labelledby="at-page-title">
    <header className="at-view-head">
      <p className="at-eyebrow"><FamilyDot family={family} />{kind}{source ? <span className="at-eyebrow-source"> · {source}</span> : null}</p>
      <h1 className="at-title" id="at-page-title" ref={heading} tabIndex={-1} lang={lang} title={titleNote}>{title}</h1>
      {subtitle && <p className="at-subtitle">{subtitle}</p>}
      {summary && <p className="at-summary">{summary}</p>}
    </header>
    {loading ? <Skeleton rows={8} label={loading} kind="detail" /> : <>
      <Facts facts={facts} />
      {notes}
      {chain}
      {counts && counts.length > 0 && <div className="at-counts" role="tablist" aria-label="Linked evidence by type">
        {counts.map((c, i) => <button key={c.key} type="button" role="tab" id={`count-${c.key}`} aria-selected={c.key === active} aria-controls="at-evidence"
          tabIndex={c.key === active || (!counts.some(x => x.key === active) && i === 0) ? 0 : -1}
          onKeyDown={event => {
            // Tabs: Left and Right move between them and show that list.
            const step = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
            if (!step) return;
            event.preventDefault();
            const next = counts[(i + step + counts.length) % counts.length];
            onCount?.(next.key);
            requestAnimationFrame(() => document.getElementById(`count-${next.key}`)?.focus());
          }}
          className={`at-count${c.dashed ? " is-dashed" : ""}`} onClick={() => onCount?.(c.key)}>
          <span className="at-count-num">{c.family !== undefined && <FamilyDot family={c.family} />}{c.count.toLocaleString()}</span>
          <span className="at-count-label">{c.label}{c.of !== undefined && c.of !== c.count ? ` of ${c.of.toLocaleString()}` : ""}</span>
        </button>)}
      </div>}
      {when}
      {evidence && <section className="at-section" id="at-evidence" role={counts?.length ? "tabpanel" : undefined} aria-labelledby={counts?.length && active ? `count-${active}` : undefined}>
        <div className="at-section-head"><h2 className="at-h3">{evidenceTitle || "Evidence"}</h2></div>
        {evidence}
      </section>}
      {text}
      {details}
      {matches}
      {provenance && <Section title={provenanceTitle}>
        {provenance.length ? <Facts facts={provenance} label={`${provenanceTitle}, as recorded`} className="at-facts" /> : <p className="at-muted">None recorded.</p>}
      </Section>}
      {linked}
      {cite}
      {technical && <details className="at-all-attrs" open={open} onToggle={e => setOpen((e.target as HTMLDetailsElement).open)}>
        <summary>{technicalTitle}</summary>
        {open && technical}
      </details>}
    </>}
  </article>;
}

/** A short list of links inside the Linked section: "Works · Iliad (26), Odyssey (9)". */
export function LinkedGroup({ title, children, more }: { title: string; children: ReactNode; more?: ReactNode }) {
  return <div className="at-linked-group"><h3 className="at-linked-title">{title}</h3><div className="at-linked-items">{children}</div>{more}</div>;
}
