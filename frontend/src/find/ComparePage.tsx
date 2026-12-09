/**
 * Compare: the records a reader picked, side by side. Fields: one row per thing a record can state, each record's own
 * words in its column, and whether they agree as written. Images: each record's picture or scan, large, moved together.
 * The page says what agrees and what differs. It does not say the records are one object.
 */
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { workbench, type CompareAnswer, type CompareHead } from "../api";
import { useLoad } from "../useLoad";
import { EMPTY_FIND, findUrl } from "./findModel";
import { anyFindings, checkedFindings, COMPARE_MIN, compareUrl, diffCellTokens, imageSrc, parseCompare, readSelection, ROW_LABEL, shownRows, tally, tallyWords, toneOf, TONE_WORD, writeSelection, type CompareState, type Tone, isCatalogueName } from "./compareModel";
import { PvHeader } from "./PvHeader";
import { fileUrl } from "./recordModel";
import { NAV_EVENT } from "./router";
import "./find.css";

const Badge = ({ tone, children }: { tone: Tone; children: ReactNode }) => <span className={`pv-badge is-${tone}`}>{children}</span>;
const sourceLine = (r: CompareHead) => [r.source.name, r.source.ref].filter(Boolean).join(" · ");

function Head({ r, onRemove, canRemove }: { r: CompareHead; onRemove: () => void; canRemove: boolean }) {
  return <>
    <span className="pv-tag">{r.kind_label}</span>
    {canRemove && <button type="button" className="pv-x" aria-label={`Remove ${r.title || "record"}`} title="Remove" onClick={onRemove}>×</button>}
    <a className="pv-cmp-title" href={fileUrl(r.id)}>{r.title || "Untitled"}</a>
    <span className="pv-meta">{sourceLine(r)}</span>
  </>;
}

/** Each record's images, large, on one ground. Zoom and scroll move every image together, so the same corner stays in view. */
function Images({ answer, onRemove }: { answer: CompareAnswer; onRemove: (id: string) => void }) {
  const [zoom, setZoom] = useState(1);
  const [linked, setLinked] = useState(true);
  const [index, setIndex] = useState<Record<string, number>>({});
  const panes = useRef<Record<string, HTMLDivElement | null>>({});
  const moving = useRef(false);
  const withImage = answer.records.filter(r => r.images.length > 0), without = answer.records.filter(r => r.images.length === 0);
  const follow = (from: string) => {
    if (!linked || moving.current) return;
    const src = panes.current[from];
    if (!src) return;
    const fx = src.scrollWidth > src.clientWidth ? src.scrollLeft / (src.scrollWidth - src.clientWidth) : 0;
    const fy = src.scrollHeight > src.clientHeight ? src.scrollTop / (src.scrollHeight - src.clientHeight) : 0;
    moving.current = true;
    for (const [id, el] of Object.entries(panes.current)) {
      if (!el || id === from) continue;
      el.scrollLeft = fx * (el.scrollWidth - el.clientWidth); el.scrollTop = fy * (el.scrollHeight - el.clientHeight);
    }
    requestAnimationFrame(() => { moving.current = false; });
  };
  return <>
    <div className="pv-cmp-tools">
      <button type="button" className="pv-btn" aria-label="Zoom out" disabled={zoom <= 1} onClick={() => setZoom(z => Math.max(1, z / 1.5))}>−</button>
      <span aria-live="polite">{Math.round(zoom * 100)}%</span>
      <button type="button" className="pv-btn" aria-label="Zoom in" disabled={zoom >= 6} onClick={() => setZoom(z => Math.min(6, z * 1.5))}>+</button>
      <button type="button" className="pv-btn" disabled={zoom === 1} onClick={() => setZoom(1)}>Fit</button>
      <label className="pv-check"><input type="checkbox" checked={linked} onChange={e => setLinked(e.target.checked)} />Sync zoom and pan</label>
      {without.length > 0 && <span className="pv-meta pv-cmp-missing">No image: {without.map(r => `${r.title || "Untitled"} (${sourceLine(r)})`).join("; ")}</span>}
    </div>
    {withImage.length === 0 ? <p className="pv-empty-line">No images for these records.</p>
      : <div className="pv-cmp-images" style={{ gridTemplateColumns: `repeat(${withImage.length}, minmax(0, 1fr))` }}>
        {withImage.map(r => {
          const at = Math.min(index[r.id] ?? 0, r.images.length - 1), image = r.images[at];
          return <div key={r.id} className="pv-cmp-image">
            <div className="pv-cmp-head"><Head r={r} canRemove={answer.records.length > COMPARE_MIN} onRemove={() => onRemove(r.id)} /></div>
            <div className="pv-cmp-pane" ref={el => { panes.current[r.id] = el; }} onScroll={() => follow(r.id)} tabIndex={0} aria-label={image.caption}>
              <img src={imageSrc(image)} alt={image.caption} style={zoom === 1 ? undefined : { width: `${zoom * 100}%`, maxWidth: "none", maxHeight: "none" }} />
            </div>
            <p className="pv-meta">{image.caption}{image.rights ? ` · ${image.rights}` : ""}
              {r.images.length > 1 && <> · <button type="button" className="pv-link" onClick={() => setIndex(i => ({ ...i, [r.id]: (at + 1) % r.images.length }))}>{at + 1} / {r.images.length} · Next</button></>}</p>
          </div>;
        })}
      </div>}
  </>;
}

