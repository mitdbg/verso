/**
 * Records: Art provenance as a table. One list of records under one count, narrowed by the header's search box, by tabs
 * for the kind of record and by filters shown as buttons above the table; each row says in the record's own words why
 * it is there; the row in hand is previewed beside the list. It is built from the pieces every list page shares
 * (parts.tsx) and asks the same service the map pages ask (provenanceWorks), so the numbers agree.
 */
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { useLoad } from "../useLoad";
import { csvHref, DIFFERS_LABELS, KIND_WORDS, countryName, fmt, works, type FilterAnswer, type FilterWork, type ProvConfig, type WorkAnswer } from "../provenanceWorks";
import { changed, countDetail, EMPTY_FIND, filtersSet, findQuery, findUrl, grouped, headline, kindTabs, marked, checkName, PLACE_TYPES, nameOf, PAGE_SIZE, parseFind, recordsOf, sortOf, whyOf, type FindState, type Sort, refWord } from "./findModel";
import { COMPARE_MAX, compareProblem, compareUrl, readSelection, toggled, writeSelection } from "./compareModel";
import { marksOf, share, type MapMark } from "./mapModel";
import { typeOne } from "./placesModel";
import { Choice, Empty, ExploreSwitch, FilterButton, Filters, FilterToggle, Foot, ListHead, NamedChoices, Problem, SortHead, Tabs } from "./parts";
import { PvHeader, RECORDS_HINT } from "./PvHeader";
import { fileUrl, identLabel } from "./recordModel";
import { NAV_EVENT, navigateTo } from "./router";
import { pinToCase, removeFromCase, useCaseStore } from "./caseStore";
import { TimelineReplay } from "./TimelineReplay";
import "./find.css";

const DENSITY_KEY = "atlas-find-density";
type Density = "gallery" | "comfortable" | "compact";
const readDensity = (): Density => {
  try {
    const v = localStorage.getItem(DENSITY_KEY);
    return v === "compact" || v === "gallery" || v === "comfortable" ? v : "comfortable";
  } catch {
    return "comfortable";
  }
};
const imageUrl = (file: string) => `/api/atlas/provenance/images/${encodeURIComponent(file)}`;
const prefetchedWorks = new Set<string>();
function prefetchWork(id: string): void {
  if (!id || prefetchedWorks.has(id) || prefetchedWorks.size > 120) return;
  prefetchedWorks.add(id);
  const path = `/api/atlas/provenance/works/work/${id.split("/").map(encodeURIComponent).join("/")}`;
  void fetch(path, { headers: { Accept: "application/json" }, priority: "low" } as RequestInit).catch(() => undefined);
}
// The map and its library load only when the map view is opened.
const FindMap = lazy(() => import("./FindMap"));

const Picture = ({ label }: { label: string }) => <svg role="img" aria-label={label} width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4"><rect x="2" y="3" width="12" height="10" rx="1.5" /><path d="M2 11l4-4 3 3 2-2 3 3" /></svg>;

function YearsForm({ state, first, now, onApply }: { state: FindState; first: number; now: number; onApply: (from: string, to: string) => void }) {
  const [from, setFrom] = useState(state.from);
  const [to, setTo] = useState(state.to);
  const [problem, setProblem] = useState("");
  const apply = () => {
    const ok = (v: string) => v === "" || (/^\d{4}$/.test(v) && Number(v) >= first && Number(v) <= now);
    if (!ok(from) || !ok(to)) { setProblem(`Enter years from ${first} to ${now}.`); return; }
    if (from && to && Number(from) > Number(to)) { setProblem("From is after To."); return; }
    onApply(from, to);
  };
  return <form className="pv-years" onSubmit={e => { e.preventDefault(); apply(); }}>
    <label>From<input value={from} onChange={e => setFrom(e.target.value)} inputMode="numeric" placeholder="any" /></label>
    <label>To<input value={to} onChange={e => setTo(e.target.value)} inputMode="numeric" placeholder="any" /></label>
    <button type="submit" className="pv-btn is-primary">Apply</button>
    {problem && <p className="pv-problem" role="alert">{problem}</p>}
    <p className="pv-menu-none">Dates are extracted from record text and can be wrong.</p>
  </form>;
}

