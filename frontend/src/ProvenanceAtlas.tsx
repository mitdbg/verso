/**
 * Art provenance in the one Atlas layout (AtlasShell): the same header, panel, map, marks, timeline, filter button, layers,
 * lists and pages as the Ancient world, over the provenance export (services/atlas/works.py, workfilter.py). The only code
 * here is what differs: where the data comes from and which words it uses. The pages are in ProvenanceViews.tsx.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Map as MapLibreMap } from "maplibre-gl";
import { AppHeader, plainClick } from "./AppHeader";
import { AtlasShell, PanelCrumbs, useCompact, useMapCode } from "./AtlasShell";
import type { Focus, Highlight, MapLine, RoadState } from "./AtlasMap";
import { ANCIENT_MARKS } from "./mapMarks";
import { type ActiveFilter, FilterChrome } from "./FilterBar";
import { MapCredits } from "./MapCredits";
import { MapLayersControl, type LayerState } from "./MapLayersControl";
import { SearchBox, type Option, type SearchPick, type SearchSource } from "./SearchBox";
import { TimeStrip, type StripWords } from "./TimeStrip";
import { type Snap, SNAP_HEIGHT } from "./BottomSheet";
import { useSidebar } from "./useSidebar";
import { useLoad } from "./useLoad";
import { HEADER_PHONE } from "./kbs";
import type { AtlasMode } from "./mapMode";
import { ErrorNote, Skeleton } from "./ui";
import { addGeography, setGeography } from "./provenanceGeography";
import { EMPTY_PROV, parseProvHash, parseProvRoute, provGo, provHashString, provUrl, type ProvHash, type ProvRoute, type ProvView } from "./provenanceRoute";
import { DIFFERS_LABELS, HOW_WORDS, KIND_WORDS, PROV_MARKS, differsChoice, differsKeys, holderOption, kindNoun, listCount, recordsLine, sourceOptions, sourceWord, SOURCE_KINDS, STRIP_COLORS, countryName, fitBox, fitGoal, fmt, markedPlaces, oneKind, withFind, worksWord, works,
  type FilterAnswer, type FilterPlace, type LookupAnswer, type WorksQuery } from "./provenanceWorks";
import { pathMarks } from "./WorkPath";
import { X } from "@phosphor-icons/react";
import { PersonPage, PlacesPage, PlaceDetail, PeoplePage, ProvStart, RecordDetail, SearchResults, SourceDetail, SourcesPage, WorkDetail, WorksListPage, rowName, type ProvNav } from "./ProvenanceViews";
import { requestHeadingFocus } from "./focus";
import { ComparePage } from "./find/ComparePage";
import { FindPage } from "./find/FindPage";
import { RecordPage } from "./find/RecordPage";
import { ReviewPage } from "./find/ReviewPage";
import { AskPage } from "./find/AskPage";
import { NetworkPage } from "./find/NetworkPage";
import { fileId } from "./find/recordModel";
import { FIND_PATH } from "./find/findModel";
import { PlacePage as PvPlacePage, PlacesPage as PvPlacesPage, SourcesPage as PvSourcesPage, StartPage as PvStartPage } from "./find/Pages";
import { layoutOf, pageOf, placeId } from "./find/placesModel";

const SECTIONS: [ProvView, string][] = [["places", "Places"], ["works", "Works"], ["sources", "Sources"]];
const NO_FILTER = { period: "", from: "", to: "", fam: "", facet: "", ds: "" };
const stripWords = (width: number): StripWords => ({ noun: ["work", "works"], per: `${width} years`, year: y => String(y), label: (a, b) => `${a}–${b}`, colors: STRIP_COLORS, binYears: width, keepAll: true });

const lookupSource: SearchSource<LookupAnswer> = {
  placeholder: "Search works, artists, owners, places and numbers",
  lookup: (q, signal) => works.lookup(q, signal),
  options: (found, q): Option[] => {
    const out: Option[] = [];
    if (found) {
      found.places.forEach(p => out.push({ key: p.id, group: "Places", label: p.name, meta: [KIND_WORDS[p.kind] || p.kind, countryName(p.country)].filter(Boolean).join(" · "), pick: { kind: "place", id: p.id } }));
      found.works.forEach(w => out.push({ key: w.id, group: "Works", label: w.title || w.id, meta: [rowName(w), w.place].filter(Boolean).join(" · "), pick: { kind: "record", id: w.id } }));
    }
    if (q.trim()) out.push({ key: "search", group: "Everything", label: `Search every record for “${q.trim()}”`, meta: "Titles, names, numbers and text", pick: { kind: "search", q: q.trim() } });
    return out;
  },
};

/**
 * Art provenance is two layouts for now: its own pages (find/: Find, the table of records, Compare, and a record's file) and the map
 * pages below. The address says which; a move between the two layouts is a page load, so each starts from its own address.
 */
