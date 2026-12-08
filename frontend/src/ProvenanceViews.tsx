/** Art provenance's pages, built only from the shared list, place and detail pieces (lists, Sections, PlacePage, Detail, StartPage). */
import { useEffect, useState, type ReactNode } from "react";
import { ArrowSquareOut, BookOpenText, FileText, MapPin, UserCircle } from "@phosphor-icons/react";
import { PAGE, provenance } from "./api";
import { Cite, DetailPage, EvidenceList, Facts, citeText, type Fact } from "./Detail";
import { generationLabel } from "./generation";
import { offsetPage, pageOffset, type RowData } from "./lists";
import { InViewList, PlaceLayout, StartView, Task } from "./layoutParts";
import { inBounds, type Bounds } from "./inview";
import { useLoad, type Loaded } from "./useLoad";
import { ErrorNote, NotFound, Section, Skeleton } from "./ui";
import type { ProvRoute } from "./provenanceRoute";
import { DIFFERS_LABELS, HOW_WORDS, KIND_WORDS, SOURCE_KINDS, SOURCE_WORDS, countryName, csvHref, fmt, withFind, works, worksWord,
  kindNoun, kindPlural, groupHeadings, listCount, lotNumber, nearPlaces, recordsLine, ruleYears, type FilterAnswer, type FilterPlace, type FilterWork, type PersonRow, type ProvConfig, type SourceInfo, type WorkAnswer, type WorksQuery } from "./provenanceWorks";
import { NumbersSection, OtherTitles, PictureElsewhere, RecordSheet, identificationFacts } from "./WorkFile";
import { PathSection, fileAnchor, jumpTo } from "./WorkPath";

export interface ProvNav {
  go: (next: Partial<ProvRoute>, push?: boolean) => void; frame: () => void;
  openPlace: (id: string) => void; openWork: (id: string) => void; openRecord: (id: string) => void; openPerson: (name: string) => void; openSource: (kind: string) => void;
}
type ListState = { find: string; sort: string; page: string };
const listOf = (r: ProvRoute): ListState => ({ find: r.find, sort: r.sort, page: r.page });
const WORK_SORTS: [string, string][] = [["stops", "Most documented"], ["title", "Title A–Z"], ["artist", "Artist A–Z"], ["first", "Earliest first"], ["first_desc", "Latest first"], ["place", "Last place A–Z"]];
/** The sort a list asks for: by default best match for a search, lot order for the lots of a sale, else most documented. */
const parseSort = (sort: string, q: string, sale = ""): { sort: string; desc: boolean } => {
  if (!sort) return q ? { sort: "rank", desc: false } : sale ? { sort: "lot", desc: false } : { sort: "stops", desc: true };
  if (sort === "stops") return { sort: "stops", desc: true };
  if (sort.endsWith("_desc")) return { sort: sort.slice(0, -5), desc: true };
  return { sort, desc: false };
};
/** The name a work's row shows: its artist, or, for a work known from a card alone, the name the National Archives' catalogue files the card under (the artist on some cards, the presumed owner on others). */
export const rowName = (w: Pick<FilterWork, "artist" | "catalogue_name">) => w.artist || (w.catalogue_name ? `catalogued under ${w.catalogue_name}` : null);
export const workRow = (w: FilterWork): RowData => {
  // The line leads with where the work is held, or the last place its records name. No year is printed here: a work's
  // years are read by pattern from its records, so they order and filter the list and are not shown as its dates.
  const kinds = w.source.join(", ") || "Source not recorded";
  // Under a filter by place the line leads with the place that matched; where the records last place the work comes second.
  const last = w.place ? (w.held_now ? `Held now: ${w.place}` : `The records last place it: ${w.place}`) : null;
  // A match in the title is on the line above, unless the row cuts the title before it (an auction lot's whole entry).
  const matched = w.matched && (w.matched.where !== "Title" || (w.title || "").length > TITLE_MOST) ? <Matched m={w.matched} /> : null;
  // Under a filter by difference, what differs comes first, in the finding's own sentence.
  const differs = w.differs?.length ? <Differs d={w.differs} more={w.differs_more || 0} /> : null;
  const placedOrMatched = w.placed ? <>{<Placed p={w.placed} last={last && w.place !== w.placed.place ? last : null} />}{matched}</> : matched;
  // A record that belongs to no work (an auction lot, a sale) leads with its kind of record: it is not a work.
  const lot = w.work === false ? lotNumber(w.id) : null;
  const own = w.work === false && w.kind_label ? `${w.kind_label}${lot ? ` · lot ${lot}` : ""}` : null;
  return { id: w.id, opens: "page", heading: w.heading, kind: own ? (w.place ? `${own} · ${w.place}` : own) : w.placed ? `${PLACED_ROLE[w.placed.layer] || "Placed at"} ${w.placed.place}` : w.place ? (w.held_now ? w.place : `Last place named: ${w.place}`) : kinds,
    title: rowTitle(w.title || w.id), secondary: rowName(w) || undefined,
    // A match in the title is already on the line above.
    excerpt: differs ? <>{differs}{placedOrMatched}</> : placedOrMatched || undefined };

};