/** A record's own words, with the words a search matched marked. */
const Words = ({ text }: { text: string }) => <>“{marked(text).map((p, i) => p.hit ? <mark key={i}>{p.text}</mark> : <span key={i}>{p.text}</span>)}”</>;

/** The record in hand, beside the list: what it is, its numbers, and the other records that state them. */
function Preview({ id, onClose }: { id: string; onClose: () => void }) {
  const load = useLoad<WorkAnswer>(`find-preview|${id}`, s => works.work(id, s));
  const { items: caseItems } = useCaseStore();
  const w = load.data;
  const first = w?.file.records[0];
  const pinned = w ? caseItems.some(i => i.key === w.id || i.ids.includes(w.id)) : false;
  const title = w?.summary?.title || first?.title || "Untitled";
  return <aside className="pv-preview pv-preview-over" aria-label="Preview">
    <div className="pv-preview-top">
      <span className="pv-tag">{w ? w.kind_label || first?.kind_label || "Record" : "Record"}</span>
      <button type="button" className="pv-x" aria-label="Close preview" onClick={onClose}>×</button>
    </div>
    {load.error ? <p className="pv-problem" role="alert">Couldn’t load this record. <button type="button" className="pv-link" onClick={load.retry}>Retry</button></p>
      : !w ? <div className="pv-skel-block" aria-busy="true" aria-label="Loading"><i style={{ width: "70%" }} /><i style={{ width: "50%" }} /><i style={{ width: "90%" }} /><i style={{ width: "60%" }} /></div>
      : <>
        <h2 className="pv-preview-title">{title}</h2>
        <p className="pv-meta">{[first?.ref, first?.label].filter(Boolean).join(" · ")}</p>
        <p className="pv-preview-actions" style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
          <a className="pv-btn is-primary" href={fileUrl(w.id)}>Open dossier</a>
          <button
            type="button"
            className={`pv-btn${pinned ? " is-pinned" : ""}`}
            onClick={() => pinned ? void removeFromCase(w.id) : void pinToCase({ id: w.id, title, artist: w.summary?.artist || "", kind: w.kind_label || first?.kind_label || "" })}
          >
            {pinned ? "Pinned ✓" : "Pin to Case"}
          </button>
        </p>
        {w.picture && <figure className="pv-preview-picture"><img src={imageUrl(w.picture.file)} alt={w.picture.title} /><figcaption>{w.picture.caption}</figcaption></figure>}
        {w.file.identification.length > 0 && <dl className="pv-kv">
          {w.file.identification.map(row => <div key={row.key}><dt>{identLabel(row)}</dt><dd>{row.values.map((v, i) => <span key={i}>{v.parts.join(" · ")}{row.values.length > 1 && <small> ({v.from.join(", ")})</small>}</span>)}</dd></div>)}
        </dl>}
        {w.file.numbers.stated.length > 0 && <>
          <h3 className="pv-h3">Identifiers</h3>
          <dl className="pv-kv">{w.file.numbers.stated.map(n => <div key={n.kind + n.norm}><dt>{n.label}</dt><dd>{n.value}</dd></div>)}</dl>
        </>}
        {w.file.records.length > 1 && <>
          <h3 className="pv-h3">Sources</h3>
          <ul className="pv-list">{w.file.records.map(r => <li key={r.id}><span>{r.kind_label}</span><small>{r.ref}</small></li>)}</ul>
        </>}
        {w.file.numbers.others.total > 0 && <>
          <h3 className="pv-h3">Related records</h3>
          <ul className="pv-list">{w.file.numbers.others.items.slice(0, 5).map(o => <li key={o.id}><a href={fileUrl(o.id)}>{o.title || o.id}</a><small>{o.label}</small></li>)}</ul>
          {w.file.numbers.others.total > 5 && <p className="pv-meta">+{fmt(w.file.numbers.others.total - 5)} more</p>}
        </>}
        {w.differences.length > 0 && <p className="pv-flag"><b>{w.differences.length === 1 ? "1 discrepancy" : `${fmt(w.differences.length)} discrepancies`}</b> {w.differences.map(d => d.name).join(", ")}</p>}
      </>}
  </aside>;
}

