/**
 * Art provenance's pages around Records: Start (the search box and the ways in), Places (every place), one place (where
 * its works came from and went, and the works there), and Sources (what is held). Places and Sources are lists like
 * Records and Review and are built from the same pieces (parts.tsx). They read the same service as Records, so a count
 * here is the count Records gives for the same question.
 */
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useLoad } from "../useLoad";
import { countryName, fmt, works, type FilterAnswer, type ProvConfig, type WorksPlaceAnswer } from "../provenanceWorks";
import { dateWords, EMPTY_FIND, findQuery, findUrl, nameOf, recordsOf } from "./findModel";
import { countOf, pageOf, sortClick } from "./listModel";
import { Empty, FilterButton, Filters, Foot, ListHead, ListSkeleton, NamedChoices, Problem, SearchBox, SortHead, Tabs } from "./parts";
import { countryCounts, licenceLine, linkedWorks, listPlaces, MAP_VIEW, NETWORK_PATH, parsePlaces, PLACES_PAGE, PLACES_PATH, placesUrl, placeUrl, providerLine, SOURCES_PATH, totals, typeTabs, typeOne, type PlaceSort, type PlacesState } from "./placesModel";
import { fileUrl } from "./recordModel";
import { REVIEW_PATH } from "./reviewModel";
import { PvHeader, RECORDS_HINT, type Section } from "./PvHeader";
import "./find.css";

const NONE = findQuery(EMPTY_FIND);
const useConfig = () => useLoad<ProvConfig>("prov-config", s => works.config(s));
const useTitle = (title: string) => useEffect(() => { document.title = `${title} · Verso`; }, [title]);

/** A page that is read from top to bottom and scrolls as a whole: the start page and one place. */
function Shell({ section, title, noSearch, children }: { section: Section; title: string; noSearch?: boolean; children: ReactNode }) {
  useTitle(title);
  return <div className="pv"><PvHeader current={section} noSearch={noSearch} /><main className="pv-main pv-page" id="pv-main">{children}</main></div>;
}
const Loading = () => <div className="pv-skel-block pv-read-page" aria-busy="true" aria-label="Loading"><i style={{ width: "30%" }} /><i style={{ width: "88%" }} /><i style={{ width: "80%" }} /><i style={{ width: "84%" }} /><i style={{ width: "60%" }} /></div>;
const Failed = ({ what, retry }: { what: string; retry: () => void }) => <p className="pv-problem pv-problem-flush" role="alert">Couldn’t load {what}. <button type="button" className="pv-link" onClick={retry}>Retry</button></p>;
const Bar = ({ share }: { share: number }) => <span className="pv-meter" aria-hidden="true"><i style={{ width: `${Math.max(0.5, Math.min(100, share * 100))}%` }} /></span>;

export function StartPage() {
  const config = useConfig();
  const differ = useLoad<FilterAnswer>("start-differ", s => works.filter({ ...NONE, differ: "1" }, { sort: "title", desc: false, offset: 0, limit: 1 }, s));
  const [typed, setTyped] = useState("");
  const t = config.data ? totals(config.data) : null;
  return <Shell section="none" title="Search" noSearch>
    <div className="pv-home">
      <h1>Search the records</h1>
      <SearchBox look="page" label="Search records" placeholder={`Search records: ${RECORDS_HINT}`} value={typed} onChange={setTyped} autoFocus
        onEnter={() => location.assign(findUrl({ ...EMPTY_FIND, q: typed.trim() }))}>
        <button type="submit" className="pv-btn is-primary">Search</button>
      </SearchBox>
      <p className="pv-meta">An inventory, card or lot number, a person, a title, or a museum’s reference.</p>
      <nav className="pv-home-ways" aria-label="Browse">
        <a href={findUrl(EMPTY_FIND)}><b>Records</b><span>{t ? `${fmt(t.works)} works, with filters for holder, location and date` : "Works, with filters for holder, location and date"}</span></a>
        <a href={findUrl({ ...EMPTY_FIND, differs: "any" })}><b>Discrepancies</b><span>{differ.data ? `${fmt(differ.data.works_only)} works where a check found two records differ` : "Works where a check found two records differ"}</span></a>
        <a href={REVIEW_PATH}><b>Review</b><span>What the checks found, with both records side by side</span></a>
        <a href={PLACES_PATH}><b>Places</b><span>Depots, collecting points, museums and towns</span></a>
        <a href={NETWORK_PATH}><b>Network</b><span>Directed wartime movement corridors between depots, collecting points and museums</span></a>
        <a href={SOURCES_PATH}><b>Sources</b><span>{t ? `${fmt(t.sources)} sources, and the terms each is held on` : "What is held, and on what terms"}</span></a>
        <a href={MAP_VIEW}><b>Map</b><span>The places of the records on a map</span></a>
      </nav>
      {config.error ? <Failed what="the totals" retry={config.retry} /> : t && <p className="pv-meta pv-home-about">{fmt(t.records)} records · {fmt(t.sources)} sources · {fmt(t.works)} works{t.date && ` · data release ${t.date}`}</p>}
    </div>
  </Shell>;
}