/** What a step's layer says of the place, as the lead words of a row listed under a filter by place. */
const PLACED_ROLE: Record<string, string> = { owner: "Owner’s, dealer’s or sale town:", exit: "Sent from the collecting point to", sale: "Sold at" };
/** Why a work is listed under a filter by place: the record's own words that place it there, the record, and the date only as the record writes it. */
function Placed({ p, last }: { p: NonNullable<FilterWork["placed"]>; last: string | null }) {
  const source = SOURCE_WORDS[p.record.split(":")[0]] || "Record";
  // With years chosen, a step the year rule puts in them says so, in the record's own date words and the rule's years.
  const rule = p.years_from === "rule" ? ruleYears(p) : null;
  return <span className="at-matched">{p.words ? <q>{p.words}</q> : null}
    <span className="at-from">{source}{p.field ? `, ${p.field}` : ""} · {p.undated ? "no date on the record" : p.date_words || "dated in the record"}</span>
    {rule ? <span className="at-from">{rule}</span> : null}
    {last ? <span className="at-from">{last}</span> : null}</span>;
}
/** Why a work is listed under a filter by difference: each checked difference in the finding's own sentence, with the kind of difference below it. */
function Differs({ d, more }: { d: NonNullable<FilterWork["differs"]>; more: number }) {
  return <>{d.map((x, i) => <span key={i} className="at-matched"><q>{x.text}</q><span className="at-from">{DIFFERS_LABELS[x.check] || "A checked difference"}</span></span>)}
    {more > 0 ? <span className="at-from">and {more} more</span> : null}</>;
}
/** Why a search lists a row: the record's own words where the match is, the matched words marked, and the kind of record and its field, in the record's own label ("Auction lot, Seller as stated"). */
function Matched({ m }: { m: NonNullable<FilterWork["matched"]> }) {
  const parts = m.snippet.split("\u0002").flatMap((s, i) => i ? s.split("\u0003") : [s]);
  const kind = m.kind_label || SOURCE_WORDS[m.record.split(":")[0]] || "Record";
  return <span className="at-matched"><q>{parts.map((p, i) => i % 2 ? <mark key={i}>{p}</mark> : p)}</q><span className="at-from">{kind}, {m.where}</span></span>;
}
const WORK_TABLE = { head: ["title", "artist", "name_in_archive_catalogue", "first_year_as_read", "last_year_as_read", "last_place", "source", "work_id"], cells: (w: FilterWork) => [w.title, w.artist, w.catalogue_name, w.first, w.held_now ? "now" : w.last, w.place, w.source.join("; "), w.id] };

/** What a list holds, in words: works, or, filtered to kinds of record that form no work (auction lots, sales), records of those kinds. */
export function listNoun(query: Pick<WorksQuery, "src" | "sale" | "loose">, sources?: Pick<SourceInfo, "kind" | "label" | "work">[] | null): [string, string] {
  // The records no work joins are records, whatever their kind.
  if (query.loose) return ["record", "records"];
  const kinds = query.sale ? ["sale_lot"] : query.src ? query.src.split(",") : [];
  const forms = (k: string) => sources?.find(s => s.kind === k)?.work ?? SOURCE_KINDS.includes(k);
  if (!kinds.length || kinds.some(forms)) return ["work", "works"];
  if (kinds.length > 1) return ["record", "records"];
  const noun = kindNoun(sources?.find(s => s.kind === kinds[0])?.label || kinds[0]);
  return [noun, kindPlural(noun)];
}

function WorkList({ query, listKey, route, nav, placeholder = "Filter these works", extra, sources }: { query: WorksQuery; listKey: string; route: ProvRoute; nav: ProvNav; placeholder?: string; extra?: ReactNode; sources?: SourceInfo[] | null }) {
  const list = listOf(route);
  const { sort, desc } = parseSort(route.sort, query.q || route.find, query.sale);
  return <EvidenceList<FilterWork> key={listKey} listKey={listKey} state={list} onList={next => nav.go(next, false)} noun={listNoun(query, sources)} placeholder={placeholder}
    sorts={[...(query.q || route.find ? [["", "Best match"] as [string, string]] : query.sale ? [["", "Lot number"] as [string, string]] : []), ...WORK_SORTS]}
    load={(o, signal) => { const s = parseSort(o.sort, o.q || query.q, query.sale); return works.filter(withFind(query, o.q), { sort: s.sort, desc: s.desc, offset: o.offset, limit: PAGE }, signal)
      .then(a => ({ total: a.works.total, items: groupHeadings(a.works.items, a.exact || 0, a.works.total) })); }}
    row={workRow} onOpen={row => nav.openWork(row.id)} table={WORK_TABLE}
    tools={<><a className="at-link" href={csvHref(withFind(query, route.find), "works", sort, desc)} download>Download CSV</a>{extra}</>} />;
}