function Skeleton({ columns }: { columns: number }) {
  const widths = [58, 74, 42, 66, 50, 80, 46, 62, 54, 70, 48, 60];
  return <>{widths.map((p, r) => <tr key={r} className="pv-skel" aria-hidden="true"><td />{Array.from({ length: columns - 1 }, (_, c) => <td key={c}><i style={{ width: `${Math.max(30, (p + c * 17) % 90)}%` }} /></td>)}</tr>)}</>;
}

/** The map view: the places of the result on a map, and beside it the places as a list or, with one place chosen, its works. */
function MapBody({ marks, chosen, chosenName, fitKey, settled, loading, error, onRetry, noPlace, items, total, page, onPick, onPage, onTable }: {
  marks: MapMark[]; chosen: string; /** The chosen place's name as the service gives it. */ chosenName: string; fitKey: string; /** The answer on screen is the one asked for now. */ settled: boolean; loading: boolean;
  /** The result could not be read. */ error: boolean; onRetry: () => void; /** Entries of the result that no record places anywhere. */ noPlace: number;
  items: FilterWork[]; total: number; page: number; onPick: (id: string) => void; onPage: (page: number) => void; onTable: () => void;
}) {
  const [pointed, setPointed] = useState("");
  // A choice clears what was pointed at: the row pointed at is gone before the pointer leaves it.
  const pick = (id: string) => { setPointed(""); onPick(id); };
  const at = marks.find(m => m.id === chosen);
  const most = marks[0]?.works ?? 0;
  const from = total ? (page - 1) * PAGE_SIZE + 1 : 0, to = Math.min(total, page * PAGE_SIZE);
  return <div className="pv-body pv-mapview">
    <Suspense fallback={<div className="pv-map"><p className="pv-map-note">Loading the map…</p></div>}>
      <FindMap marks={marks} chosen={chosen} pointed={pointed} fitKey={fitKey} settled={settled} onPick={id => pick(id === chosen ? "" : id)} onPoint={setPointed} />
    </Suspense>
    <aside className={`pv-mapside${loading ? " is-updating" : ""}`} aria-label={at ? `Works at ${at.name}` : "Places"}>
      {error && <Problem what="the records" retry={onRetry} />}
      {!chosen ? <>
        <div className="pv-mapside-head">
          <h2>Places{(settled || marks.length > 0) && <span>{fmt(marks.length)}</span>}</h2>
          {noPlace > 0 && <p className="pv-meta">{fmt(noPlace)} {noPlace === 1 ? "result has" : "results have"} no place and are not on the map.</p>}
        </div>
        {marks.length === 0 && settled ? <p className="pv-meta pv-mapside-empty">{total === 0 ? "No results." : "No record in this result names a place."}</p>
          : <ol className="pv-places">{marks.map(m => <li key={m.id}>
            <button type="button" className={m.id === pointed ? "is-pointed" : undefined} onClick={() => pick(m.id)} onMouseEnter={() => setPointed(m.id)} onMouseLeave={() => setPointed("")} onFocus={() => setPointed(m.id)} onBlur={() => setPointed("")}>
              <span className="pv-places-name">{m.name}{m.note && <small>{m.note}</small>}</span>
              <span className="pv-places-count">{fmt(m.works)}</span>
              <i aria-hidden="true" style={{ width: `${share(m.works, most) * 100}%` }} />
            </button>
          </li>)}</ol>}
      </> : <>
        <div className="pv-mapside-head">
          <button type="button" className="pv-link" onClick={() => pick("")}>All places</button>
          <h2>{at?.name || chosenName || "Place"}</h2>
          <p className="pv-meta">{[at?.note, `${fmt(total)} ${total === 1 ? "work" : "works"}`].filter(Boolean).join(" · ")}</p>
        </div>
        <ol className="pv-mapworks">{items.map(w => { const name = nameOf(w), why = whyOf(w); return <li key={w.id}>
          <span>
            <a href={fileUrl(w.id)}>{w.title || "Untitled"}</a>
            <small>{[name.name, recordsOf(w)].filter(Boolean).join(" · ")}</small>
            {why && (why.words || why.note) && <small className="pv-mapworks-why">{[why.words && `“${why.words.split("\u0002").join("").split("\u0003").join("")}”`, why.note].filter(Boolean).join(" · ")}</small>}
          </span>
          {w.picture && <img src={imageUrl(w.picture)} alt="" loading="lazy" />}
        </li>; })}</ol>
        <div className="pv-mapside-foot">
          <span>{fmt(from)}–{fmt(to)} of {fmt(total)}</span>
          <button type="button" className="pv-link" onClick={onTable}>Open as table</button>
          <span className="pv-pager">
            <button type="button" className="pv-btn" disabled={page <= 1} onClick={() => onPage(page - 1)}>Previous</button>
            <button type="button" className="pv-btn" disabled={to >= total} onClick={() => onPage(page + 1)}>Next</button>
          </span>
        </div>
      </>}
    </aside>
  </div>;
}

