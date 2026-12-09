/**
 * Art provenance's pages around Records: Start (editorial research home with live
 * typeahead, corpus KPIs, and source coverage), Places (every place), one place
 * (where its works came from and went, and the works there), and Sources (what is held).
 */
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { provenance, type MatchQueuePage } from "../api";
import { useLoad } from "../useLoad";
import { countryName, fmt, works, type AuthoritiesAnswer, type FilterAnswer, type KbStatsAnswer, type ProvConfig, type WorksPlaceAnswer } from "../provenanceWorks";
import { dateWords, EMPTY_FIND, findQuery, findUrl, nameOf, recordsOf } from "./findModel";
import { countOf, pageOf, sortClick } from "./listModel";
import { DataSwitch, Empty, ExploreSwitch, FilterButton, Filters, Foot, ListHead, ListSkeleton, NamedChoices, Problem, SearchBox, SortHead, Tabs } from "./parts";
import { countryCounts, FRAMEWORKS_PATH, licenceLine, linkedWorks, listPlaces, MAP_VIEW, NETWORK_PATH, parsePlaces, PLACES_PAGE, PLACES_PATH, placesUrl, placeUrl, providerLine, SOURCES_PATH, totals, typeTabs, typeOne, type PlaceSort, type PlacesState } from "./placesModel";
import { fileUrl } from "./recordModel";
import { EMPTY_REVIEW, REVIEW_PATH, reviewUrl } from "./reviewModel";
import { GlobalTypeahead, PvHeader, RECORDS_HINT, type Section } from "./PvHeader";
import { NAV_EVENT, navigateTo } from "./router";
import "./find.css";

const NONE = findQuery(EMPTY_FIND);
const useConfig = () => useLoad<ProvConfig>("prov-config", s => works.config(s));
const useTitle = (title: string) => useEffect(() => { document.title = `${title} · Verso`; }, [title]);

/** A page that is read from top to bottom and scrolls as a whole: the start page and one place. */
function Shell({ section, title, noSearch, tone = "light", flush = false, children }: { section: Section; title: string; noSearch?: boolean; tone?: "light" | "dark"; flush?: boolean; children: ReactNode }) {
  useTitle(title);
  return <div className="pv"><PvHeader current={section} noSearch={noSearch} tone={tone} /><main className={`pv-main pv-page${flush ? " pv-page-flush" : ""}`} id="pv-main">{children}</main></div>;
}
const Loading = () => <div className="pv-skel-block pv-read-page" aria-busy="true" aria-label="Loading"><i style={{ width: "30%" }} /><i style={{ width: "88%" }} /><i style={{ width: "80%" }} /><i style={{ width: "84%" }} /><i style={{ width: "60%" }} /></div>;
const Failed = ({ what, retry }: { what: string; retry: () => void }) => <p className="pv-problem pv-problem-flush" role="alert">Couldn’t load {what}. <button type="button" className="pv-link" onClick={retry}>Retry</button></p>;
const Bar = ({ share }: { share: number }) => <span className="pv-meter" aria-hidden="true"><i style={{ width: `${Math.max(0.5, Math.min(100, share * 100))}%` }} /></span>;

const SAMPLE_QUERIES = [
  { label: "MNR 188", q: "MNR 188" },
  { label: "Munich 4833", q: "Munich 4833" },
  { label: "Haberstock", q: "Haberstock" },
  { label: "Alt Aussee", q: "Alt Aussee" },
];