/* ---------- start ---------- */

export function ProvStart({ cfg, nav }: { cfg: ProvConfig; nav: ProvNav }) {
  const focusSearch = () => document.querySelector<HTMLInputElement>("[data-global-search]")?.focus();
  const ex = (label: string, onClick: () => void) => <button key={label} type="button" className="at-start-ex" onClick={onClick}>{label}</button>;
  return <StartView version={generationLabel(cfg.generation)}
    tasks={<>
      <Task icon={<MapPin size={20} aria-hidden="true" />} title="A place" text="Every work the records put there.">{cfg.top_places.map(p => ex(p.name, () => nav.openPlace(p.id)))}</Task>
      <Task icon={<BookOpenText size={20} aria-hidden="true" />} title="A work or artist" text="Where it was, and where it is now.">{cfg.top_artists.map(a => ex(a, () => nav.openPerson(a)))}</Task>
      <Task icon={<UserCircle size={20} aria-hidden="true" />} title="An owner or dealer" text="The works and places the records name them with.">{ex("Search by name", focusSearch)}</Task>
      <Task icon={<FileText size={20} aria-hidden="true" />} title="One record" text="By Munich number, MNR number or any other number on a record.">{ex("Search by number", focusSearch)}</Task>
    </>}
    holds={<>{fmt(cfg.works)} works, {fmt(cfg.located)} placed on the map, from {cfg.sources.length} kinds of record. <button type="button" className="at-link" onClick={() => nav.go({ view: "sources" })}>About the data</button></>}
    browse={([["places", "Places"], ["works", "Works"], ["sources", "Sources"]] as const).map(([view, label]) => <button key={view} type="button" className="at-link" onClick={() => nav.go({ view })}>{label}</button>)} />;
}

/* ---------- places ---------- */

export function PlacesPage({ places, bounds, route, nav, inViewWorks }: { places: FilterPlace[] | null; bounds: Bounds | null; route: ProvRoute; nav: ProvNav;
  /** The distinct works at these places (the sum of the rows counts a work once per place). */ inViewWorks: number | null }) {
  const whole = route.all === "1";
  const ranked = places ? [...places].filter(p => whole || inBounds(bounds, p)).sort((a, b) => b.works - a.works || a.name.localeCompare(b.name)) : null;
  const offset = ranked ? Math.min(pageOffset(route.page), Math.max(0, Math.floor((ranked.length - 1) / PAGE) * PAGE)) : 0;
  const rows: RowData[] | null = ranked && bounds ? ranked.slice(offset, offset + PAGE).map((p, i) => ({ id: p.id, opens: "place", kind: String(offset + i + 1), right: worksWord(p.works), title: p.name, secondary: [KIND_WORDS[p.kind] || p.kind, countryName(p.country)].filter(Boolean).join(" · ") || undefined })) : null;
  const dated = route.from || route.to;
  return <InViewList title={whole ? "Places" : "Places in view"} count={ranked ? ranked.length : null}
    line={ranked && inViewWorks !== null ? `${worksWord(inViewWorks)} at these places${dated ? ", in the chosen years" : ""}, most first.${whole ? "" : " Move the map to change the list."}` : "Counting works…"}
    scope={<> <button type="button" className="at-link" onClick={() => nav.go({ all: whole ? "" : "1", page: "" }, false)}>{whole ? "Only the map view" : "Every place"}</button></>}
    empty="No places in this view hold these works." rows={rows} onOpen={row => nav.openPlace(row.id)} offset={offset} total={ranked ? ranked.length : 0} onOffset={next => nav.go({ page: offsetPage(next) }, false)}
    table={() => [["place", "kind", "country", "works", "id"], ...(ranked || []).map(p => [p.name, p.kind, p.country, p.works, p.id])]} />;
}

/* ---------- works ---------- */

export function WorksListPage({ query, route, nav, cfg }: { query: WorksQuery; route: ProvRoute; nav: ProvNav; cfg?: ProvConfig }) {
  // The heading names what the list holds: works, or the records of the kind chosen (auction lots), never "works" for those.
  const plural = listNoun(query, cfg?.sources)[1];
  return <div className="at-view">
    <header className="at-list-head"><h1 className="at-list-title" tabIndex={-1}>{plural[0].toUpperCase() + plural.slice(1)}</h1>
      {!(route.from || route.to || route.how || route.src || route.kind || route.at || route.held || route.differ || route.differs || route.sale || route.loose) && <>
        <p className="at-muted">Every work with a record in this data, pictured or not. Auction sales and lots are listed when you choose their kind under “With a record from”, or by a search.</p>
        {cfg?.unjoined ? <p className="at-muted"><button type="button" className="at-link" onClick={() => nav.go({ loose: "1" }, false)}>{fmt(cfg.unjoined)} {cfg.unjoined === 1 ? "record of a kind that forms works is" : "records of the kinds that form works are"} joined to no work</button></p> : null}</>}
      {route.loose && <p className="at-muted">Records of the kinds that form works that no work joins. The Works list leaves them out.</p>}
      {route.sale && <p className="at-muted">The lots of the sale {route.sale.replace(/^sale:/, "")}, as the export lists them. <button type="button" className="at-link" onClick={() => nav.openWork(route.sale)}>Open the sale</button></p>}</header>
    <WorkList query={query} listKey={`works|${JSON.stringify(query)}`} route={route} nav={nav} placeholder="Filter by title, artist, name or number" sources={cfg?.sources} />
  </div>;
}