function Fields({ answer, differ, onRemove }: { answer: CompareAnswer; differ: boolean; onRemove: (id: string) => void }) {
  const rows = shownRows(answer.rows, differ);
  const findings = anyFindings(answer);
  return <div className="pv-cmp-scroll">
    <table className="pv-cmp">
      <thead><tr>
        <th scope="col" className="pv-cmp-label"><span className="pv-sr">Field</span></th>
        {answer.records.map(r => <th key={r.id} scope="col" className="pv-cmp-head"><Head r={r} canRemove={answer.records.length > COMPARE_MIN} onRemove={() => onRemove(r.id)} /></th>)}
        <th scope="col" className="pv-cmp-state"><span className="pv-sr">Status</span></th>
      </tr></thead>
      <tbody>
        <tr>
          <th scope="row" className="pv-cmp-label">Image</th>
          {answer.records.map(r => <td key={r.id}>{r.images.length ? <a className="pv-cmp-thumb" href={imageSrc(r.images[0])}><img src={imageSrc(r.images[0])} alt={r.images[0].caption} loading="lazy" /></a> : <span className="pv-none">—</span>}</td>)}
          <td />
        </tr>
        {rows.map(row => {
          const tone = toneOf(row.state);
          const highlight = tone === "differ" || tone === "close";
          return <tr key={row.key} className={tone === "differ" ? "is-differ" : undefined}>
            <th scope="row" className="pv-cmp-label">{row.key === "artist" && answer.records.some(r => isCatalogueName("artist", r.id)) ? "Artist / catalogue name" : ROW_LABEL[row.key] || row.label}</th>
            {row.cells.map((cell, i) => {
              const others = highlight ? row.cells.filter((_, idx) => idx !== i) : [];
              return <td key={answer.records[i].id}>{cell.length ? <>{cell.map((value, j) => (
                <span key={j} className="pv-cmp-value">
                  {highlight
                    ? diffCellTokens(value, others).map((seg, k) =>
                        seg.diff ? <mark key={k} className="pv-diff-hi">{seg.text}</mark> : <span key={k}>{seg.text}</span>
                      )
                    : value}
                </span>
              ))}{isCatalogueName(row.key, answer.records[i].id) && <small>catalogue name</small>}</> : <span className="pv-none">—</span>}</td>;
            })}
            <td className="pv-cmp-state"><Badge tone={tone}>{TONE_WORD[tone]}</Badge>{/* The service's own words add something only where the verdict is a matter of degree. */}{(row.state === "close" || row.state === "overlap" || row.state === "far") && <small>{row.state_words}</small>}</td>
          </tr>;
        })}
        {findings && <tr>
          <th scope="row" className="pv-cmp-label">Findings</th>
          {answer.records.map(r => { const found = checkedFindings(r); return <td key={r.id}>{found.length ? found.map(c => <span key={c.check + (c.finding || "")} className="pv-cmp-value">{c.name}<small>{c.reason}</small></span>) : <span className="pv-none">—</span>}</td>; })}
          <td />
        </tr>}
      </tbody>
    </table>
    {differ && rows.length === 0 && <p className="pv-empty-line">No differences.</p>}
  </div>;
}