export function FindPage() {
  const [state, setState] = useState<FindState>(() => parseFind(location.search));
  const stateRef = useRef(state); stateRef.current = state;
  const [density, setDensity] = useState<Density>(readDensity);
  const [cur, setCur] = useState("");
  const [picked, setPickedState] = useState<string[]>(readSelection);
  const setPicked = useCallback((ids: string[]) => { setPickedState(ids); writeSelection(ids); }, []);

  const go = useCallback((next: Partial<FindState>, push = true) => {
    const target = changed(stateRef.current, next);
    const i = Number((history.state as { i?: number } | null)?.i) || 0;
    if (push) history.pushState({ i: i + 1 }, "", findUrl(target)); else history.replaceState({ i }, "", findUrl(target));
    stateRef.current = target; setState(target);
  }, []);
  useEffect(() => {
    const sync = () => { const s = parseFind(location.search); stateRef.current = s; setState(s); };
    addEventListener("popstate", sync);
    addEventListener(NAV_EVENT, sync);
    return () => { removeEventListener("popstate", sync); removeEventListener(NAV_EVENT, sync); };
  }, []);
  const pickDensity = (d: Density) => { setDensity(d); try { localStorage.setItem(DENSITY_KEY, d); } catch { /* the choice lasts this visit */ } };

  const config = useLoad<ProvConfig>("prov-config", s => works.config(s));
  const cfg = config.data;
  const sort = sortOf(state);
  const query = useMemo(() => findQuery(state), [state]);
  const key = JSON.stringify([query, sort, state.desc, state.page]);
  const list = useLoad<FilterAnswer>(`find|${key}`, s => works.filter(query, { sort, desc: state.desc, offset: (state.page - 1) * PAGE_SIZE, limit: PAGE_SIZE }, s));
  const answer = list.data ?? list.previous;
  const fresh = !!list.data;
  // While the next answer loads the list on screen is still the last one: its count line keeps the words it was for.
  const answeredQ = useRef(state.q);
  if (fresh) answeredQ.current = state.q;
  const total = answer?.works.total ?? 0;
  const items = useMemo<(FilterWork & { heading?: string })[]>(() => {
    if (!answer) return [];
    return sort === "rank" && state.q ? grouped(answer.works.items, answer.exact ?? 0, answer.works.total) : answer.works.items;
  }, [answer, sort, state.q]);
  useEffect(() => { document.title = state.q ? `${state.q} · Records · Verso` : "Records · Verso"; }, [state.q]);
  // Escape closes the panel wherever the focus is.
  useEffect(() => {
    if (!cur) return;
    const key = (e: globalThis.KeyboardEvent) => { if (e.key === "Escape") setCur(""); };
    addEventListener("keydown", key);
    return () => removeEventListener("keydown", key);
  }, [cur]);
  // The row in hand stays in hand only while it is in the list.
  useEffect(() => { if (cur && fresh && !items.some(i => i.id === cur)) setCur(""); }, [cur, fresh, items]);

  // The tabs wait for the sources’ own names, so a tab never shows a kind’s key first; if those cannot be read, the keys are what there is.
  const tabs = useMemo(() => kindTabs(cfg || config.error ? answer ?? null : null, cfg?.sources, state.src), [answer, cfg, config.error, state.src]);
  const heldName = state.held ? (answer?.held && [answer.held.id, answer.held.name].includes(state.held) ? answer.held.name : answer?.holders.find(h => h.id === state.held)?.name ?? state.held) : "";
  const atName = state.at ? (answer?.selected?.id === state.at ? answer.selected.name : answer?.places.find(p => p.id === state.at)?.name ?? state.at) : "";
  const kindWord = (k: string) => PLACE_TYPES[k] || KIND_WORDS[k] || k;
  const placedValue = state.at ? atName : state.kind ? kindWord(state.kind) : "";
  const yearsValue = state.from && state.to ? `${state.from}–${state.to}` : state.from ? `from ${state.from}` : state.to ? `to ${state.to}` : "";
  const differsValue = state.differs === "any" ? "Any" : state.differs ? checkName(DIFFERS_LABELS[state.differs] || "") : "";
  const holders = useMemo(() => (answer?.holders || []).map(h => ({ id: h.id, name: h.name, note: h.town ? "town" : undefined, count: h.works })), [answer?.holders]);
  const places = useMemo(() => [...(answer?.places || [])].sort((a, b) => b.works - a.works).map(p => ({ id: p.id, name: p.name, note: countryName(p.country), count: p.works })), [answer?.places]);
  // The map view draws every place of the result, whichever place is chosen. With a place chosen the answer lists only
  // the places its works were at, so the whole set is asked for again without the place. A new question (not a new
  // place) refits the map.
  const placeless = useMemo(() => ({ ...query, place: "" }), [query]);
  const needWide = state.view === "map" && !!state.at;
  const wide = useLoad<FilterAnswer | null>(`find-wide|${needWide ? JSON.stringify(placeless) : ""}`, s => needWide ? works.filter(placeless, { sort: "title", desc: false, offset: 0, limit: 1 }, s) : Promise.resolve(null));
  const mapPlaces = needWide ? (wide.data ?? wide.previous)?.places : answer?.places;
  const marks = useMemo(() => state.view === "map" ? marksOf(mapPlaces || [], p => [typeOne(p.kind), countryName(p.country)].filter(Boolean).join(" · ")) : [], [mapPlaces, state.view]);
  const fitKey = JSON.stringify({ ...query, place: "" });
  // All counts the result with no source chosen, as it does on Review and Places; with a source chosen that is one more small question.
  const sourceless = useMemo(() => ({ ...query, src: "" }), [query]);
  const anySource = useLoad<FilterAnswer>(state.src ? `find-any-source|${JSON.stringify(sourceless)}` : null, s => works.filter(sourceless, { sort: "title", desc: false, offset: 0, limit: 1 }, s));
  const differCounts = answer?.facets.differs && Object.keys(answer.facets.differs).length ? answer.facets.differs : undefined;

  const showWhy = !!state.q || items.some(w => whyOf(w));
  const heads: { key: Sort | null; label: string }[] = [
    { key: "title", label: "Title" }, { key: null, label: "Reference" }, { key: "artist", label: "Artist" }, { key: null, label: "Source" },
    { key: "place", label: "Location" },
    // The last column says why a row is listed. A list nothing narrows has no such reason, and no empty column.
    ...(showWhy ? [{ key: state.q ? "rank" as const : null, label: state.q ? "Match" : "Detail" }] : []),
  ];
  const columns = heads.length + 3;
  const problem = compareProblem(picked.length);
  const openCompare = () => { if (!problem) navigateTo(compareUrl({ ids: picked, view: "fields", differ: false })); };
  // The service's own order for a search runs one way only: best match first.
  const sortBy = (k: Sort) => go(k === "rank" ? { sort: "rank", desc: false } : k === sort ? { desc: !state.desc } : { sort: k, desc: false });
  const move = (e: KeyboardEvent<HTMLTableSectionElement>) => {
    if ((e.target as HTMLElement).tagName === "INPUT") return;
    // The row the keys act on: the one that has the focus, or else the one in hand.
    if ((e.target as HTMLElement).closest("a")) return;      // a link answers its own keys
    const here = ((e.target as HTMLElement).closest("tr")?.id || "").replace(/^pv-row-/, "") || cur;
    if (e.key === " " && here) { e.preventDefault(); setPicked(toggled(picked, here)); return; }
    if ((e.key === "c" || e.key === "C") && !e.metaKey && !e.ctrlKey) { openCompare(); return; }
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp" && e.key !== "Enter" && e.key !== "Escape") return;
    const at = items.findIndex(i => i.id === here);
    if (e.key === "Enter") { if (here) navigateTo(fileUrl(here)); return; }
    if (e.key === "Escape") { setCur(""); return; }
    e.preventDefault();
    const next = items[Math.max(0, Math.min(items.length - 1, at + (e.key === "ArrowDown" ? 1 : -1)))];
    if (next) { setCur(next.id); const row = document.getElementById(`pv-row-${next.id}`); row?.focus({ preventScroll: true }); row?.scrollIntoView({ block: "nearest" }); }
  };
  const from = total ? (state.page - 1) * PAGE_SIZE + 1 : 0, to = Math.min(total, state.page * PAGE_SIZE);
  const active: { label: string; clear: Partial<FindState> }[] = [
    ...(state.q ? [{ label: `“${state.q}”`, clear: { q: "" } }] : []),
    ...(state.src ? [{ label: `Source: ${tabs.find(t => t.kind === state.src)?.label ?? state.src}`, clear: { src: "" } }] : []),
    ...(state.held ? [{ label: `Holder: ${heldName}`, clear: { held: "" } }] : []),
    ...(placedValue ? [{ label: `Location: ${placedValue}`, clear: { kind: "", at: "" } }] : []),
    ...(yearsValue ? [{ label: `Date: ${yearsValue}`, clear: { from: "", to: "" } }] : []),
    ...(differsValue ? [{ label: `Discrepancy: ${differsValue}`, clear: { differs: "" } }] : []),
    ...(state.pic ? [{ label: "Has image", clear: { pic: "" } }] : []),
  ];

  return <div className={`pv pv-${density}`}>
    <PvHeader current={state.view === "map" ? "map" : "find"} onFind={() => go({ ...EMPTY_FIND })} onMap={() => go({ view: "map" })}
      search={{ q: state.q, what: "records", hint: RECORDS_HINT, onLive: (q, push) => go({ q }, push) }} />

    <main className="pv-main" id="pv-main">
      <ListHead title="Explore" detail={answer ? countDetail(answer, cfg?.sources) : undefined}
        line={list.error && !answer ? "Couldn’t load results." : !answer ? "Loading…" : headline(answer, answeredQ.current)}>
        <ExploreSwitch
          current={state.view === "map" ? "map" : "list"}
          onList={() => go({ view: "", page: state.page })}
          onMap={() => go({ view: "map", page: 1 })}
        />
        {state.view === "" && <div className="pv-seg pv-seg-words pv-density-seg" role="group" aria-label="Layout">
          <button type="button" aria-pressed={density === "gallery"} onClick={() => pickDensity("gallery")}>Gallery</button>
          <button type="button" aria-pressed={density === "comfortable"} onClick={() => pickDensity("comfortable")}>Catalogue</button>
          <button type="button" aria-pressed={density === "compact"} onClick={() => pickDensity("compact")}>Dense</button>
        </div>}
        <a className="pv-btn" href={csvHref(query, "works", sort === "rank" && !state.q ? "featured" : sort, state.desc)} download>Export CSV</a>
      </ListHead>

      {answer?.fuzzy && answeredQ.current && (
        <p className="pv-fuzzy-note">No exact matches for “{answeredQ.current}” — showing closest spelling matches.</p>
      )}

      {/* The row of tabs is there from the start, so the list under it does not move when the kinds arrive. */}
      <Tabs label="Source" tabs={tabs.map(t => ({ key: t.kind, label: t.label, count: t.count }))} current={state.src} all={!answer ? undefined : state.src ? anySource.data?.works.total : total}
        hrefOf={k => findUrl(changed(state, { src: k }))} onPick={k => go({ src: k })} />

      <Filters set={filtersSet(state)} onClearAll={() => go({ ...EMPTY_FIND, q: state.q, src: state.src, sort: state.sort, desc: state.desc, view: state.view })}>
        <FilterButton name="Holder" value={heldName} onClear={() => go({ held: "" })}>
          {close => <NamedChoices items={holders} chosen={state.held} placeholder="Search holders" onPick={id => { go({ held: id }); close(); }} />}
        </FilterButton>
        <FilterButton name="Location" value={placedValue} onClear={() => go({ kind: "", at: "" })}>
          {close => <>
            <p className="pv-menu-head">Type of place</p>
            {(cfg?.kinds || []).map(k => <Choice key={k} label={kindWord(k)} count={state.kind || state.at ? undefined : answer?.facets.kind[k]} on={state.kind === k} onPick={() => { go({ kind: state.kind === k ? "" : k, at: "" }); close(); }} />)}
            <p className="pv-menu-head">One place</p>
            <NamedChoices items={places} chosen={state.at} placeholder="Search places" first={8} onPick={id => { go({ at: id, kind: "" }); close(); }} />
          </>}
        </FilterButton>
        <FilterButton name="Date" value={yearsValue} onClear={() => go({ from: "", to: "" })}>
          {close => <YearsForm state={state} first={cfg?.first_year ?? 1500} now={cfg?.now ?? new Date().getFullYear()} onApply={(a, b) => { go({ from: a, to: b }); close(); }} />}
        </FilterButton>
        <FilterButton name="Discrepancy" value={differsValue} onClear={() => go({ differs: "" })}>
          {close => <>
            <Choice label="Any" count={state.differs ? undefined : differCounts?.any} on={state.differs === "any"} onPick={() => { go({ differs: state.differs === "any" ? "" : "any" }); close(); }} />
            {Object.entries(DIFFERS_LABELS).map(([k, label]) => <Choice key={k} label={checkName(label)} count={state.differs ? undefined : differCounts?.[k]} on={state.differs === k} onPick={() => { go({ differs: state.differs === k ? "" : k }); close(); }} />)}
          </>}
        </FilterButton>
        <FilterToggle name="Has image" on={!!state.pic} count={answer?.facets.picture?.yes} onToggle={() => go({ pic: state.pic ? "" : "1" })} />
        {state.sort && state.sort !== "featured" && state.sort !== "rank" && (
          <button type="button" className="pv-link" style={{ marginLeft: "auto" }} onClick={() => go({ sort: "", desc: false })}>
            Reset to curated order
          </button>
        )}
      </Filters>

      {state.view === "map" && (
        <TimelineReplay
          from={state.from ? Number(state.from) : null}
          to={state.to ? Number(state.to) : null}
          onChange={(y0, y1) => go({ from: String(y0), to: String(y1) }, false)}
          onReset={() => go({ from: "", to: "" }, false)}
        />
      )}

      {state.view === "map" ? <MapBody marks={marks} chosen={state.at} chosenName={atName === state.at ? "" : atName} fitKey={fitKey} settled={fresh && (!needWide || !!wide.data)} loading={list.loading} error={!!list.error} onRetry={list.retry} noPlace={answer?.no_place ?? 0} items={answer?.works.items ?? []} total={total} page={state.page}
        onPick={id => go({ at: id, kind: "" })} onPage={p => go({ page: p })} onTable={() => go({ view: "", page: state.page })} /> : <div className="pv-body">
        <div className={`pv-table${list.loading && answer ? " is-updating" : ""}`}>
          {list.error && <Problem what="the records" retry={list.retry} />}
          {answer && total === 0 && !list.loading ? <Empty title="No records" text={active.length > 1 ? "No record matches all of these together. Remove one:" : "No record matches."}
            actions={active.map(a => ({ label: `Remove ${a.label}`, onClick: () => go(a.clear) }))} /> : density === "gallery" ? (
            <div className="pv-find-gallery">
              {!answer ? (
                <div className="pv-skel-block pv-list-skel" aria-busy="true"><i style={{ width: "40%" }} /><i style={{ width: "80%" }} /></div>
              ) : (
                <div className="pv-wall pv-wall-explore">
                  {items.map(w => {
                    const name = nameOf(w);
                    const isCur = w.id === cur;
                    const nSources = w.source?.length ?? 1;
                    return (
                      <article
                        key={w.id}
                        className={`pv-wall-item${isCur ? " is-cur" : ""}`}
                        onMouseEnter={() => prefetchWork(w.id)}
                        onClick={() => setCur(isCur ? "" : w.id)}
                      >
                        <figure className="pv-wall-mat">
                          {w.picture ? (
                            <img src={imageUrl(w.picture)} alt={w.title || "Untitled"} loading="lazy" />
                          ) : (
                            <span className="pv-wall-empty">{w.refs?.[0]?.value || w.kind_label || "Archival record"}</span>
                          )}
                        </figure>
                        <div className="pv-wall-caption">
                          <span className="pv-wall-kicker">
                            {nSources > 1 ? `${nSources} archives · ${fmt(w.records.length)} records` : recordsOf(w)}
                          </span>
                          <a href={fileUrl(w.id)} onClick={e => e.stopPropagation()}>{w.title || "Untitled"}</a>
                          <span>{[name.name || "Unattributed", w.place].filter(Boolean).join(" · ")}</span>
                        </div>
                      </article>
                    );
                  })}
                </div>
              )}
            </div>
          ) : <table className="pv-find-table">
            <thead><tr>
              <th className="pv-col-tick"><span className="pv-sr">Select</span></th>
              <th className="pv-col-pic" />
              {heads.map(h => h.key ? <SortHead key={h.label} label={h.label} on={h.key === sort} desc={state.desc} fixed={h.key === "rank"} onSort={() => sortBy(h.key as Sort)} />
                : <th key={h.label}>{h.label}</th>)}
              <th className="pv-col-open" />
            </tr></thead>
            <tbody onKeyDown={move}>
              {!answer ? <Skeleton columns={columns} /> : items.map(w => {
                const name = nameOf(w), why = whyOf(w);
                return [
                  w.heading && <tr key={`h-${w.id}`} className="pv-group"><td colSpan={columns}>{w.heading}</td></tr>,
                  <tr key={w.id} id={`pv-row-${w.id}`} className={[w.id === cur ? "is-cur" : "", picked.includes(w.id) ? "is-picked" : ""].filter(Boolean).join(" ") || undefined} tabIndex={0} aria-current={w.id === cur ? "true" : undefined} onMouseEnter={() => prefetchWork(w.id)} onClick={() => setCur(w.id === cur ? "" : w.id)}>
                    <td className="pv-col-tick"><input type="checkbox" checked={picked.includes(w.id)} aria-label={`Select ${w.title || "record"}`} onClick={e => e.stopPropagation()} onChange={() => setPicked(toggled(picked, w.id))} /></td>
                    <td className="pv-col-pic">{w.picture ? density === "compact" ? <Picture label="Has image" /> : <img src={imageUrl(w.picture)} alt="" loading="lazy" /> : null}</td>
                    <td className="pv-title"><span className="pv-clamp"><a href={fileUrl(w.id)} onClick={e => e.stopPropagation()}>{w.title || "Untitled"}</a></span></td>
                    <td className="pv-refs">{w.refs?.length ? w.refs.map((r, i) => <span key={i} title={r.value}>{r.value}{r.label && <small>{refWord(r.label)}</small>}</span>) : <span className="pv-none">—</span>}</td>
                    <td>{name.note && density === "compact" && <small className="pv-pre">{name.note}</small>}{name.name || <span className="pv-none">—</span>}{name.note && density !== "compact" && <small>{name.note}</small>}</td>
                    <td>{recordsOf(w)}{w.records.length > 1 && <small>{fmt(w.records.length)} records</small>}</td>
                    <td>{w.place || <span className="pv-none">—</span>}{w.held_now && w.place && <small>current holder</small>}</td>
                    {/* On one line the record's words come first, so a narrow column cuts the label and never the match. */}
                    {showWhy && <td className="pv-why">{!why ? null : density === "compact" ? <>{why.words ? <Words text={why.words} /> : why.label}{why.words && <small>{why.label}</small>}</>
                      : <><span className="pv-tag">{why.label}</span>{why.words && <span className="pv-words"><Words text={why.words} /></span>}{why.note && <small>{why.note}</small>}</>}</td>}
                    <td className="pv-col-open" />
                  </tr>,
                ];
              })}
            </tbody>
          </table>}
          {answer && total > 0 && <Foot from={from} to={to} total={total} onPrev={state.page > 1 ? () => go({ page: state.page - 1 }) : undefined} onNext={to < total ? () => go({ page: state.page + 1 }) : undefined}>
            {picked.length > 0 && <span className="pv-picked" role="status">
              <b>{fmt(picked.length)} selected</b>
              <button type="button" className="pv-btn is-primary" disabled={!!problem} title={problem || undefined} onClick={openCompare}>Compare</button>
              {problem && <span>{problem}{picked.length > COMPARE_MAX ? "" : "."}</span>}
              <button type="button" className="pv-link" onClick={() => setPicked([])}>Clear</button>
            </span>}
            <span className="pv-keys"><kbd>↑</kbd><kbd>↓</kbd> move <kbd>Space</kbd> select <kbd>C</kbd> compare <kbd>Enter</kbd> open</span>
          </Foot>}
        </div>
        {cur && <Preview key={cur} id={cur} onClose={() => setCur("")} />}
      </div>}
    </main>
  </div>;
}