/* ---------- a place ---------- */

export function PlaceDetail({ id, info, route, query, cfg, nav, filterBar, onInfo }: { id: string; info: FilterPlace | null; route: ProvRoute; query: WorksQuery; cfg: ProvConfig; nav: ProvNav; filterBar: ReactNode;
  /** A place outside the current filter still gets its mark and its zoom. */ onInfo: (p: { id: string; name: string; lat: number; lon: number }) => void }) {
  const at: WorksQuery = { ...query, place: id };
  const key = JSON.stringify(at);
  // The count at the top is of the list below, with its own box: one number for both.
  const counted = withFind(at, route.find);
  const summary = useLoad(`prov-place|${JSON.stringify(counted)}`, s => works.filter(counted, { sort: "title", desc: false, offset: 0, limit: 1 }, s));
  const flows = useLoad(`prov-place-flows|${id}`, s => works.place(id, cfg.now, s));
  const a = summary.data || summary.previous;
  const p = flows.data?.place;
  useEffect(() => { if (p) onInfo(p); }, [p, onInfo]);
  const [opened, setOpened] = useState<Record<string, boolean>>({});
  const name = info?.name || p?.name || a?.selected?.name || id;
  if (summary.error && !a) return <DetailPage kind="Place" title={name} facts={[]} details={<ErrorNote what="This place" error={summary.error} onRetry={summary.retry} />} />;
  if (summary.missing && !a) return <DetailPage kind="Place" title="No such place" facts={[]} details={<NotFound what="place" id={id} onPlaces={() => nav.go({ view: "places" })} onSearch={() => document.querySelector<HTMLInputElement>("[data-global-search]")?.focus()} />} />;
  if (!a) return <DetailPage kind="Place" title={name} facts={[]} loading="Loading the place" />;
  const filtered = route.from || route.to || route.how || route.src || route.kind || route.held || route.find;
  // Five places each, and every place one click away: "Show all N" opens the whole list in place.
  const near = (title: string, rows: { id: string; name: string; n: number }[] | undefined) => {
    const { shown, all } = nearPlaces(rows, id, !!opened[title]);
    return { title, items: [...shown.map(r => <li key={r.id}><button type="button" className="at-link" data-place={r.id} onClick={() => nav.openPlace(r.id)}>{r.name}</button>
      <span className="at-muted"> {worksWord(r.n)}</span></li>),
      ...(all ? [<li key="all"><button type="button" className="at-link" onClick={() => setOpened(o => ({ ...o, [title]: true }))}>Show all {fmt(all)}</button></li>] : [])] };
  };
  const sections = [near("Came from", flows.data?.before.places), near("Went to", flows.data?.next.places)].filter(s => (s.items as unknown[]).length > 0);
  const url = p?.qid ? `https://www.wikidata.org/wiki/${p.qid}` : null;
  return <PlaceLayout updating={summary.loading} heading={name}
    sum={<>{worksWord(a.located)}{filtered ? " match the filters" : " a record places here"}{!filtered && flows.data?.named_only ? <span className="at-muted"> · {worksWord(flows.data.named_only)} more named here only on paper or in a list</span> : null}
      <span className="at-place2-left">
      {(route.from || route.to) && a.no_year ? <><button type="button" className="at-link" onClick={() => nav.go({ from: "", to: "", how: "undated" }, false)}>{worksWord(a.no_year)}</button> {a.no_year === 1 ? "is" : "are"} placed here by a record that gives no date; no choice of years can include {a.no_year === 1 ? "it" : "them"}. </> : null}
      {(route.from || route.to) && a.overtaken ? <><button type="button" className="at-link" onClick={() => nav.go({ from: "", to: "", how: "overtaken" }, false)}>{worksWord(a.overtaken)}</button> {a.overtaken === 1 ? "has" : "have"} a dated record here, but the year rule counts those years at another place of the same work, or at none. </> : null}
      </span></>}
    alt={[KIND_WORDS[p?.kind || info?.kind || ""] || p?.kind || info?.kind, countryName(p?.country || info?.country || "")].filter(Boolean).join(" · ")}
    filterBar={filterBar} groupsTitle="Works here"
    // One list of the works the records place here. The kind of record is a filter (Filter, Source), not a way to sort the page.
    groups={<li className="at-works-here"><WorkList query={at} listKey={`place|${key}`} route={route} nav={nav} /></li>}
    groupsNote={flows.error ? <>Where these works came from could not be loaded: {flows.error}</> : filtered && sections.length ? "Came from and Went to count every work a record places here, whatever the filter." : null}
    near={sections} nearFirst>
    <details className="at-more"><summary>Cite this place</summary>
      <Cite title="Citation" versionId={cfg.generation} text={citeText({ title: name, source: "Art provenance places", identifier: id, uri: url, generation: cfg.generation })} /></details>
    <details className="at-more"><summary>Source and details</summary>
      <dl className="at-attrs">
        {p?.note && <div><dt>Note</dt><dd>{p.note}</dd></div>}
        {p && <div><dt>Location</dt><dd>{p.lat.toFixed(3)}, {p.lon.toFixed(3)} <button type="button" className="at-link" onClick={nav.frame}>Show on map</button></dd></div>}
        {url && <div><dt>Wikidata</dt><dd><a href={url} target="_blank" rel="noreferrer">{p?.qid}</a></dd></div>}
        {flows.data?.place.opened && <div><dt>Opened</dt><dd>{flows.data.place.opened.year}</dd></div>}
        <div><dt>Identifier</dt><dd><code>{id}</code></dd></div>
      </dl>
    </details>
  </PlaceLayout>;
}