export function StartPage() {
  const config = useConfig();
  const differ = useLoad<FilterAnswer>("start-differ", s => works.filter({ ...NONE, differ: "1" }, { sort: "featured", desc: false, offset: 0, limit: 1 }, s));
  const showcase = useLoad<MatchQueuePage>("start-showcase", s => provenance.matchQueue({ kind: "visual_candidate", decision: "all", q: "", offset: 0, limit: 6 }, s));
  const gallery = useLoad<FilterAnswer>("start-gallery", s => works.filter({ ...NONE, pic: "1", src: "museum" }, { sort: "featured", desc: false, offset: 0, limit: 4 }, s));
  const [plateIdx, setPlateIdx] = useState(0);
  const [typed, setTyped] = useState("");
  const [focused, setFocused] = useState(false);
  const t = config.data ? totals(config.data) : null;
  const topSources = useMemo(() => {
    if (!config.data) return [];
    return [...config.data.sources].filter(s => s.records > 0).sort((a, b) => b.records - a.records).slice(0, 6);
  }, [config.data]);
  const maxSrc = topSources[0]?.records || 1;
  const pairs = useMemo(() => (showcase.data?.items || []).filter(it => it.a.picture_file && it.b.picture_file), [showcase.data]);
  const featuredPair = pairs.length > 0 ? pairs[plateIdx % pairs.length] : null;
  const galleryWorks = useMemo(() => (gallery.data?.works.items || []).filter(w => !!w.picture).slice(0, 4), [gallery.data]);

  return <Shell section="none" title="Art Provenance Archive" noSearch tone="dark" flush>
    {/* 1. Museum Exhibition Stage — Deep Obsidian with Live Archival Diptych */}
    <section className="pv-stage">
      <div className="pv-stage-inner">
        <div className="pv-stage-copy">
          <p className="pv-stage-kicker">Verso · Art Provenance Archive</p>
          <h1>Trace artworks across wartime archives, museum collections, and restitution records.</h1>
          <p className="pv-stage-sub">Search inventory numbers, collecting point cards, museum ownership histories, commission rulings, and auction catalogs — with primary wording and archival photographs preserved side by side.</p>

          <div
            className="pv-hero-search"
            onFocus={() => setFocused(true)}
            onBlur={() => window.setTimeout(() => setFocused(false), 120)}
          >
            <SearchBox look="page" label="Search records" placeholder={`Search records: ${RECORDS_HINT}`} value={typed} onChange={setTyped} autoFocus
              onEnter={() => { setFocused(false); navigateTo(findUrl({ ...EMPTY_FIND, q: typed.trim() })); }}>
              <button type="submit" className="pv-btn is-primary">Search</button>
            </SearchBox>
            {focused && <GlobalTypeahead value={typed} onSelect={() => setFocused(false)} anchor="page" />}
          </div>

          <div className="pv-stage-examples">
            <span>Try</span>
            {SAMPLE_QUERIES.map(s => (
              <a key={s.q} href={findUrl({ ...EMPTY_FIND, q: s.q })}>{s.label}</a>
            ))}
          </div>
        </div>

        <div className="pv-stage-exhibit" aria-label="Featured archival correspondence">
          {featuredPair ? (
            <>
              <a
                className="pv-diptych"
                href={reviewUrl({ ...EMPTY_REVIEW, mode: "visual", id: featuredPair.link_id })}
              >
                <figure className="pv-diptych-frame is-a">
                  <img
                    src={provenance.imageUrl(featuredPair.a.picture_file!)}
                    alt={featuredPair.a.title}
                  />
                  <figcaption>
                    {featuredPair.a.source?.ref
                      ? featuredPair.a.source.ref.replace(/^Munich photo,\s*number\s*/i, "Munich CCP · #")
                      : "Munich CCP · Archival photo"}
                  </figcaption>
                </figure>
                <figure className="pv-diptych-frame is-b">
                  <img
                    src={provenance.imageUrl(featuredPair.b.picture_file!)}
                    alt={featuredPair.b.title}
                  />
                  <figcaption>{featuredPair.b.source?.name || "Catalogued work"}</figcaption>
                </figure>
              </a>
              <div className="pv-diptych-label">
                <div>
                  <a className="pv-diptych-title" href={reviewUrl({ ...EMPTY_REVIEW, mode: "visual", id: featuredPair.link_id })}>
                    {featuredPair.b.title || featuredPair.a.title}
                  </a>
                  <p className="pv-diptych-meta">
                    {[featuredPair.b.artist || "Unattributed", `${featuredPair.a.title}`].filter(Boolean).join(" · ")}
                  </p>
                </div>
                {pairs.length > 1 && (
                  <div className="pv-diptych-nav">
                    <span>{(plateIdx % pairs.length) + 1} / {pairs.length}</span>
                    <button
                      type="button"
                      aria-label="Previous featured correspondence"
                      onClick={() => setPlateIdx(i => (i - 1 + pairs.length) % pairs.length)}
                    >
                      ‹
                    </button>
                    <button
                      type="button"
                      aria-label="Next featured correspondence"
                      onClick={() => setPlateIdx(i => (i + 1) % pairs.length)}
                    >
                      ›
                    </button>
                  </div>
                )}
              </div>
            </>
          ) : (
            <div className="pv-diptych-skel" aria-hidden="true" />
          )}
        </div>
      </div>
    </section>

    {/* 2. Warm Limestone Architectural Corpus Ledger */}
    {config.error ? (
      <div className="pv-home-wrap"><Failed what="the corpus totals" retry={config.retry} /></div>
    ) : t && (
      <section className="pv-ledger-band" aria-label="Corpus summary">
        <div className="pv-home-wrap">
          <div className="pv-ledger pv-ledger-open">
            <a className="pv-ledger-cell" href={findUrl(EMPTY_FIND)}>
              <span className="pv-ledger-label">Linked works</span>
              <strong>{fmt(t.works)}</strong>
            </a>
            <a className="pv-ledger-cell" href={SOURCES_PATH}>
              <span className="pv-ledger-label">Indexed records</span>
              <strong>{fmt(t.records)}</strong>
            </a>
            <a className="pv-ledger-cell" href={SOURCES_PATH}>
              <span className="pv-ledger-label">Archival sources</span>
              <strong>{fmt(t.sources)}</strong>
            </a>
            <a className="pv-ledger-cell is-accent" href={REVIEW_PATH}>
              <span className="pv-ledger-label">Flagged discrepancies</span>
              <strong>{differ.data ? fmt(differ.data.works_only) : "…"}</strong>
            </a>
          </div>
        </div>
      </section>
    )}

    {/* 3. From the Collections — Illuminated Museum Gallery Wall */}
    {(gallery.loading || galleryWorks.length > 0) && (
      <section className="pv-gallery-band" aria-labelledby="home-gallery-heading">
        <div className="pv-home-wrap">
          <div className="pv-section-head">
            <h2 id="home-gallery-heading">From the Collections</h2>
            <a className="pv-section-link" href={findUrl(EMPTY_FIND)}>Explore all works →</a>
          </div>
          {galleryWorks.length === 0 ? (
            <div className="pv-wall" aria-busy="true">
              {[0, 1, 2, 3].map(i => (
                <div key={i} className="pv-wall-item">
                  <div className="pv-wall-mat" />
                </div>
              ))}
            </div>
          ) : (
            <div className="pv-wall">
              {galleryWorks.map(w => {
                const artist = nameOf(w);
                return (
                  <a key={w.id} className="pv-wall-item" href={fileUrl(w.id)}>
                    <figure className="pv-wall-mat">
                      <img src={provenance.imageUrl(w.picture!)} alt={w.title} loading="lazy" />
                    </figure>
                    <div className="pv-wall-caption">
                      <span className="pv-wall-kicker">{w.place || "Museum Collection"}</span>
                      <strong>{w.title || "Untitled"}</strong>
                      <span>{artist.name || "Unattributed"}</span>
                    </div>
                  </a>
                );
              })}
            </div>
          )}
        </div>
      </section>
    )}

    {/* 4. Workspaces Directory & Coverage Footer */}
    <div className="pv-home-rest">
      <div className="pv-home-wrap">
        <section className="pv-home-section">
          <div className="pv-section-head">
            <h2>Workspaces</h2>
          </div>
          <nav className="pv-dir-grid" aria-label="Browse">
            <a className="pv-dir-item" href={findUrl(EMPTY_FIND)}>
              <div className="pv-dir-top">
                <span className="pv-dir-kicker">01 · Explore</span>
                <span className="pv-dir-arrow" aria-hidden="true">→</span>
              </div>
              <b>Catalogue, Map &amp; Trails</b>
              <p>{t ? `Browse ${fmt(t.works)} catalogued works across archival lists, geographic maps, place gazetteers, and wartime corridors.` : "Browse works across archival lists, geographic maps, places, and movement corridors."}</p>
            </a>
            <a className="pv-dir-item" href={REVIEW_PATH}>
              <div className="pv-dir-top">
                <span className="pv-dir-kicker is-warn">02 · Triage</span>
                <span className="pv-dir-arrow" aria-hidden="true">→</span>
              </div>
              <b>Curatorial Review Desk</b>
              <p>Inspect provenance discrepancies, side-by-side photographic correspondences, candidate records, and archival card transcriptions.</p>
            </a>
            <a className="pv-dir-item" href="/provenance/ask">
              <div className="pv-dir-top">
                <span className="pv-dir-kicker">03 · Ask</span>
                <span className="pv-dir-arrow" aria-hidden="true">→</span>
              </div>
              <b>Provenance Inquiry</b>
              <p>Pose research questions in plain language, answered directly from catalogued records with verifiable dossier citations.</p>
            </a>
            <a className="pv-dir-item" href={SOURCES_PATH}>
              <div className="pv-dir-top">
                <span className="pv-dir-kicker">04 · Data</span>
                <span className="pv-dir-arrow" aria-hidden="true">→</span>
              </div>
              <b>Sources, Authorities &amp; Law</b>
              <p>Examine contributing archives, institutional licences, Getty and GND authority records, and restitution frameworks.</p>
            </a>
          </nav>
        </section>

        <div className="pv-home-lower">
          {topSources.length > 0 && (
            <section className="pv-home-coverage">
              <div className="pv-section-head">
                <h2>Archival &amp; museum coverage</h2>
                <a className="pv-section-link" href={SOURCES_PATH}>All {fmt(t?.sources ?? topSources.length)} sources →</a>
              </div>
              <div className="pv-source-bars">
                {topSources.map(s => (
                  <a key={s.kind} className="pv-source-bar-row" href={findUrl({ ...EMPTY_FIND, src: s.kind })}>
                    <span className="pv-source-bar-name">{s.label}</span>
                    <Bar share={s.records / maxSrc} />
                    <span className="pv-source-bar-num">{fmt(s.records)}</span>
                  </a>
                ))}
              </div>
            </section>
          )}

          <footer className="pv-colophon-block">
            <h2>Epistemic standard</h2>
            <p>Verso never fills undocumented gaps, re-dates records, or declares a work looted. Automated discrepancies, structured transcriptions, and cross-source correspondences remain unmerged leads for verification against primary scans or catalogue entries.</p>
            {t?.date && <p className="pv-colophon-meta">Data release · {t.date}</p>}
          </footer>
        </div>
      </div>
    </div>
  </Shell>;
}