export function PlacesPage() {
  const [state, setState] = useState<PlacesState>(() => parsePlaces(location.search));
  useTitle(state.q ? `${state.q} · Places` : "Places");
  const stateRef = useRef(state);
  const go = useCallback((next: Partial<PlacesState>, push = true) => {
    // Any change but a move through the pages starts the list at its first page.
    const target = { ...stateRef.current, ...next, page: "page" in next ? next.page ?? 1 : 1 };
    stateRef.current = target;
    if (push) history.pushState(null, "", placesUrl(target)); else history.replaceState(null, "", placesUrl(target));
    setState(target);
  }, []);
  useEffect(() => {
    const pop = () => { stateRef.current = parsePlaces(location.search); setState(stateRef.current); };
    addEventListener("popstate", pop);
    return () => removeEventListener("popstate", pop);
  }, []);
  const all = useLoad<FilterAnswer>("places-all", s => works.filter(NONE, { sort: "title", desc: false, offset: 0, limit: 1 }, s));
  const places = all.data?.places;
  const rows = useMemo(() => listPlaces(places || [], state), [places, state]);
  // A tab counts the places it would list under the search and the country; a country, those under the search and the tab.
  const anyType = useMemo(() => listPlaces(places || [], { ...state, type: "" }), [places, state]);
  const tabs = useMemo(() => typeTabs(places || [], anyType, state.type), [places, anyType, state.type]);
  const countries = useMemo(() => countryCounts(listPlaces(places || [], { ...state, country: "" })), [places, state]);
  const shown = pageOf(rows, state.page, PLACES_PAGE);
  const most = rows.reduce((m, p) => Math.max(m, p.works), 0) || 1;
  const sortBy = (k: PlaceSort) => go(sortClick<PlaceSort>(state, k, ["works"]));
  const head = (k: PlaceSort, label: string, className?: string) => <SortHead label={label} className={className} on={state.sort === k} desc={state.desc} onSort={() => sortBy(k)} />;
  const set = [...(state.q ? [{ label: `Remove “${state.q}”`, onClick: () => go({ q: "" }) }] : []),
    ...(state.type ? [{ label: `Remove ${tabs.find(t => t.kind === state.type)?.label ?? "the type"}`, onClick: () => go({ type: "" }) }] : []),
    ...(state.country ? [{ label: `Remove ${countryName(state.country) || state.country}`, onClick: () => go({ country: "" }) }] : [])];
  return <div className="pv">
    <PvHeader current="places" search={{ q: state.q, what: "places", hint: "name or country", onLive: (q, push) => go({ q }, push) }} />
    <main className="pv-main" id="pv-main">
      <ListHead title="Places" line={all.error ? "Couldn’t load the places." : !places ? "Loading…" : countOf(rows.length, places.length, "place", "places", state.q)}>
        <a className="pv-btn" href={MAP_VIEW}>Map</a>
      </ListHead>
      <Tabs label="Type" tabs={tabs.map(t => ({ key: t.kind, label: t.label, count: t.count }))} current={state.type} all={places ? anyType.length : undefined}
        hrefOf={k => placesUrl({ ...state, type: k, page: 1 })} onPick={k => go({ type: k })} />
      <Filters set={state.country ? 1 : 0} onClearAll={() => go({ country: "" })}>
        <FilterButton name="Country" value={state.country ? countryName(state.country) || state.country : ""} onClear={() => go({ country: "" })}>
          {close => <NamedChoices items={countries} chosen={state.country} placeholder="Search countries" onPick={id => { go({ country: id }); close(); }} />}
        </FilterButton>
      </Filters>
      <div className="pv-body">
        <div className="pv-table">
          {all.error ? <Problem what="the places" retry={all.retry} /> : !places ? <ListSkeleton />
            : rows.length === 0 ? <Empty title="No places" text={set.length > 1 ? "No place matches all of these together. Remove one:" : "No place matches."} actions={set} />
            : <table className="pv-places-table">
              <thead><tr>{head("name", "Place")}{head("type", "Type")}{head("country", "Country")}<th className="pv-col-meter" aria-hidden="true" />{head("works", "Works", "pv-num")}</tr></thead>
              <tbody>{shown.rows.map(p => <tr key={p.id}>
                <td className="pv-title"><a href={placeUrl(p.id)}>{p.name}</a></td>
                <td>{typeOne(p.kind)}</td><td>{countryName(p.country) || <span className="pv-none">—</span>}</td>
                <td className="pv-col-meter"><Bar share={p.works / most} /></td>
                <td className="pv-num"><a href={findUrl({ ...EMPTY_FIND, at: p.id })} title={`The ${fmt(p.works)} works at ${p.name}, in Records`}>{fmt(p.works)}</a></td>
              </tr>)}</tbody>
            </table>}
          {places && rows.length > 0 && <Foot from={shown.from} to={shown.to} total={rows.length}
            onPrev={shown.page > 1 ? () => go({ page: shown.page - 1 }) : undefined} onNext={shown.to < rows.length ? () => go({ page: shown.page + 1 }) : undefined} />}
        </div>
      </div>
    </main>
  </div>;
}