/* ---------- a work ---------- */

/** A work's page is its research file: how its records identify it, the numbers they state, then each record as itself (WorkFile.tsx). */
export function WorkDetail({ load, nav }: { load: Loaded<WorkAnswer>; nav: ProvNav }) {
  const d = load.data;
  if (load.missing) return <DetailPage kind="Work" title="No such work" facts={[]} details={<NotFound what="work" id={location.pathname} onPlaces={() => nav.go({ view: "places" })} onSearch={() => document.querySelector<HTMLInputElement>("[data-global-search]")?.focus()} />} />;
  if (load.error) return <DetailPage kind="Work" title="Work" facts={[]} details={<ErrorNote what="This work" error={load.error} onRetry={load.retry} />} />;
  if (!d) return <DetailPage kind="Work" title="Loading" facts={[]} loading="Loading the work" />;
  const s = d.summary, st = d.story, file = d.file;
  const title = s?.title || d.records[0]?.title || d.id;
  const main = file.records[0];
  // A card's catalogue name is not an artist (WorkFile.tsx); a museum's own name says where the work is held.
  const artist = main?.kind === "card" ? undefined : st.artist || s?.artist || undefined;
  const held = main?.kind === "museum" ? main.label : st.today;
  // The page leads with where the work is and the path its records give; how each record describes it comes after.
  const facts: Fact[] = held ? [{ label: "Held now", value: held }] : [];
  const described = identificationFacts(file);
  const credit = d.picture ? [d.picture.source, d.picture.rights].filter(Boolean).join(", ") : "";
  const records = file.records.map(r => [r.label, r.ref].filter(Boolean).join(" ")).join("; ");
  // A record of a kind that forms no work (an auction sale, a lot) is a page of that record, called by its kind, never a work.
  const own = d.is_work === false && d.kind && !SOURCE_KINDS.includes(d.kind) ? d.kind_label || d.kind : null;
  // A sale opens the list of its lots, every other filter cleared: a lot has no place or year to filter by.
  const lots = d.lots && d.lots.count > 0 ? <Section title="Lots of this sale"><p>{fmt(d.lots.count)} {d.lots.count === 1 ? "lot" : "lots"} in this data. <button type="button" className="at-link"
    onClick={() => nav.go({ view: "works", sale: d.lots!.sale, src: "", from: "", to: "", how: "", kind: "", at: "", held: "", differ: "", differs: "", loose: "" })}>Lots of this sale</button></p></Section> : null;
  return <DetailPage kind={own || "Work"} title={title} subtitle={artist} facts={facts}
    notes={d.picture ? <figure className="at-figure at-figure-lead"><a href={provenance.imageUrl(d.picture.file)} target="_blank" rel="noreferrer"><img src={provenance.imageUrl(d.picture.file)} alt={title} /></a>{credit && <figcaption className="at-caption">{credit}</figcaption>}</figure> : <PictureElsewhere file={file} />}
    chain={<>
      {/* A long page says what is on it, and each part is one click away. */}
      <nav className="at-onpage" aria-label="On this page">{([["wp-path", "Path"], ["wp-described", "As described"], ["wp-numbers", "Numbers"], [fileAnchor(file.records[0]?.id || ""), file.records.length === 1 ? "The record" : `The ${file.records.length} records`]] as [string, string][])
        .map(([to, label]) => <button key={to} type="button" className="at-link" onClick={() => jumpTo(to)}>{label}</button>)}</nav>
      {lots}
      <div id="wp-path"><PathSection thing={own ? kindNoun(own) : "work"} stops={d.stops} differences={d.differences} records={file.records} onPlace={nav.openPlace} /></div>
      {(described.length > 0 || file.titles.length > 0) && <div id="wp-described"><Section title="As each record describes it">
        {file.titles.length > 0 && <p className="at-summary"><OtherTitles file={file} /></p>}
        {described.length > 0 && <Facts facts={described} label="As each record describes the work" />}</Section></div>}
      <div id="wp-numbers"><NumbersSection file={file} onSearch={q => nav.go({ view: "search", q })} onOpen={nav.openWork} /></div></>}
    text={<>{file.records.map(r => <RecordSheet key={r.id} r={r} main={r.id === d.id} onOpen={nav.openWork} generation={d.meta.generation} machineNote={file.machine_reading} noteShown={!d.picture && r.id === file.records[0].id} pictureFile={d.picture?.file} />)}</>}
    cite={<Cite title="Cite this file" versionId={d.meta.generation} text={citeText({ title, source: artist, identifier: `${file.records.length > 1 ? "Records read together" : "Record"}: ${records}`, uri: location.origin + location.pathname, generation: d.meta.generation })} />}
    technicalTitle="Source and details"
    technical={<dl className="at-attrs">
      {d.picture && <div><dt>Picture</dt><dd>{d.picture.caption}</dd></div>}
      <div><dt>Identifier</dt><dd><code>{d.id}</code></dd></div>
    </dl>} />;
}