/** The address or its history entry was written by the map: a reload, a copied link or Back from another page returns to the map. */
const mapMarked = () => (history.state as { layout?: string } | null)?.layout === "map" || /(^#|&)map=/.test(location.hash);

export function ProvenanceAtlas() {
  // The address as it was when the layout was last chosen. The map layout moves the address itself, without telling this.
  const [at, setAt] = useState(() => ({ path: location.pathname, layout: layoutOf(location.pathname, null, mapMarked()) }));
  useEffect(() => {
    const pop = () => setAt(was => ({ path: location.pathname, layout: layoutOf(location.pathname, was.layout, mapMarked()) }));
    addEventListener("popstate", pop);
    return () => removeEventListener("popstate", pop);
  }, []);
  if (at.layout === "map") return <ProvenanceMap />;
  const page = pageOf(at.path), file = fileId(at.path), place = placeId(at.path);
  return page === "find" ? <FindPage /> : page === "compare" ? <ComparePage /> : page === "file" ? <RecordPage key={file} id={file} /> : page === "review" ? <ReviewPage /> : page === "ask" ? <AskPage /> : page === "network" ? <NetworkPage />
    : page === "places" ? <PvPlacesPage /> : page === "place" ? <PvPlacePage key={place} id={place} /> : page === "sources" ? <PvSourcesPage /> : <PvStartPage />;
}

function ProvenanceMap() {
  const startHash = useMemo(() => parseProvHash(location.hash), []);
  const [route, setRoute] = useState<ProvRoute>(() => parseProvRoute(location.pathname, location.search));
  const routeRef = useRef(route); routeRef.current = route;
  const [overlay, setOverlay] = useState<Omit<ProvHash, "camera">>({ base: startHash.base, types: startHash.types, borders: startHash.borders, relief: startHash.relief });
  const overlayRef = useRef(overlay); overlayRef.current = overlay;
  const camera = useRef(startHash.camera);
  const [hist, setHist] = useState(() => { const i = Number((history.state as { i?: number } | null)?.i) || 0; return { i, max: i }; });
  const histRef = useRef(hist); histRef.current = hist;
  const compact = useCompact();
  const mapCode = useMapCode();
  const AtlasMap = mapCode.Map;
  const sidebar = useSidebar();
  const panel = useRef<HTMLDivElement>(null);
  const [snap, setSnap] = useState<Snap>("half");
  const [roadState, setRoadState] = useState<RoadState>("off");
  const [mapDrawn, setMapDrawn] = useState(false);
  const [mapFailed, setMapFailed] = useState("");
  const [creditsOpen, setCreditsOpen] = useState(false);
  // A page opened from a link with no map in it frames what it shows; a link that holds a map view keeps it, as in the Ancient world.
  const [fit, setFit] = useState(() => !startHash.camera && (route.view === "place" || route.view === "work") ? 1 : 0);
  const opensOnWorks = useRef(route.view !== "place" && route.view !== "work");
  const [restore, setRestore] = useState<{ n: number; camera: NonNullable<ProvHash["camera"]> } | null>(null);
  const [bounds, setBounds] = useState<[number, number, number, number] | null>(null);
  const [tilted, setTilted] = useState(false);
  const mapObj = useRef<MapLibreMap | null>(null);
  const [mapReady, setMapReady] = useState(false);
  /** The route Back or Forward brought with a view from the address: its answer is not framed over that view. */
  const popped = useRef<ProvRoute | null>(null);

  const write = useCallback((next: ProvRoute, push: boolean) => {
    const url = provUrl(next) + provHashString({ ...overlayRef.current, camera: camera.current });
    const h = histRef.current;
    if (push) { history.pushState({ i: h.i + 1, layout: "map" }, "", url); histRef.current = { i: h.i + 1, max: h.i + 1 }; setHist(histRef.current); }
    else history.replaceState({ i: h.i, layout: "map" }, "", url);
  }, []);
  const navigate = useCallback((next: Partial<ProvRoute>, push?: boolean) => {
    const current = routeRef.current, target = provGo(current, next);
    const moved = target.view !== current.view || target.id !== current.id || target.q !== current.q;
    routeRef.current = target;
    write(target, push ?? moved);
    setRoute(target);
    if (moved) { panel.current?.scrollTo({ top: 0 }); requestHeadingFocus(); if (target.view === "place" || target.view === "work" || target.view === "person" || target.view === "search") setFit(f => f + 1); }
  }, [write]);
  const setHash = useCallback((change: Partial<Omit<ProvHash, "camera">>) => {
    const next = { ...overlayRef.current, ...change };
    overlayRef.current = next; setOverlay(next); write(routeRef.current, false);
  }, [write]);
  useEffect(() => {
    const pop = (event: PopStateEvent) => {
      const h = histRef.current, i = Number((event.state as { i?: number } | null)?.i) || 0;
      histRef.current = { i, max: Math.max(h.max, i) }; setHist(histRef.current);
      const next = parseProvRoute(location.pathname, location.search), hash = parseProvHash(location.hash);
      routeRef.current = next; setRoute(next);
      const nextOverlay = { base: hash.base, types: hash.types, borders: hash.borders, relief: hash.relief };
      overlayRef.current = nextOverlay; setOverlay(nextOverlay);
      if (hash.camera) { camera.current = hash.camera; popped.current = next; setRestore(r => ({ n: (r?.n ?? 0) + 1, camera: hash.camera! })); }
    };
    addEventListener("popstate", pop);
    return () => removeEventListener("popstate", pop);
  }, []);
  const cameraTimer = useRef(0);
  const onCamera = useCallback((c: NonNullable<ProvHash["camera"]>) => {
    camera.current = c; clearTimeout(cameraTimer.current);
    cameraTimer.current = window.setTimeout(() => write(routeRef.current, false), 250);
  }, [write]);
  useEffect(() => () => clearTimeout(cameraTimer.current), []);
  const boundsTimer = useRef(0);
  const onBounds = useCallback((b: [number, number, number, number]) => {
    clearTimeout(boundsTimer.current);
    boundsTimer.current = window.setTimeout(() => setBounds(prev => prev && prev.every((x, i) => Math.abs(x - b[i]) < 1e-4) ? prev : b), 300);
  }, []);
  useEffect(() => () => clearTimeout(boundsTimer.current), []);
  useEffect(() => {
    const slash = (event: KeyboardEvent) => {
      const t = event.target as HTMLElement | null;
      if (event.key !== "/" || event.metaKey || event.ctrlKey || event.altKey) return;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
      event.preventDefault();
      document.querySelector<HTMLInputElement>("[data-global-search]")?.focus();
    };
    addEventListener("keydown", slash);
    return () => removeEventListener("keydown", slash);
  }, []);

  const { view, id } = route;
  const config = useLoad("prov-config", s => works.config(s));
  const cfg = config.data;
  // Every kind of record the export holds, from the config: a kind the site was not written for is a filter like the others.
  const allKinds = useMemo(() => cfg?.sources.length ? cfg.sources.map(s => s.kind) : SOURCE_KINDS, [cfg]);
  const types = overlay.types ?? allKinds;
  const allOn = allKinds.every(k => types.includes(k));
  // Layers and the Source filter meet: the map, its counts and the list show the kinds in both.
  const srcFilter = route.src ? route.src.split(",") : null;
  const effectiveSrc = (srcFilter ? srcFilter.filter(k => types.includes(k)) : types);
  const srcParam = allOn && !srcFilter ? "" : effectiveSrc.join(",") || "none";
  const words = view === "person" ? id : view === "search" ? route.q : "";
  const noKinds = srcParam === "none";
  // A named place (route.at) is narrower than a kind of place, so it replaces it. A place's own page names its place itself.
  const named = view === "place" ? "" : route.at;
  const query: WorksQuery = { q: words, from: route.from, to: route.to, how: route.how, src: srcFilter ? route.src : "", kind: named ? "" : route.kind, place: named, held: route.held, differ: route.differ, differs: route.differs, sale: route.sale, loose: route.loose };
  // On a page with a list of works, the list's own box narrows the count above the filters and the map too (withFind).
  const listFind = view === "works" || view === "search" || view === "person" || view === "place" ? route.find : "";
  const narrowed = withFind(query, listFind);
  const mapQuery: WorksQuery = { ...narrowed, src: noKinds ? "" : srcParam };
  const key = JSON.stringify(mapQuery);
  const map = useLoad(noKinds ? null : `prov-map|${key}`, s => works.filter(mapQuery, { sort: "title", desc: false, offset: 0, limit: 1 }, s));
  const answer = map.data ?? map.previous;
  const updating = map.loading && !!map.previous;
  // With one named place chosen, the map draws that place alone, as its own page frames it alone.
  const answerPlaces = answer?.places ?? null;
  const places: FilterPlace[] | null = useMemo(() => noKinds ? [] : markedPlaces(answerPlaces, named), [noKinds, answerPlaces, named]);
  // The places of the current query only, never the last query's while the next loads: what a change of filters frames.
  const freshPlaces = useMemo(() => noKinds ? null : markedPlaces(map.data?.places ?? null, named), [noKinds, map.data, named]);
  const shown = useMemo(() => (places || []).map(p => ({ id: p.id, name: p.name, lat: p.lat, lon: p.lon, precise: true, uncertain: false, attributed: 0, sources: 0, parent: null, total: p.works, counts: p.sources })), [places]);
  const box = useMemo(() => bounds ? bounds.map(v => Math.round(v * 100) / 100) : null, [bounds]);
  const summary = useLoad(mapDrawn && box && !noKinds ? `prov-view|${key}|${box.join(",")}` : null, s => works.view(mapQuery, box, s));
  const strip = summary.data || (summary.loading ? summary.previous : null);

  const work = useLoad(view === "work" ? id : null, s => works.work(id, s));
  const placeInfo = view === "place" ? (places || []).find(p => p.id === id) ?? null : null;
  const [focus, setFocus] = useState<Focus | null>(null);
  useEffect(() => {
    if (view !== "place") { setFocus(null); return; }
    if (placeInfo) setFocus({ id: placeInfo.id, lon: placeInfo.lon, lat: placeInfo.lat, label: placeInfo.name, precision: "precise" });
  }, [view, id, placeInfo]);
  const onPlaceInfo = useCallback((p: { id: string; name: string; lat: number; lon: number }) =>
    setFocus(f => f?.id === p.id ? f : { id: p.id, lon: p.lon, lat: p.lat, label: p.name, precision: "precise" }), []);
  const story = view === "work" ? work.data?.story : null;
  // A work's marks carry the numbers of its path's steps (WorkPath), in ink. No date is written on the map.
  const steps = useMemo(() => view === "work" && work.data ? pathMarks(work.data.stops) : [], [view, work.data]);
  // A mark shows one or two step numbers, or the first with a plus; pointing at it names every step there.
  const highlights = useMemo<Highlight[]>(() => steps.map(m => ({ lat: m.lat, lon: m.lon, name: m.name, label: `${m.steps.length > 1 ? "Steps" : "Step"} ${m.steps.join(", ")}: ${m.name}`, id: m.id, tone: "step", no: m.no })), [steps]);
  const lines = useMemo<MapLine[]>(() => (story?.routes || []).map(r => ({ from: r.from, to: r.to, weight: 20, dotted: !r.solid, arrow: true })), [story]);

  // The opening view frames the works, and so does a name or a search: a general rule for any result, no constant naming a region.
  // A list's map frames the result each time the filters, the search or the list's box change, never when the reader
  // moves the map. The unfiltered whole is not framed (the opening view shows it). A view in the address (a reload,
  // Back or Forward) is kept: the first answer and the answer after Back are taken as framed already.
  const fitWant = view === "works" || view === "search" || view === "person" || view === "places" ? fitGoal(narrowed) : "";
  const fitted = useRef<string | null>(null);
  useEffect(() => {
    const m = mapObj.current;
    if (!m || !freshPlaces) return;
    const first = fitted.current === null;
    if (!first && fitted.current === fitWant) return;
    const before = fitted.current;
    fitted.current = fitWant;
    if (popped.current === route) return;
    const goal = !first ? fitWant : startHash.camera ? "" : fitWant || (opensOnWorks.current ? "open" : "");
    if (!goal || !freshPlaces.length) return;
    // A map with no height yet cannot be framed: the goal is not done, so the next run frames it.
    if (!m.getContainer().clientHeight) { fitted.current = before; return; }
    const [w, s, e, n] = fitBox(freshPlaces);
    const pad = compact ? { top: 96, bottom: Math.round((innerHeight - HEADER_PHONE) * SNAP_HEIGHT[snap]), left: 24, right: 24 } : { top: 40, bottom: 140, left: 60, right: 60 };
    // Never closer than a city: one place alone is shown with its surroundings.
    m.fitBounds([[w, s], [e === w ? e + 0.5 : e, n === s ? n + 0.5 : n]], { padding: pad, maxZoom: goal === "open" ? 7 : 10, duration: goal === "open" ? 0 : 500 });
  }, [freshPlaces, fitWant, route, compact, mapReady]);

  const nav = useMemo<ProvNav>(() => ({
    go: navigate, frame: () => setFit(f => f + 1),
    openPlace: (pid: string) => navigate({ view: "place", id: pid }),
    openWork: (rid: string) => navigate({ view: "work", id: rid }),
    openRecord: (rid: string) => navigate({ view: "record", id: rid }),
    openPerson: (name: string) => navigate({ view: "person", id: name }),
    openSource: (kind: string) => navigate({ view: "source", id: kind }),
  }), [navigate]);

  // On a work's page the highlighted marks are the places of its route: a click on one opens the place, not a work.
  const onMark = (mark: string) => { if (steps.some(m => m.id === mark)) nav.openPlace(mark); else nav.openWork(mark); };

  const pick = (p: SearchPick) => {
    if (p.kind === "place") nav.openPlace(p.id);
    else if (p.kind === "record") { if (p.id.startsWith("person:")) nav.openPerson(p.id.slice(7)); else nav.openWork(p.id); }
    else if (p.kind === "search") navigate({ view: "search", q: p.q, page: "" }, routeRef.current.view !== "search" || routeRef.current.q !== p.q);
  };

  const activeFilters: ActiveFilter<Partial<ProvRoute>>[] = [];
  const mapRouteFilter = { ...NO_FILTER, from: route.from, to: route.to };
  if (route.from || route.to) activeFilters.push({ key: "years", label: route.from && route.to ? `${route.from}–${route.to}` : route.from ? `from ${route.from}` : `until ${route.to}`, clear: { from: "", to: "" } });
  const howLabel = (v: string) => v.split(",").map(x => HOW_WORDS[x] || x).join(" or ");
  if (route.how) activeFilters.push({ key: "how", label: howLabel(route.how), clear: { how: "" } });
  if (route.src) activeFilters.push({ key: "src", label: route.src.split(",").map(x => sourceWord(x, cfg?.sources)).join(" or "), clear: { src: "" } });
  // The places a reader can name: those the answer gives, then the most-held places the service lists. A name two places share says its country.
  const placeNames = useMemo<NameOption[]>(() => {
    const seen = new Set<string>(), rows: { id: string; name: string; country: string }[] = [];
    for (const p of [...(answer?.places || []), ...(answer?.selected ? [{ ...answer.selected, country: "" }] : []), ...(cfg?.top_places || []).map(p => ({ ...p, country: "" }))]) {
      if (!seen.has(p.id)) { seen.add(p.id); rows.push({ id: p.id, name: p.name, country: p.country }); }
    }
    const times = new Map<string, number>();
    rows.forEach(r => times.set(r.name.toLowerCase(), (times.get(r.name.toLowerCase()) ?? 0) + 1));
    return rows.map(r => ({ id: r.id, name: r.name, value: (times.get(r.name.toLowerCase()) ?? 0) > 1 && r.country ? `${r.name}, ${countryName(r.country)}` : r.name }))
      .sort((a, b) => a.value.localeCompare(b.value));
  }, [answer?.places, answer?.selected, cfg?.top_places]);
  const holderNames = useMemo<NameOption[]>(() => (answer?.holders || []).map(h => ({ id: h.id, name: h.name, value: holderOption(h) })), [answer?.holders]);
  const nameOf = (pid: string, options: NameOption[]) => !pid ? "" : options.find(o => o.id === pid)?.name ?? placeNames.find(o => o.id === pid)?.name ?? pid;
  const selected = answer?.selected;
  const atName = named ? (selected && selected.id === named ? selected.name : nameOf(named, placeNames)) : "";
  // The holder's name from the service, which names it whatever the other filters leave; never its id.
  const heldName = answer?.held && [answer.held.id, answer.held.name].includes(route.held) ? answer.held.name : nameOf(route.held, holderNames);
  // A holder named in the address by its name is kept there by its id.
  const heldId = map.data?.held?.id;
  useEffect(() => { if (heldId && route.held && heldId !== route.held) navigate({ held: heldId }, false); }, [heldId, route.held, navigate]);
  if (named) activeFilters.push({ key: "at", label: `Placed at ${atName}`, clear: { at: "" } });
  else if (route.kind) activeFilters.push({ key: "kind", label: route.kind.split(",").map(x => KIND_WORDS[x] || x).join(" or "), clear: { kind: "" } });
  if (route.held) activeFilters.push({ key: "held", label: `Held now by ${heldName}`, clear: { held: "" } });
  if (route.sale) activeFilters.push({ key: "sale", label: `Lots of the sale ${route.sale.replace(/^sale:/, "")}`, clear: { sale: "" } });
  if (route.loose) activeFilters.push({ key: "loose", label: "Records joined to no work", clear: { loose: "" } });
  if (route.differs) activeFilters.push({ key: "differs", label: `Records differ ${(DIFFERS_LABELS[route.differs] || "on one check").replace(/^On/, "on")}`, clear: { differs: "", differ: "" } });
  else if (route.differ) activeFilters.push({ key: "differ", label: "Records differ", clear: { differ: "" } });
  const filterBar = <ProvFilter heldWorks={answer?.held?.works} byRule={answer?.by_rule} places={placeNames} holders={holderNames} atName={atName} heldName={heldName} compact={compact} matched={answer?.works_only} find={listFind} ownCount={view === "search"} loose={answer ? recordsLine(answer.records_by_kind, answer.loose_records, cfg?.sources) : undefined} sources={sourceOptions(cfg?.sources)} undated={answer?.no_year} overtaken={answer?.overtaken} onPlace={view === "place"} route={route} facets={answer?.facets} kinds={cfg?.kinds || []} active={activeFilters} navigate={navigate} first={cfg?.first_year ?? 1900} now={cfg?.now ?? new Date().getFullYear()} />;
  const onPlaceFilter = (next: Partial<ProvRoute>) => navigate(next, false);

  let content;
  if (config.error && !cfg) content = <ErrorNote what="Art provenance" error={config.error} onRetry={config.retry} />;
  else if (!cfg) content = <Skeleton rows={8} label="Loading" />;
  else switch (view) {
    case "start": content = <ProvStart cfg={cfg} nav={nav} />; break;
    case "places": content = <PlacesPage places={places} bounds={bounds} route={route} nav={nav} inViewWorks={route.all ? answer?.located ?? null : strip?.works ?? null} />; break;
    case "works": content = <WorksListPage query={{ ...query, src: mapQuery.src }} route={route} nav={nav} cfg={cfg} />; break;
    case "place": content = <PlaceDetail key={id} id={id} info={placeInfo} route={route} query={{ ...query, src: mapQuery.src }} cfg={cfg} nav={nav} filterBar={filterBar} onInfo={onPlaceInfo} />; break;
    case "work": content = <WorkDetail key={id} load={work} nav={nav} />; break;
    case "record": content = <RecordDetail key={id} id={id} nav={nav} cfg={cfg} />; break;
    case "people": content = <PeoplePage route={route} nav={nav} />; break;
    case "person": content = <PersonPage key={id} name={id} query={{ ...query, src: mapQuery.src }} route={route} nav={nav} answer={answer} cfg={cfg} />; break;
    case "sources": content = <SourcesPage cfg={cfg} nav={nav} />; break;
    case "source": content = <SourceDetail key={id} kind={id} route={route} nav={nav} cfg={cfg} />; break;
    case "search": content = <SearchResults query={{ ...query, src: mapQuery.src }} route={route} nav={nav} answer={answer} sources={cfg.sources} />; break;
  }

  const section: [ProvView, string] | null = view === "place" ? ["places", "Places"] : view === "work" || view === "record" ? ["works", "Works"] : view === "person" ? ["people", "People"] : view === "source" ? ["sources", "Sources"] : null;
  const title = view === "place" ? placeInfo?.name || id : view === "work" ? work.data?.summary?.title || work.data?.records[0]?.title || "Work" : view === "record" ? "Record" : view === "person" ? id
    : view === "source" ? sourceWord(id, cfg?.sources) : view === "search" ? (route.q ? `Search: ${route.q}` : "Search") : SECTIONS.find(([v]) => v === view)?.[1];
  useEffect(() => { document.title = title ? `${title} · Verso` : "Verso · Art Provenance"; }, [title]);
  const crumb = view === "start" ? null : view in { places: 1, works: 1, people: 1, sources: 1 } ? SECTIONS.find(([v]) => v === view)?.[1] : title;
  const hasFilter = view === "places" || view === "works" || view === "person" || view === "search";
  const link = () => location.origin + provUrl(routeRef.current) + provHashString({ ...overlayRef.current, camera: camera.current });
  const trail = <>
    {!section && <li><a href="/provenance" onClick={e => { e.preventDefault(); navigate({ ...EMPTY_PROV }); }}>Start</a></li>}
    {section && <li><a href={`/provenance/${section[0]}`} onClick={e => { e.preventDefault(); navigate({ view: section[0] }); }}>{section[1]}</a></li>}
    {crumb && <li><span aria-current="page" title={crumb}>{crumb}</span></li>}
  </>;
  const panelBody = <>
    <PanelCrumbs start={view === "start"} onBack={() => history.back()} backDisabled={hist.i === 0} trail={trail} link={link} onHide={compact ? undefined : () => sidebar.setMode("hidden")} />
    {!compact && hasFilter && filterBar}
    <div className="at-panel" ref={panel} id="at-panel" tabIndex={-1}>{compact && hasFilter && filterBar}{content}</div>
  </>;

  const layers: LayerState = { mode: overlay.base as AtlasMode, roads: false, relief: overlay.relief, labels: false, culture: false, hoards: false };
  const sheetHeight = SNAP_HEIGHT[snap];
  // What a work page is of: a work, or a record of a kind that forms no work (an auction sale, a lot), by its own noun.
  const thing = view === "work" && work.data?.is_work === false && work.data.kind_label ? kindNoun(work.data.kind_label) : "work";
  const padding = compact ? { top: 96, bottom: Math.round((innerHeight - HEADER_PHONE) * sheetHeight), left: 0, right: 0 } : { top: 0, bottom: 120, left: 0, right: 0 };
  const status = mapFailed ? <div className="at-map-status is-error" role="alert">This browser could not draw the map ({mapFailed}). The lists and pages work without it.</div>
    : mapCode.error ? <div className="at-map-status is-error" role="alert">The map could not be loaded. <button type="button" className="at-button at-button-quiet at-button-small" onClick={mapCode.retry}>Try again</button></div>
    : map.error ? <div className="at-map-status is-error" role="alert">The places could not be loaded: {map.error} <button type="button" className="at-button at-button-quiet at-button-small" onClick={map.retry}>Try again</button></div>
    : !mapDrawn ? <div className="at-map-status" role="status"><span className="at-spinner" aria-hidden="true" />Loading the map</div>
    : !places ? <div className="at-map-status" role="status"><span className="at-spinner" aria-hidden="true" />Loading places</div>
    : updating ? <div className="at-map-status" role="status"><span className="at-spinner" aria-hidden="true" />Updating places</div>
    : view === "work" && work.data && !steps.length ? <div className="at-map-status is-note" role="status">The records give this {thing} no place on the map.</div>
    // A result with no place leaves the map where it is and says so, rather than framing an empty region.
    : (view === "works" || view === "search" || view === "person" || view === "places") && map.data && !map.data.places.length ? <div className="at-map-status is-note" role="status">None of these records has a place on the map.</div>
    // What a mark means, always on the map: a count of works a record places there, or the steps of the open work's path.
    : <p className="at-map-caption">{view === "work" ? (compact ? `This ${thing}’s places, numbered as its steps. “+” means more steps there.` : `The places this ${thing}’s records name. A number is a step of its path; “+” means more steps at that place.`)
      : `${compact ? "A mark counts works the records place there" : "A mark counts the works the records place there"}${route.from && route.to ? `, ${route.from}–${route.to}` : route.from ? `, from ${route.from}` : route.to ? `, until ${route.to}` : ", in any year"}.`}</p>;
  const onMap = useCallback((m: MapLibreMap) => { mapObj.current = m; addGeography(m, overlayRef.current.borders); setMapReady(true); return () => { mapObj.current = null; setMapReady(false); }; }, []);
  useEffect(() => { if (mapObj.current) setGeography(mapObj.current, overlay.borders); }, [overlay.borders, mapDrawn]);

  return <AtlasShell compact={compact} sidebar={sidebar} snap={snap} onSnap={setSnap} panelRef={panel}
    header={<AppHeader onHome={() => navigate({ ...EMPTY_PROV })} search={<SearchBox<LookupAnswer> initial={view === "search" ? route.q : ""} onPick={pick} compact={compact} source={lookupSource} />}
      sections={<nav className="at-sections" aria-label="Art provenance">
        <a href={FIND_PATH}>Records</a>
        {SECTIONS.map(([name, label]) => <a key={name} href={`/provenance/${name}`} aria-current={view === name || section?.[0] === name ? "page" : undefined}
          onClick={event => { if (!plainClick(event)) return; event.preventDefault(); navigate({ view: name }); }}>{label}</a>)}
      </nav>} />}
    panelBody={panelBody}
    stage={AtlasMap && <AtlasMap places={shown} culture={false} marks={PROV_MARKS as typeof ANCIENT_MARKS} focus={view === "place" && focus?.id === id ? focus : null} highlights={highlights} lines={lines} coinLayer={null} dim={view === "work" && highlights.length > 0} hideRest
      mode={layers.mode} roads={false} roadsAttempt={0} relief={layers.relief} regionLabels={false} filter={NO_FILTER} onSelect={nav.openPlace} onRecord={onMark} onRoadState={setRoadState}
      compact={compact} updating={updating} fitKey={fit || null} padding={padding} initialCamera={startHash.camera} restore={restore} onCamera={onCamera}
      onView={v => { onBounds(v.bounds); setTilted(v.pitch > 5); }} onDrawn={() => setMapDrawn(true)} onFailed={setMapFailed} singleRecords={false} onMap={onMap} fitRoom={0.82} />}
    status={status}
    top={<MapLayersControl<string> layers={layers} onChange={next => setHash({ ...(next.mode ? { base: next.mode } : {}), ...(next.relief !== undefined ? { relief: next.relief } : {}) })} roadState={roadState} onRetryRoads={() => {}} compact={compact} tilted={tilted}
      types={[]} held={[]} onTypes={() => {}} inView={null}
      overlays={<label className="at-switch"><input type="checkbox" checked={overlay.borders} onChange={e => setHash({ borders: e.target.checked })} /><span>Countries and borders</span></label>}
      howTo={<><p>A mark is a place a record names for a work: a depot or collecting point written on a card, the museum that holds the work now, an owner’s or dealer’s town or the city of a sale read from an ownership text, or the place a collecting point sent it. It is not always where the work was.</p>
        <p>A ring is many places, drawn as one until you zoom in. A dot is one place, sized by works. A number is how many works. With years chosen, a work counts at a place if the records put it there in any of those years.</p>
        <p>The years behind the bars and the year filter are read from the records’ fields and, by pattern, from their sentences, and some are wrong. So no list or page prints them as a work’s dates: read the record’s words.</p>
        <p>On a work’s page the map shows only that work: black marks numbered as the steps of its path.</p></>} />}
    foot={<>
      <div className="at-map-foot-row"><span />
        <div className={`at-credits at-credits2${creditsOpen ? " is-open" : ""}`}>
          {creditsOpen && <div className="at-credits-body" id="at-map-credits"><MapCredits mode={layers.mode} roadsReady={false} relief={layers.relief} /></div>}
          <button type="button" className="at-credits-toggle" aria-expanded={creditsOpen} aria-controls="at-map-credits" onClick={() => setCreditsOpen(o => !o)}
            aria-label={creditsOpen ? "Hide the map credits" : "Show the map credits"}>{creditsOpen ? "Hide credits" : "© Map data"}</button>
        </div>
      </div>
      {/* A work's page shows that work alone: the bars count every work in view, so they are left out there. */}
      {view === "work" ? null : !cfg ? <div className="at-strip at-strip-placeholder" aria-hidden="true" />
        : <TimeStrip loading={summary.loading} types={effectiveSrc} words={stripWords(strip?.timeline.width ?? 25)} error={summary.error && !summary.loading ? summary.retry : undefined}
          timeline={strip ? oneKind(strip.timeline) as never : null} periods={[]} allPeriods={[]} caption={compact ? undefined : `Works the records place in this map view, per ${strip?.timeline.width ?? 25} years`} filter={mapRouteFilter} compact={compact}
          onChange={next => onPlaceFilter({ from: next.from ?? route.from, to: next.to ?? route.to })} />}
    </>} />;
}

/** What "Placed at" offers, in the words a reader would use for a kind of place. */
const PLACED_AT: Record<string, string> = { collecting: "A collecting point", depot: "A wartime depot", museum: "A museum", site: "A site", town: "A town or city" };

/** A place a reader can name in a filter: its id, its name, and the words the list of suggestions shows (what a pick writes in the box). */
interface NameOption { id: string; name: string; value: string }

/** A box to name one place, with the places it knows as suggestions. A name that matches exactly one of them, in any case, chooses
 * it; an empty box clears the choice. Words that match nothing change nothing, and leaving the box puts back the chosen name. */
function NameInput({ label, chosen, value, options, placeholder, onPick, className, free = false }: { /** Enter may send any words (a holder's name). */ free?: boolean; label: string; /** The chosen place's id, and its name. */ chosen: string; value: string; options: NameOption[]; placeholder: string; onPick: (id: string) => void; className?: string }) {
  const [text, setText] = useState(value);
  useEffect(() => { setText(value); }, [value]);
  const list = `at-names-${label.toLowerCase().replace(/[^a-z]+/g, "-")}`;
  const change = (next: string) => {
    setText(next);
    const said = next.trim().toLowerCase();
    if (!said) { if (chosen) onPick(""); return; }
    const found = options.filter(o => o.value.toLowerCase() === said || o.name.toLowerCase() === said);
    const ids = [...new Set(found.map(o => o.id))];
    // A pick shows the name alone, never the count beside it in the suggestions.
    if (ids.length === 1) { setText(found[0].name); if (ids[0] !== chosen) onPick(ids[0]); }
  };
  // With `free`, Enter sends words no suggestion matches as they are: the service finds a holder by its name in any case.
  const send = () => { const said = text.trim(); if (free && said && !options.some(o => o.name.toLowerCase() === said.toLowerCase())) onPick(said); };
  return <>
    <input type="text" aria-label={label} value={text} className={className} placeholder={placeholder} list={list} autoComplete="off" spellCheck={false}
      onChange={e => change(e.target.value)} onBlur={() => setText(value)} onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); send(); } }} />
    <datalist id={list}>{options.map(o => <option key={o.id} value={o.value} />)}</datalist>
  </>;
}