export function ComparePage() {
  const [state, setState] = useState<CompareState>(() => parseCompare(location.search));
  const stateRef = useRef(state); stateRef.current = state;
  const go = useCallback((next: Partial<CompareState>, push = false) => {
    const target = { ...stateRef.current, ...next };
    const i = Number((history.state as { i?: number } | null)?.i) || 0;
    if (push) history.pushState({ i: i + 1 }, "", compareUrl(target)); else history.replaceState({ i }, "", compareUrl(target));
    stateRef.current = target; setState(target);
  }, []);
  useEffect(() => {
    const sync = () => { const s = parseCompare(location.search); stateRef.current = s; setState(s); };
    addEventListener("popstate", sync);
    addEventListener(NAV_EVENT, sync);
    return () => { removeEventListener("popstate", sync); removeEventListener(NAV_EVENT, sync); };
  }, []);
  const enough = state.ids.length >= COMPARE_MIN;
  const load = useLoad<CompareAnswer>(enough ? `compare|${state.ids.join(",")}` : null, s => workbench.compare(state.ids, s));
  const answer = load.data ?? (load.loading ? load.previous : null);
  useEffect(() => { document.title = `Compare ${state.ids.length} records · Verso`; }, [state.ids.length]);
  // Taking a record out here takes it out of what is picked in Find too, so the two agree on the way back.
  const remove = (id: string) => { const ids = state.ids.filter(x => x !== id); writeSelection(readSelection().filter(x => x !== id)); go({ ids }, false); };
  const [copied, setCopied] = useState(false);
  const copy = () => { void navigator.clipboard?.writeText(location.origin + compareUrl(state)).then(() => { setCopied(true); setTimeout(() => setCopied(false), 2000); }); };
  const counts = answer ? tallyWords(tally(answer.rows)) : [];

  return <div className="pv">
    <PvHeader />
    <main className="pv-main pv-page" id="pv-main">
      <p className="pv-crumb"><a href={findUrl(EMPTY_FIND)} onClick={e => { if (history.length > 1 && document.referrer.includes("/provenance/find")) { e.preventDefault(); history.back(); } }}>Back to results</a></p>
      <div className="pv-bar pv-bar-flush">
        <div className="pv-bar-title"><h1>Compare {state.ids.length} {state.ids.length === 1 ? "record" : "records"}</h1></div>
        <div className="pv-seg pv-seg-words" role="group" aria-label="View">
          <button type="button" aria-pressed={state.view === "fields"} onClick={() => go({ view: "fields" })}>Fields</button>
          <button type="button" aria-pressed={state.view === "images"} onClick={() => go({ view: "images" })}>Images</button>
        </div>
        <button type="button" className="pv-btn" onClick={copy}>{copied ? "Copied" : "Copy link"}</button>
      </div>
      {!enough ? <div className="pv-empty pv-empty-flush"><h2>Select at least 2 records</h2><p>Select records in Records, then choose Compare.</p><p><a className="pv-btn is-primary" href={findUrl(EMPTY_FIND)}>Open Records</a></p></div>
        : load.error ? <p className="pv-problem pv-problem-flush" role="alert">{load.missing ? "A record in this comparison no longer exists." : "Couldn’t load the records."} <button type="button" className="pv-link" onClick={load.retry}>Retry</button></p>
        : !answer ? <div className="pv-skel-block" aria-busy="true" aria-label="Loading"><i style={{ width: "40%" }} /><i style={{ width: "90%" }} /><i style={{ width: "80%" }} /><i style={{ width: "86%" }} /><i style={{ width: "60%" }} /></div>
        : state.view === "images" ? <Images answer={answer} onRemove={remove} />
        : <>
          <div className="pv-cmp-sum">
            {counts.map(c => <Badge key={c.tone} tone={c.tone}>{c.words}</Badge>)}
            <label className="pv-check"><input type="checkbox" checked={state.differ} onChange={e => go({ differ: e.target.checked })} />Differences only</label>
            <span className="pv-meta">Highlighted words differ across records.</span>
          </div>
          <Fields answer={answer} differ={state.differ} onRemove={remove} />
          <p className="pv-meta pv-cmp-foot">Status compares the recorded text. It is not an identification.</p>
        </>}
    </main>
  </div>;
}