/* ---------- a record ---------- */

export function RecordDetail({ id, nav, cfg }: { id: string; nav: ProvNav; cfg: ProvConfig }) {
  const load = useLoad(`prov-record|${id}`, s => works.record(id, s));
  const r = load.data;
  if (load.missing) return <DetailPage kind="Record" title="No such record" facts={[]} details={<NotFound what="record" id={id} onPlaces={() => nav.go({ view: "places" })} onSearch={() => document.querySelector<HTMLInputElement>("[data-global-search]")?.focus()} />} />;
  if (load.error) return <DetailPage kind="Record" title="Record" facts={[]} details={<ErrorNote what="This record" error={load.error} onRetry={load.retry} />} />;
  if (!r) return <DetailPage kind="Record" title="Loading" facts={[]} loading="Loading the record" />;
  // A field whose value is another record's id, of a kind the export holds (a lot's "Sale"), opens that record.
  const kinds = new Set(cfg.sources.map(s => s.kind));
  const isRecord = (v: string) => /^[a-z][a-z_]*:\S+$/.test(v) && v !== r.id && kinds.has(v.split(":")[0]);
  const facts: Fact[] = [...new Map(r.fields.map(f => [f.label, f])).values()].map(f => ({ label: f.label, value: isRecord(f.value)
    ? <button type="button" className="at-link" onClick={() => nav.openWork(f.value)}>{f.value}</button> : <span lang={f.lang}>{f.value}</span> }));
  const forms = cfg.sources.find(s => s.kind === r.kind)?.work ?? SOURCE_KINDS.includes(r.kind);
  const note = r.meta.kind_notes?.[r.kind] || r.meta.kind_notes?.[r.kind.split("_")[0]];
  return <DetailPage kind={r.kind_label} source={r.source.name} title={r.title} subtitle={r.artist || undefined} facts={facts}
    notes={r.images.length ? <>{r.images.map(i => <figure key={i.file || i.url} className="at-figure"><img src={i.file ? provenance.imageUrl(i.file) : i.url} alt={i.caption} loading="lazy" referrerPolicy="no-referrer" />
      <figcaption className="at-muted">{[i.source, i.rights].filter(Boolean).join(", ")}</figcaption></figure>)}</> : r.image_note ? <p className="at-muted">{r.image_note}</p> : undefined}
    linked={forms ? <Section title="This record’s work"><p><button type="button" className="at-link" onClick={() => nav.openWork(r.id)}>Open the work this record belongs to</button></p></Section>
      : <Section title={r.kind_label}>{note && <p className="at-muted">{note}</p>}<p><button type="button" className="at-link" onClick={() => nav.openWork(r.id)}>Open this record’s page, with its places</button></p></Section>}
    cite={<Cite versionId={cfg.generation} text={citeText({ title: r.title, source: r.source.name, identifier: r.source.ref || r.id, uri: r.source.url, generation: cfg.generation })} />}
    technicalTitle="Source and details"
    technical={<dl className="at-attrs">
      {r.source.url && <div><dt>Source record</dt><dd><a href={r.source.url} target="_blank" rel="noreferrer">{r.source.ref} <ArrowSquareOut size={12} aria-hidden="true" /></a></dd></div>}
      {r.source.licence && <div><dt>Licence</dt><dd>{r.source.licence}</dd></div>}
      {r.source.note && <div><dt>Note from the source</dt><dd>{r.source.note}</dd></div>}
      {r.source.credit && <div><dt>Credit</dt><dd>{r.source.credit}</dd></div>}
      {r.numbers.map((n, i) => <div key={i}><dt>{n.kind}</dt><dd>{n.verbatim}{n.how !== "stated" ? ` (${n.how})` : ""}</dd></div>)}
      <div><dt>Identifier</dt><dd><code>{r.id}</code></dd></div>
    </dl>} />;
}