function Flow({ title, total, places, own }: { title: string; total: number; places: WorksPlaceAnswer["before"]["places"]; own: string }) {
  const [open, setOpen] = useState(false);
  const others = places.filter(p => p.id !== own);
  const shown = open ? others : others.slice(0, 5);
  const most = others.reduce((m, p) => Math.max(m, p.n), 0) || 1;
  return <section>
    <h2>{title}<span className="pv-h2n">{fmt(total)} {total === 1 ? "work" : "works"}</span></h2>
    {others.length === 0 ? <p className="pv-empty-line">None recorded.</p> : <div className="pv-scroll"><table className="pv-plain pv-wide">
      <thead><tr><th>Place</th><th className="pv-col-meter" /><th className="pv-num">Works</th></tr></thead>
      <tbody>{shown.map(p => <tr key={p.id}><td><a className="pv-strong" href={placeUrl(p.id)}>{p.name}</a><small>{typeOne(p.kind)}</small></td><td className="pv-col-meter"><Bar share={p.n / most} /></td><td className="pv-num">{fmt(p.n)}</td></tr>)}</tbody>
    </table></div>}
    {others.length > 5 && <button type="button" className="pv-link pv-link-flush" aria-expanded={open} onClick={() => setOpen(o => !o)}>{open ? "Show fewer" : `Show all ${fmt(others.length)}`}</button>}
  </section>;
}