export function PlacesPage() {
  const [state, setState] = useState<PlacesState>(() => parsePlaces(location.search));
  useTitle(state.q ? `${state.q} · Places` : "Places");
  const stateRef = useRef(state);
  const go = useCallback((next: Partial<PlacesState>, push = true) => {
    const target = { ...stateRef.current, ...next, page: "page" in next ? next.page ?? 1 : 1 };
    stateRef.current = target;
    if (push) history.pushState(null, "", placesUrl(target)); else history.replaceState(null, "", placesUrl(target));
    setState(target);
  }, []);
  useEffect(() => {
    const sync = () => { stateRef.current = parsePlaces(location.search); setState(stateRef.current); };
    addEventListener("popstate", sync);
    addEventListener(NAV_EVENT, sync);
    return () => { removeEventListener("popstate", sync); removeEventListener(NAV_EVENT, sync); };
  }, []);
  const all = useLoad<FilterAnswer>("places-all", s => works.filter(NONE, { sort: "title", desc: false, offset: 0, limit: 1 }, s));
  const places = all.data?.places;
  const rows = useMemo(() => listPlaces(places || [], state), [places, state]);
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
      <ListHead title="Explore" line={all.error ? "Couldn’t load the places." : !places ? "Loading…" : `${countOf(rows.length, places.length, "place", "places", state.q)} across depots, museums, and towns`}>
        <ExploreSwitch current="places" />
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
  const auths = useLoad<AuthoritiesAnswer>(`place-auth|${id}`, s => works.authorities({ place_id: id }, s));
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
            {auths.data?.items?.map(a => (
              <span key={`${a.scheme}:${a.external_id}`}>
                {" "}
                <a className="pv-tag pv-auth-tag" href={a.canonical_uri} target="_blank" rel="noreferrer" title={a.explanation || a.preferred_label}>
                  {a.scheme.toUpperCase()} {a.external_id} ↗
                </a>
              </span>
            ))}
            <h1 className="pv-file-title">{name}</h1>
            <p className="pv-sub">{[total !== undefined ? `${fmt(total)} ${total === 1 ? "work" : "works"}` : "", flows.data?.note || place?.note || ""].filter(Boolean).join(" · ")}</p>
          </div>
          <a className="pv-btn is-primary" href={findUrl({ ...EMPTY_FIND, at: id })}>Open in Records</a>
          <a className="pv-btn" href={`${MAP_VIEW}&at=${encodeURIComponent(id)}`}>Map</a>
          <a className="pv-btn" href={`${NETWORK_PATH}?hub=${encodeURIComponent(id)}`}>Movement network</a>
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
  const stats = useLoad<KbStatsAnswer>("kb-stats", s => works.kbStats(s));
  const cfg = config.data;
  const t = cfg ? totals(cfg) : null;
  const rows = useMemo(() => cfg ? [...cfg.sources].filter(s => s.records > 0).sort((a, b) => (linkedWorks(b) ? 1 : 0) - (linkedWorks(a) ? 1 : 0) || b.records - a.records) : [], [cfg]);
  return <div className="pv">
    <PvHeader current="sources" />
    <main className="pv-main" id="pv-main">
      <ListHead title="Data & Sources" line={config.error ? "Couldn’t load the sources." : !t ? "Loading…" : `${fmt(t.sources)} contributing sources · ${fmt(t.records)} indexed records · ${fmt(t.works)} linked works${stats.data?.akmon_nodes ? ` · ${fmt(stats.data.akmon_nodes)} graph nodes, ${fmt(stats.data.akmon_edges ?? 0)} edges` : t.date ? ` · release ${t.date}` : ""}`}>
        <DataSwitch current="sources" />
      </ListHead>
      {stats.data && stats.data.record_links_total > 0 && (
        <section className="pv-ledger pv-ledger-flush" aria-label="Knowledge base link structure">
          <div className="pv-ledger-cell">
            <span className="pv-ledger-label">Cross-source linked works</span>
            <strong>{fmt(stats.data.cross_source_works)}</strong>
          </div>
          <div className="pv-ledger-cell">
            <span className="pv-ledger-label">Typed cross-source links</span>
            <strong>{fmt(stats.data.record_links_total)}</strong>
          </div>
          <a className="pv-ledger-cell" href={`${NETWORK_PATH}?mode=actors`}>
            <span className="pv-ledger-label">Actor &amp; ERR claims ↗</span>
            <strong>{fmt(stats.data.event_claims)}</strong>
          </a>
          <a className="pv-ledger-cell" href={FRAMEWORKS_PATH}>
            <span className="pv-ledger-label">Getty / GND authorities ↗</span>
            <strong>{fmt(stats.data.authorities_total)}</strong>
          </a>
        </section>
      )}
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