/* ---------- people ---------- */

const personRow = (p: PersonRow): RowData => ({ id: p.name, opens: "page", kind: `${fmt(p.records)} ${p.records === 1 ? "record" : "records"}`, title: p.name });

export function PeoplePage({ route, nav }: { route: ProvRoute; nav: ProvNav }) {
  return <div className="at-view">
    <header className="at-list-head"><h1 className="at-list-title" tabIndex={-1}>People</h1>
      <p className="at-muted">Owners, dealers, buyers and artists, as records write their names. Names in a museum’s own ownership sentence are not listed here; search finds them.</p></header>
    <EvidenceList<PersonRow> listKey="people" state={listOf(route)} onList={next => nav.go(next, false)} noun={["name", "names"]} placeholder="Filter by name"
      load={(o, signal) => works.people(o.q, o.offset, signal)} row={personRow} onOpen={row => nav.openPerson(row.id)} table={{ head: ["name", "records"], cells: p => [p.name, p.records] }} />
  </div>;
}

export function PersonPage({ name, query, route, nav, answer, cfg }: { name: string; query: WorksQuery; route: ProvRoute; nav: ProvNav; answer: FilterAnswer | null; cfg: ProvConfig }) {
  const facts: Fact[] = answer ? [{ label: "Works naming them", value: fmt(answer.works_only) }, ...(answer.loose_records ? [{ label: "Other records naming them", value: fmt(answer.loose_records) }] : []), { label: "Places", value: fmt(answer.place_count) }] : [];
  return <DetailPage kind="Person" title={name} facts={facts} loading={answer ? undefined : "Loading the works"}
    evidenceTitle="Works" evidence={<WorkList query={query} listKey={`person|${JSON.stringify(query)}`} route={route} nav={nav} />}
    cite={<Cite versionId={cfg.generation} text={citeText({ title: name, source: "Names on records", identifier: name, generation: cfg.generation })} />} />;
}

/* ---------- sources ---------- */

/** What each kind of record is. Numbers, dates and rights come from the export. */
const SOURCE_TEXT: Record<string, string> = {
  card: "Property cards of the Allied collecting points and the card file of the Nazi looting agency, held by the US National Archives.",
  museum: "Paintings as published by museums, with their ownership histories.",
  notice: "France’s notices for works recovered from Germany and kept by French museums (MNR).",
  wikidata: "Wikidata items that state a number from the Munich collecting point. Anyone can edit Wikidata.",
  ledger: "Entries from a dealer’s stock books that a museum cites.",
  photo: "Photographs from the Munich collecting point, linked to a Wikidata item by the number on the back of the print.",
};

export function SourcesPage({ cfg, nav }: { cfg: ProvConfig; nav: ProvNav }) {
  return <div className="at-view at-about">
    <header className="at-view-head"><h1 className="at-title" tabIndex={-1}>Sources</h1></header>
    <p className="at-meta"><span className="at-meta-item">Exported {cfg.exported_at.slice(0, 10)}</span><span className="at-meta-item">{cfg.sources.length} kinds of record</span></p>
    <Section title="Kinds of record"><ul className="at-sources-list">{cfg.sources.map(s => <li key={s.kind} className="at-source">
      <div className="at-source-head"><button type="button" className="at-link at-source-name" data-open={s.kind} onClick={() => nav.openSource(s.kind)}>{s.label}</button>
        <span className="at-source-licence">{s.licences?.length ? s.licences[0].name : s.rights.length ? s.rights[0].name : "Licence not recorded"}</span></div>
      <p className="at-source-meta">{fmt(s.records)} records · {s.work === false ? "listed as records, not as works" : `${fmt(s.works_placed)} works on the map`}{s.first !== null ? ` · ${s.first}–${s.last}` : ""}</p>
      <p className="at-source-meta at-muted">{SOURCE_TEXT[s.kind] || s.note}</p>
    </li>)}</ul></Section>
  </div>;
}