export function PlacePage({ id }: { id: string }) {
  const config = useConfig();
  const now = config.data?.now;
  const flows = useLoad<WorksPlaceAnswer>(now ? `place-flows|${id}` : null, s => works.place(id, now!, s));
  const list = useLoad<FilterAnswer>(`place-works|${id}`, s => works.filter({ ...NONE, place: id }, { sort: "title", desc: false, offset: 0, limit: 25 }, s));
  const place = flows.data?.place;
  const name = place?.name || list.data?.selected?.name || "Place";
  const total = list.data?.works.total;
  return <Shell section="places" title={name}>
    <div className="pv-read-page">
      <p className="pv-crumb"><a href={PLACES_PATH}>Places</a></p>
      {flows.missing || list.missing ? <div className="pv-empty pv-empty-flush"><h2>Place not found</h2><p>Its identifier may have changed in a newer data release.</p><p><a className="pv-btn is-primary" href={PLACES_PATH}>All places</a></p></div> : <>
        <div className="pv-bar pv-bar-flush">
          <div className="pv-bar-title">
            {place && <span className="pv-tag">{typeOne(place.kind)}</span>}{place?.country && <> <span className="pv-tag">{countryName(place.country)}</span></>}
            <h1 className="pv-file-title">{name}</h1>
            <p className="pv-sub">{[total !== undefined ? `${fmt(total)} ${total === 1 ? "work" : "works"}` : "", flows.data?.note || place?.note || ""].filter(Boolean).join(" · ")}</p>
          </div>
          <a className="pv-btn is-primary" href={findUrl({ ...EMPTY_FIND, at: id })}>Open in Records</a>
          <a className="pv-btn" href={`${MAP_VIEW}&at=${encodeURIComponent(id)}`}>Map</a>
        </div>
        {flows.error && !flows.missing ? <Failed what="this place" retry={flows.retry} /> : !flows.data ? <Loading /> : <div className="pv-two">
          <Flow title="Came from" total={flows.data.before.n} places={flows.data.before.places} own={id} />
          <Flow title="Went to" total={flows.data.next.n} places={flows.data.next.places} own={id} />
        </div>}
        <section>
          <h2>Works<span className="pv-h2n">{total !== undefined && total > 25 ? `first 25 of ${fmt(total)}` : ""}</span></h2>
          {list.error ? <Failed what="the works" retry={list.retry} /> : !list.data ? <Loading /> : list.data.works.items.length === 0 ? <p className="pv-empty-line">No works.</p> : <div className="pv-scroll"><table className="pv-plain pv-wide">
            <thead><tr><th style={{ width: "30%" }}>Title</th><th style={{ width: "17%" }}>Artist</th><th style={{ width: "17%" }}>Source</th><th style={{ width: "18%" }}>Source text</th><th>Date</th></tr></thead>
            <tbody>{list.data.works.items.map(w => { const n = nameOf(w); return <tr key={w.id}>
              <td><a className="pv-strong" href={fileUrl(w.id)}>{w.title || "Untitled"}</a></td>
              <td>{n.name || <span className="pv-none">—</span>}{n.note && <small>{n.note}</small>}</td>
              <td>{recordsOf(w)}</td>
              <td>{w.placed?.words ? `“${w.placed.words}”` : <span className="pv-none">—</span>}{w.placed?.field && <small>{w.placed.field}</small>}</td>
              <td>{dateWords(w.placed?.date_words) || <span className="pv-none">{w.placed?.undated ? "Undated" : "—"}</span>}</td>
            </tr>; })}</tbody>
          </table></div>}
          {total !== undefined && total > 25 && <p className="pv-more"><a href={findUrl({ ...EMPTY_FIND, at: id })}>All {fmt(total)} in Records</a></p>}
        </section>
      </>}
    </div>
  </Shell>;
}

export function SourcesPage() {
  useTitle("Sources");
  const config = useConfig();
  const cfg = config.data;
  const t = cfg ? totals(cfg) : null;
  const rows = useMemo(() => cfg ? [...cfg.sources].filter(s => s.records > 0).sort((a, b) => (linkedWorks(b) ? 1 : 0) - (linkedWorks(a) ? 1 : 0) || b.records - a.records) : [], [cfg]);
  return <div className="pv">
    <PvHeader current="sources" />
    <main className="pv-main" id="pv-main">
      <ListHead title="Sources" line={config.error ? "Couldn’t load the sources." : !t ? "Loading…" : `${fmt(t.sources)} sources · ${fmt(t.records)} records · ${fmt(t.works)} works${t.date ? ` · data release ${t.date}` : ""}`} />
      <div className="pv-body">
        <div className="pv-table">
          {config.error ? <Problem what="the sources" retry={config.retry} /> : !cfg ? <ListSkeleton /> : <>
            <table className="pv-sources-table">
              <thead><tr><th>Source</th><th>Provider</th><th className="pv-num">Records</th><th className="pv-num">Linked to works</th><th>Licence</th></tr></thead>
              <tbody>{rows.map(s => { const linked = linkedWorks(s); return <tr key={s.kind}>
                <td className="pv-title"><a href={findUrl({ ...EMPTY_FIND, src: s.kind })} title={`The records of ${s.label}, in Records`}>{s.label}</a>{s.note && <small>{s.note}</small>}</td>
                <td>{s.link ? <a href={s.link} target="_blank" rel="noreferrer">{providerLine(s) || s.link}</a> : providerLine(s) || <span className="pv-none">—</span>}</td>
                <td className="pv-num">{fmt(s.records)}</td>
                <td className="pv-num">{linked ? fmt(linked) : <span className="pv-none">—</span>}</td>
                <td className="pv-quiet">{licenceLine(s) || <span className="pv-none">—</span>}</td>
              </tr>; })}</tbody>
            </table>
            <p className="pv-meta pv-list-note">“Linked to works” counts works that include a record from the source. A dash means the source is searchable but not yet linked.</p>
          </>}
        </div>
      </div>
    </main>
  </div>;
}