/** Art provenance's filters. On a laptop they sit on the panel; on a phone they are the Ancient world's Filter button with these fields. */
function ProvFilter({ heldWorks, byRule, route, facets, kinds, active, navigate, first, now, compact, matched, find, ownCount, loose, sources, undated, overtaken, onPlace, places, holders, atName, heldName }: { /** The works a record says the chosen holder holds now, with no other filter. */ heldWorks?: number; /** With years chosen: works in the result only by the year rule. */ byRule?: number; /** The kinds of record the filter offers, [kind, words], from the export. */ sources: [string, string][]; /** The words in the list's own box, which the count includes. */ find: string; /** The page says the count itself (search): the filters leave it out. */ ownCount: boolean; /** The places a reader can name, and the holders with the works each holds now. */ places: NameOption[]; holders: NameOption[]; /** The names of the chosen place and holder. */ atName: string; heldName: string; compact: boolean; /** With years chosen: works that came and left within one year, counted at their next place. */ overtaken?: number; /** With years chosen: works placed with no date, left out of the result. */ undated?: number; /** Works the filters leave. */ matched?: number; /** Records the filters leave that belong to no work, said by kind ("295,166 auction lots"): listed, never counted as works. */ loose?: string[]; /** On a place's page: the place is chosen, and the page gives its own count. */ onPlace: boolean; route: ProvRoute; facets?: FilterAnswer["facets"]; kinds: string[];
  active: ActiveFilter<Partial<ProvRoute>>[]; navigate: (next: Partial<ProvRoute>, push?: boolean) => void; first: number; now: number }) {
  const [from, setFrom] = useState(route.from);
  const [to, setTo] = useState(route.to);
  const [problem, setProblem] = useState("");
  useEffect(() => { setFrom(route.from); setTo(route.to); setProblem(""); }, [route.from, route.to]);
  const apply = () => {
    const ok = (v: string) => v === "" || (/^\d{4}$/.test(v) && Number(v) >= first && Number(v) <= now);
    if (!ok(from) || !ok(to)) { setProblem(`Write years between ${first} and ${now}.`); return; }
    if (from && to && Number(from) > Number(to)) { setProblem("The first year is after the last year."); return; }
    setProblem("");
    if (from !== route.from || to !== route.to) navigate({ from, to }, false);
  };
  const n = (m: Record<string, number> | undefined, k: string) => m ? ` · ${fmt(m[k] ?? 0)}` : "";
  const field = (label: string, value: string, onChange: (v: string) => void, options: [string, string][], any = "Any", disabled = false) => <label className="at-filter2-field"><span>{label}</span>
    <select value={value} disabled={disabled} onChange={e => onChange(e.target.value)}><option value="">{any}</option>{options.map(([v, t]) => <option key={v} value={v}>{t}</option>)}</select></label>;
  const clearAll = () => navigate({ from: "", to: "", how: "", src: "", kind: "", at: "", held: "", differ: "", differs: "", sale: "", loose: "" }, false);
  // Naming a place replaces a kind of place; naming a holder keeps every other filter.
  const named = onPlace ? "" : route.at;
  const pickPlace = (at: string) => navigate(at ? { at, kind: "" } : { at: "" }, false);
  const pickHolder = (held: string) => navigate({ held }, false);
  // On a laptop the filters are on the panel, in plain words, with the count they leave: nothing to open, nothing to guess.
  if (!compact) {
    const pick = (label: string, value: string, onChange: (v: string) => void, options: [string, string][], any: string) => <label className="at-pfilter-field"><span>{label}</span>
      <select value={value} className={value ? "is-set" : undefined} onChange={e => onChange(e.target.value)}><option value="">{any}</option>{options.map(([v, t]) => <option key={v} value={v}>{t}</option>)}</select></label>;
    // A count beside a choice is what choosing it would leave. Once a choice is made in that list, or on a place's page
    // (whose own count the list cannot give), the counts would be of something else, so none is shown.
    const count = (chosen: string, m: Record<string, number> | undefined, k: string) => chosen || onPlace ? "" : n(m, k);
    // A server with no checked differences gives none to count: no number, rather than a zero.
    const differCounts = facets?.differs && Object.keys(facets.differs).length ? facets.differs : undefined;
    return <div className="at-pfilter" role="region" aria-label="Filters">
      <div className="at-pfilter-fields">
        {!onPlace && <div className="at-pfilter-field" role="group" aria-labelledby="at-pfilter-placed">
          <span id="at-pfilter-placed">Placed at</span>
          <select aria-label="Kind of place" value={named ? "" : route.kind} disabled={!!named} className={route.kind && !named ? "is-set" : undefined} onChange={e => navigate({ kind: e.target.value }, false)}>
            <option value="">Any place</option>{kinds.map(k => <option key={k} value={k}>{`${PLACED_AT[k] || KIND_WORDS[k] || k}${count(route.kind, facets?.kind, k)}`}</option>)}</select>
          <NameInput label="Named place" chosen={named} value={atName} options={places} placeholder="or name a place" onPick={pickPlace} className={named ? "is-set" : undefined} />
        </div>}
        <label className="at-pfilter-field"><span>Held now by</span>
          <NameInput free label="Held now by" chosen={route.held} value={heldName} options={holders} placeholder="a museum or collection" onPick={pickHolder} className={route.held ? "is-set" : undefined} /></label>
        {pick("With a record from", route.src, src => navigate({ src }, false), sources.map(([k, word]) => [k, `${word}${count(route.src, facets?.source, k)}`] as [string, string]), "Any kind of record")}
        {pick("Where two records differ", differsChoice(route), choice => navigate(differsKeys(choice), false),
          [["any", "On anything"] as [string, string], ...Object.entries(DIFFERS_LABELS)].map(([k, label]) => [k, `${label}${count(differsChoice(route), differCounts, k)}`] as [string, string]), "Any work")}
        <form className="at-pfilter-field" onSubmit={e => { e.preventDefault(); apply(); }}>
          <span>In the years</span>
          <span className="at-pfilter-years" role="group">
            <input aria-label="From year" value={from} className={from ? "is-set" : undefined} onChange={e => setFrom(e.target.value)} onBlur={apply} placeholder="any" inputMode="numeric" />
            <span aria-hidden="true">to</span>
            <input aria-label="To year" value={to} className={to ? "is-set" : undefined} onChange={e => setTo(e.target.value)} onBlur={apply} placeholder="any" inputMode="numeric" />
            <button type="submit" className="at-sr">Apply the years</button>
          </span>
        </form>
      </div>
      {problem && <p className="at-filter-problem" role="alert">{problem}</p>}
      {(route.from || route.to) && <p className="at-pfilter-note">A work’s years are read from its records by pattern, and some are wrong. Read the record before relying on one.</p>}
      {!onPlace && (route.from || route.to) && byRule ? <p className="at-pfilter-note">{fmt(byRule)} of these {byRule === 1 ? "is" : "are"} counted in these years by rule, not by a date on the record.</p> : null}
      {!onPlace && route.held && matched === 0 && !loose?.length && heldWorks && active.length > 1 ? <p className="at-pfilter-note">
        None of the {worksWord(heldWorks)} held now by {heldName} matches {active.filter(a => a.key !== "held").map(a => `“${a.label}”`).join(" and ")}; loosen {active.length > 2 ? "those filters" : "that filter"} to see them.</p> : null}
      {!onPlace && (route.from || route.to) && undated ? <p className="at-pfilter-note"><button type="button" className="at-link" onClick={() => navigate({ from: "", to: "", how: "undated" }, false)}>{worksWord(undated)}</button> {undated === 1 ? "is" : "are"} placed {onPlace ? "here" : "at these places"} by a record that gives no date. No choice of years can include them.</p> : null}
      {!onPlace && (route.from || route.to) && overtaken ? <p className="at-pfilter-note"><button type="button" className="at-link" onClick={() => navigate({ from: "", to: "", how: "overtaken" }, false)}>{worksWord(overtaken)}</button> {overtaken === 1 ? "has" : "have"} a dated record {onPlace ? "here" : "at one of these places"}, but the year rule counts those years at another place of the same work, or at none, so these years leave {overtaken === 1 ? "it" : "them"} out.</p> : null}
      <p className="at-pfilter-sum" role="status">
        {/* The count is the list's: its works and its other records by kind, in words that add up to the pager. The search page says it itself. */}
        {onPlace || ownCount ? null
          : matched === undefined ? "Counting…" : <><strong>{listCount(matched, loose || [])}</strong>{active.length ? " match the filters" : ""}{find ? `${active.length ? " and" : " match"} “${find}”` : ""}</>}
        {route.how && <button type="button" className="at-filter2-chip" onClick={() => navigate({ how: "" }, false)} aria-label="Remove filter: how the place is known" title="Remove this filter">{route.how.split(",").map(x => HOW_WORDS[x] || x).join(" or ")}<X size={11} aria-hidden="true" /></button>}
        {active.length > 0 && <button type="button" className="at-link" onClick={clearAll}>Clear the filters</button>}
      </p>
    </div>;
  }
  return <FilterChrome active={active} onRemove={a => navigate(a.clear, false)} onClearAll={clearAll}
    fields={<>
      <form className="at-filter2-field" onSubmit={e => { e.preventDefault(); apply(); }}>
        <span>Years</span>
        <span className="at-filter2-years" role="group">
          <input aria-label="From year" value={from} onChange={e => setFrom(e.target.value)} onBlur={apply} placeholder={String(first)} inputMode="numeric" />
          <span aria-hidden="true">–</span>
          <input aria-label="To year" value={to} onChange={e => setTo(e.target.value)} onBlur={apply} placeholder={String(now)} inputMode="numeric" />
          <button type="submit" className="at-button at-button-small">Apply</button>
        </span>
      </form>
      {problem && <p className="at-filter-problem" role="alert">{problem}</p>}
      {field("How the location is known", route.how, how => navigate({ how }, false), [
        ["dated,museum", "Dated, or held by a museum"],
        ...Object.entries(HOW_WORDS).map(([k, w]) => [k, `${w}${n(facets?.how, k)}`] as [string, string])])}
      {field("Source", route.src, src => navigate({ src }, false), sources.map(([k, word]) => [k, `${word}${n(facets?.source, k)}`] as [string, string]), "All")}
      {field("Kind of place", named ? "" : route.kind, kind => navigate({ kind }, false), kinds.map(k => [k, `${KIND_WORDS[k] || k}${n(facets?.kind, k)}`] as [string, string]), "Any", !!named)}
      {!onPlace && <label className="at-filter2-field"><span>Placed at</span>
        <NameInput label="Named place" chosen={named} value={atName} options={places} placeholder="or name a place" onPick={pickPlace} /></label>}
      <label className="at-filter2-field"><span>Held now by</span>
        <NameInput free label="Held now by" chosen={route.held} value={heldName} options={holders} placeholder="a museum or collection" onPick={pickHolder} /></label>
      <p className="at-filter2-hint">Or drag across the timeline under the map.</p>
    </>} />;
}

export { worksWord };