export function SourceDetail({ kind, route, nav, cfg }: { kind: string; route: ProvRoute; nav: ProvNav; cfg: ProvConfig }) {
  const s = cfg.sources.find(x => x.kind === kind);
  if (!s) return <DetailPage kind="Source" title="Source not found" facts={[]} details={<p className="at-muted">No kind of record is called {kind}. <button type="button" className="at-link" onClick={() => nav.go({ view: "sources" })}>All sources</button></p>} />;
  const facts: Fact[] = [
    { label: "Records", value: fmt(s.records) },
    // A kind that forms no work (an auction sale, a lot) has records, never works.
    ...(s.work === false ? [{ label: "Works", value: "None: each is listed as a record of its kind" }] : [{ label: "Works", value: `${fmt(s.works)}, ${fmt(s.works_placed)} on the map` }]),
    { label: "Dates covered", value: s.first !== null ? `${s.first}–${s.last}` : "Not recorded" },
    { label: "Picture rights", value: s.rights.length ? s.rights.map(r => `${r.name} ${fmt(r.records)}`).join(", ") : "No pictures from this kind of record" },
    { label: "Licence of the records", value: s.licences?.length ? s.licences.map(r => `${r.name} ${fmt(r.records)}`).join(", ") : "Not recorded in this export" },
    ...(s.credits?.length ? [{ label: "Credit the records give", value: s.credits.slice(0, 3).map(r => r.name).join("; ") }] : []),
    ...(s.link ? [{ label: "Published at", value: <a href={s.link} target="_blank" rel="noreferrer">{s.link.replace(/^https?:\/\//, "")} <ArrowSquareOut size={12} aria-hidden="true" /></a> }] : []),
    { label: s.kind === "museum" ? "Museums" : "Publisher", value: s.institutions.slice(0, 12).map(i => `${i.name} ${fmt(i.records)}`).join(", ") + (s.institutions.length > 12 ? ` and ${s.institutions.length - 12} more` : "") },
  ];
  const q: WorksQuery = { q: "", from: route.from, to: route.to, how: route.how, src: kind, kind: route.at ? "" : route.kind, place: route.at, held: route.held };
  return <DetailPage kind="Source" title={s.label} summary={SOURCE_TEXT[s.kind] || s.note || undefined} facts={facts} evidenceTitle={s.work === false ? "Records of this kind" : "Works with this kind of record"} evidence={<WorkList query={q} listKey={`source|${JSON.stringify(q)}`} route={route} nav={nav} sources={cfg.sources} />}
    cite={<Cite title="Cite this source" versionId={cfg.generation} text={citeText({ title: s.label, source: s.institutions[0]?.name, identifier: s.kind, uri: s.link, generation: cfg.generation })} />} />;
}

/* ---------- search ---------- */

/**
 * The search page's one count, the pager's number split by kind so the parts add up to it: "39 works and 158 auction
 * lots match.", then where the works are. The list shows the works first, then the other records.
 */
export function searchLine(a: Pick<FilterAnswer, "works_only" | "place_count" | "no_place"> & Partial<Pick<FilterAnswer, "loose_records" | "records_by_kind">>,
  sources?: Pick<SourceInfo, "kind" | "label" | "work">[] | null): string {
  const loose = a.loose_records || 0;
  const count = listCount(a.works_only, recordsLine(a.records_by_kind, loose, sources));
  const verb = a.works_only + loose === 1 ? "matches" : "match";
  if (!a.works_only) return loose ? `${count} ${verb}. ${loose === 1 ? "It is not a work" : "None of them is a work"}.` : "Nothing matches.";
  const places = `${fmt(a.place_count)} ${a.place_count === 1 ? "place" : "places"}`;
  // Records that belong to no work have no place either; only the works without one are counted here.
  const none = Math.max(0, a.no_place - loose);
  const unplaced = none ? `; ${fmt(none)} of them ${none === 1 ? "has" : "have"} no place` : "";
  return `${count} ${verb}. ${a.works_only === 1 ? "The work is" : "The works are"} at ${places}${unplaced}.`;
}
/** A row's title, cut at a word end: an auction lot's title is its whole catalogue entry. The page shows it in full. */
const TITLE_MOST = 150;
export const rowTitle = (text: string, most = TITLE_MOST): string => text.length <= most ? text : `${text.slice(0, text.lastIndexOf(" ", most) > 60 ? text.lastIndexOf(" ", most) : most)} …`;


export function SearchResults({ query, route, nav, answer, sources }: { query: WorksQuery; route: ProvRoute; nav: ProvNav; answer: FilterAnswer | null; sources?: SourceInfo[] | null }) {
  if (!route.q) return <div className="at-view"><header className="at-list-head"><h1 className="at-list-title" tabIndex={-1}>Search</h1></header><p className="at-muted">Write a title, name or number in the box at the top.</p></div>;
  return <div className="at-view">
    {/* The count is said once in the panel, here; the filters above leave it out on this page. */}
    <header className="at-list-head"><h1 className="at-list-title" tabIndex={-1}>{route.q}</h1>
      <p className="at-muted">{answer ? searchLine(answer, sources) : "Searching…"}</p></header>
    {!answer ? <Skeleton rows={6} label="Searching" /> : <WorkList query={query} listKey={`search|${JSON.stringify(query)}`} route={route} nav={nav}
      placeholder="Narrow these results by title, artist, name or number" />}
  </div>;
}

export { HOW_WORDS };
