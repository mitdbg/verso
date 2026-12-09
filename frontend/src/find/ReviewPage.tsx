/**
 * Unified Triage Workspace (/provenance/review & /provenance/ocr-queue).
 *
 * Replaces three stacked horizontal tab bars and separate Review / OCR Queue
 * pages with one calm vertical left queue sidebar:
 *  - Link Leads: Visual Matches (multi-vector + geometric), Candidate Matches
 *  - Concord Checks: All findings + every deterministic check
 *  - Machine Reading: VLM LoRA OCR Verification
 *
 * Every lead remains unmerged and human-verifiable; zero opaque numeric scores.
 */
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { provenance, type Finding, type FindingImage, type FindingSide, type FindingsPage, type FindingsSummary, type MatchQueuePage } from "../api";
import { fmt, works, type OcrQueueAnswer } from "../provenanceWorks";
import { useLoad } from "../useLoad";
import { compareUrl } from "./compareModel";
import { EMPTY_FIND, findUrl, plainWords } from "./findModel";
import { countOf } from "./listModel";
import { MatchQueueView } from "./MatchQueueView";
import { OcrQueuePage } from "./OcrQueuePage";
import { Empty, Foot, Problem } from "./parts";
import { PvHeader } from "./PvHeader";
import { fileUrl } from "./recordModel";
import { checkName, checkTabs, tabsFor, decidedLine, EMPTY_REVIEW, openYears, parseReview, recordIdOf, recordsOf, REVIEW_PAGE, reviewUrl, type ReviewMode, type ReviewState } from "./reviewModel";
import { NAV_EVENT } from "./router";
import { pinToCase, removeFromCase, useCaseStore } from "./caseStore";
import "./find.css";

const Picture = ({ image }: { image: FindingImage }) => <figure className="pv-rev-picture">
  <a href={provenance.imageUrl(image.file)} target="_blank" rel="noreferrer" title="Open full size"><img src={provenance.imageUrl(image.file)} alt={image.caption} loading="lazy" /></a>
  <figcaption>{[image.caption, image.source, image.rights].filter(Boolean).join(" · ")}</figcaption>
</figure>;

function Side({ side, openText }: { side: FindingSide; openText: boolean }) {
  const images = side.images || [];
  const quotes = side.quotes || [];
  const facts = side.facts || [];
  const steps = side.steps || [];
  const cards = side.cards || [];
  const others = side.others || [];
  return <section className="pv-rev-side">
    <h3 className="pv-h3">{side.label}</h3>
    <p className="pv-rev-says">{plainWords(side.says || "")}</p>
    <p className="pv-meta">{side.url ? <a href={side.url} target="_blank" rel="noreferrer">{side.ref || side.url_label || "Source"}</a> : side.ref}</p>
    {images.slice(0, 1).map(i => <Picture key={i.file} image={i} />)}
    {quotes.map((q, i) => <blockquote key={i} className="pv-rev-quote" lang={q.lang || undefined}>{q.text}{q.where && <small>{q.where}</small>}</blockquote>)}
    {facts.length > 0 && <dl className="pv-kv">{facts.map((item, i) => {
      const [k, v] = Array.isArray(item)
        ? item
        : [(item as unknown as { label?: string }).label ?? "", (item as unknown as { value?: unknown }).value ?? ""];
      return <div key={i}><dt>{k}</dt><dd>{String(v)}</dd></div>;
    })}</dl>}
    {steps.length > 0 && <ol className="pv-rev-steps">{steps.map((s, i) => <li key={i} className={s.used ? "is-used" : undefined}>
      <span>{s.text}</span><small>{[s.date || "Undated", s.uncertain ? "uncertain" : ""].filter(Boolean).join(" · ")}</small></li>)}</ol>}
    {cards.map(c => <div key={c.naid} className="pv-rev-card">
      <dl className="pv-kv">
        <div><dt>Card</dt><dd><a href={fileUrl(`card:${c.naid}`)}>{c.number || c.naid}</a></dd></div>
        {c.subject && <div><dt>Subject</dt><dd>{c.subject}</dd></div>}
        {c.size_text && <div><dt>Size as written</dt><dd>{c.size_text}</dd></div>}
        {c.depot && <div><dt>Depot</dt><dd>{c.depot}</dd></div>}
        <div><dt>Series</dt><dd>{c.series}</dd></div>
      </dl>
      {(c.images || []).slice(0, 1).map(i => <Picture key={i.file} image={i} />)}
      {c.text && <details className="pv-rev-text" open={openText}><summary>Transcription</summary><pre>{c.text}</pre></details>}
    </div>)}
    {others.length > 0 && <ul className="pv-list">{others.map(o => <li key={o.ref}><a href={o.url} target="_blank" rel="noreferrer">{o.title || o.ref}</a><small>{o.label}</small></li>)}</ul>}
  </section>;
}

function Detail({ id }: { id: string }) {
  const load = useLoad<Finding>(`review|${id}`, s => provenance.finding(id, s));
  const { items: caseItems } = useCaseStore();
  const f = load.data;
  const record = f ? recordIdOf(f.artifact) : "";
  const records = f ? recordsOf(f) : [];
  const pinned = record ? caseItems.some(i => i.key === record || i.ids.includes(record)) : false;
  const chkName = f?.check_info?.name || f?.check || "Finding";
  const askHref = f ? `/provenance/ask?q=${encodeURIComponent(`Explain the discrepancy "${chkName}" for "${f.title || record}" (${record || f.id}) and cite both sides.`)}` : "";
  return <aside className="pv-preview pv-rev-detail" aria-label="Finding">
    <div className="pv-preview-top">
      <span className="pv-tag">{chkName}</span>
    </div>
    {load.missing ? <p className="pv-empty-line">This finding is not in the current data release.</p>
      : load.error ? <p className="pv-problem pv-problem-flush" role="alert">Couldn’t load this finding. <button type="button" className="pv-link" onClick={load.retry}>Retry</button></p>
      : !f ? <div className="pv-skel-block" aria-busy="true" aria-label="Loading"><i style={{ width: "60%" }} /><i style={{ width: "90%" }} /><i style={{ width: "80%" }} /><i style={{ width: "50%" }} /></div>
      : <>
        <h2 className="pv-preview-title">{f.title || "Untitled"}</h2>
        <p className="pv-meta">{f.artist || "Artist not recorded"}</p>
        <p className="pv-rev-summary">{plainWords(f.summary)}</p>
        <p className="pv-preview-actions" style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
          {record && <a className="pv-btn is-primary" href={fileUrl(record)}>Open dossier</a>}
          {records.length > 1 && <a className="pv-btn" href={compareUrl({ ids: records.slice(0, 6), view: "fields", differ: false })}>Compare {Math.min(6, records.length)}</a>}
          {record && <button type="button" className={`pv-btn${pinned ? " is-pinned" : ""}`} onClick={() => pinned ? void removeFromCase(record) : void pinToCase({ id: record, title: f.title || record, artist: f.artist || "", kind: chkName })}>{pinned ? "Pinned ✓" : "Pin to Case"}</button>}
          {askHref && <a className="pv-btn" href={askHref}>Ask about finding</a>}
        </p>
        {f.window && openYears(f.window) && <p className="pv-meta">No firm date: {openYears(f.window)} · years checked {f.window.from}–{f.window.to}</p>}
        <div className={`pv-rev-sides${(f.sides || []).length > 1 ? " is-two" : ""}`}>{(f.sides || []).map((s, i) => <Side key={i} side={s} openText={f.check === "number-artist"} />)}</div>
        {f.note && <p className="pv-rev-note">{plainWords(f.note)}</p>}
        {f.related && f.related.length > 0 && <>
          <h3 className="pv-h3">Related findings</h3>
          <ul className="pv-list">{f.related.map(r => <li key={r.finding}><a href={reviewUrl({ ...EMPTY_REVIEW, id: r.finding })}>{r.text}</a><small>{r.note}</small></li>)}</ul>
        </>}
        {f.check_info && <>
          <h3 className="pv-h3">About this check</h3>
          <p className="pv-rev-note">{[f.check_info.question, f.check_info.asked ? `${decidedLine(f.check_info)}.` : "", plainWords(f.check_info.caution || "")].filter(Boolean).join(" ")}</p>
        </>}
      </>}
  </aside>;
}

export function ReviewPage({ initialMode }: { initialMode?: ReviewMode } = {}) {
  const [state, setState] = useState<ReviewState>(() => {
    const parsed = parseReview(location.search);
    if (initialMode && !parsed.mode) return { ...parsed, mode: initialMode };
    return parsed;
  });
  const stateRef = useRef(state);
  const go = useCallback((next: Partial<ReviewState>, push = true) => {
    const was = stateRef.current;
    const target: ReviewState = {
      ...was,
      ...next,
      page: "page" in next ? next.page ?? 1 : "id" in next && Object.keys(next).length === 1 ? was.page : 1,
    };
    stateRef.current = target;
    if (push) history.pushState(null, "", reviewUrl(target));
    else history.replaceState(null, "", reviewUrl(target));
    setState(target);
  }, []);

  useEffect(() => {
    const sync = () => {
      const parsed = parseReview(location.search);
      stateRef.current = initialMode && !parsed.mode ? { ...parsed, mode: initialMode } : parsed;
      setState(stateRef.current);
    };
    addEventListener("popstate", sync);
    addEventListener(NAV_EVENT, sync);
    return () => { removeEventListener("popstate", sync); removeEventListener(NAV_EVENT, sync); };
  }, [initialMode]);

  const mode: ReviewMode = state.mode || "findings";
  const summary = useLoad<FindingsSummary>("review-summary", s => provenance.summary(s));
  const matchCounts = useLoad<MatchQueuePage>("match-queue-counts", s => provenance.matchQueue({ kind: "all", decision: "all", q: "", offset: 0, limit: 1 }, s));
  const ocrCounts = useLoad<OcrQueueAnswer>("triage-ocr-counts", s => works.ocrQueue({ status: "unreviewed", q: "", offset: 0, limit: 1 }, s));

  const offset = (state.page - 1) * REVIEW_PAGE;
  const list = useLoad<FindingsPage>(
    mode === "findings" ? `review-list|${state.check}|${state.q}|${offset}` : null,
    s => provenance.findings({ check: state.check, q: state.q, offset, limit: REVIEW_PAGE }, s),
  );
  const page = list.data ?? list.previous;
  const items = useMemo(() => page?.items || [], [page]);
  const checks = useMemo(() => checkTabs(summary.data), [summary.data]);
  const tabs = useMemo(() => tabsFor(checks, page?.by_check, state.check), [checks, page, state.check]);

  useEffect(() => {
    const label = mode === "visual" ? "Visual Matches" : mode === "candidates" ? "Candidate Matches" : mode === "ocr" ? "OCR Verification" : "Concord Checks";
    document.title = state.q ? `${state.q} · ${label} · Triage · Verso` : `${label} · Triage · Verso`;
  }, [state.q, mode]);

  useEffect(() => {
    if (mode === "findings" && !state.id && list.data?.items.length) go({ id: list.data.items[0].id }, false);
  }, [mode, state.id, list.data, go]);

  const move = (e: KeyboardEvent<HTMLTableSectionElement>) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    const here = (e.target as HTMLElement).closest("tr")?.getAttribute("data-id") || state.id;
    const at = items.findIndex(i => i.id === here), to = items[at + (e.key === "ArrowDown" ? 1 : -1)];
    if (!to) return;
    e.preventDefault(); go({ id: to.id }, false);
    const row = e.currentTarget.querySelector(`[data-id="${CSS.escape(to.id)}"]`) as HTMLElement | null;
    row?.focus({ preventScroll: true }); row?.scrollIntoView({ block: "nearest" });
  };

  const total = page?.total ?? 0;
  const answeredQ = useRef(state.q);
  if (list.data) answeredQ.current = state.q;

  const onMatchSelect = useCallback((id: string) => go({ id }, false), [go]);
  const onMatchPage = useCallback((p: number) => go({ page: p, id: "" }), [go]);

  const visCount = matchCounts.data?.counts_by_kind?.visual_candidate ?? 0;
  const candCount = matchCounts.data?.counts_by_kind?.candidate_match ?? 0;
  const ocrTotal = ocrCounts.data?.summary?.unreviewed ?? ocrCounts.data?.total;
  const activeCheckLabel = state.check ? (checks.find(c => c.slug === state.check)?.name || state.check) : "All Concord findings";

  const stageTitle = mode === "visual"
    ? "Visual Matches"
    : mode === "candidates"
      ? "Candidate Matches"
      : activeCheckLabel;
  const stageLine = mode === "visual"
    ? `${fmt(visCount)} unmerged multi-vector + geometric photo matches awaiting researcher verification`
    : mode === "candidates"
      ? `${fmt(candCount)} unmerged cross-source artist + title matches awaiting researcher verification`
      : summary.error ? "Couldn’t load the totals." : !summary.data || !page ? "Loading…"
        : `${countOf(total, summary.data.findings, "finding", "findings", answeredQ.current)}${!answeredQ.current && !state.check ? ` across ${fmt(checks.length)} checks` : ""}`;

  const searchWhat = mode === "ocr" ? "OCR cards" : mode === "findings" ? "findings" : "candidate matches";

  return (
    <div className="pv">
      <PvHeader
        current={mode === "ocr" ? "ocr" : "review"}
        search={{
          q: state.q,
          what: searchWhat,
          hint: mode === "ocr" ? "card ID, artist, owner, or number" : "title, artist, or number",
          onLive: (q, push) => go({ q, id: "" }, push),
        }}
      />

      <main className="pv-main pv-triage-shell" id="pv-main">
        <aside className="pv-triage-nav" aria-label="Triage queues">
          <div className="pv-triage-group">
            <p className="pv-triage-label">Link Leads</p>
            <a
              href={reviewUrl({ ...EMPTY_REVIEW, mode: "visual" })}
              className={`pv-triage-item${mode === "visual" ? " is-on" : ""}`}
              aria-current={mode === "visual" ? "page" : undefined}
              onClick={e => { e.preventDefault(); go({ mode: "visual", check: "", q: "", id: "", page: 1 }); }}
            >
              <span>Visual Matches</span>
              <b>{fmt(visCount)}</b>
            </a>
            <a
              href={reviewUrl({ ...EMPTY_REVIEW, mode: "candidates" })}
              className={`pv-triage-item${mode === "candidates" ? " is-on" : ""}`}
              aria-current={mode === "candidates" ? "page" : undefined}
              onClick={e => { e.preventDefault(); go({ mode: "candidates", check: "", q: "", id: "", page: 1 }); }}
            >
              <span>Candidate Matches</span>
              <b>{fmt(candCount)}</b>
            </a>
          </div>

          <div className="pv-triage-group">
            <p className="pv-triage-label">Concord Checks</p>
            <a
              href={reviewUrl({ ...EMPTY_REVIEW, mode: "findings" })}
              className={`pv-triage-item${mode === "findings" && !state.check ? " is-on" : ""}`}
              aria-current={mode === "findings" && !state.check ? "page" : undefined}
              onClick={e => { e.preventDefault(); go({ mode: "findings", check: "", id: "", page: 1 }); }}
            >
              <span>All Findings</span>
              {summary.data && <b>{fmt(page?.matched ?? summary.data.findings)}</b>}
            </a>
            {tabs.map(t => (
              <a
                key={t.slug}
                href={reviewUrl({ ...EMPTY_REVIEW, mode: "findings", q: state.q, check: t.slug })}
                className={`pv-triage-item is-sub${mode === "findings" && state.check === t.slug ? " is-on" : ""}`}
                aria-current={mode === "findings" && state.check === t.slug ? "page" : undefined}
                onClick={e => { e.preventDefault(); go({ mode: "findings", check: t.slug, id: "", page: 1 }); }}
              >
                <span>{t.name}</span>
                <b>{fmt(t.count)}</b>
              </a>
            ))}
          </div>

          <div className="pv-triage-group">
            <p className="pv-triage-label">Machine Reading</p>
            <a
              href={reviewUrl({ ...EMPTY_REVIEW, mode: "ocr" })}
              className={`pv-triage-item${mode === "ocr" ? " is-on" : ""}`}
              aria-current={mode === "ocr" ? "page" : undefined}
              onClick={e => { e.preventDefault(); go({ mode: "ocr", check: "", q: "", id: "", page: 1 }); }}
            >
              <span>OCR Verification</span>
              {ocrTotal !== undefined && <b>{fmt(ocrTotal)}</b>}
            </a>
          </div>
        </aside>

        <section className="pv-triage-stage" aria-label="Active triage queue">
          {mode === "ocr" ? (
            <OcrQueuePage embedded externalQ={state.q} />
          ) : (
            <>
              <header className="pv-triage-head">
                <div>
                  <h1 className="pv-triage-h1">{stageTitle}</h1>
                  <p className="pv-sub">{stageLine}</p>
                </div>
              </header>

              {mode === "visual" || mode === "candidates" ? (
                <MatchQueueView
                  key={mode}
                  kind={mode === "visual" ? "visual_candidate" : "candidate_match"}
                  q={state.q}
                  selectedId={state.id}
                  page={state.page}
                  onSelect={onMatchSelect}
                  onPage={onMatchPage}
                />
              ) : (
                <div className="pv-body pv-rev-body">
                  <div className={`pv-table${list.loading && page ? " is-updating" : ""}`}>
                    {list.error ? <Problem what="the findings" retry={list.retry} />
                      : !page ? <div className="pv-skel-block pv-rev-skel" aria-busy="true" aria-label="Loading"><i style={{ width: "70%" }} /><i style={{ width: "90%" }} /><i style={{ width: "60%" }} /></div>
                      : total === 0 ? <Empty title="No findings" text={state.q ? `No finding matches “${state.q}”${state.check ? " under this check" : ""}. The records themselves may still hold it.` : "This check found nothing."}
                        actions={[...(state.q ? [{ label: `Search records for “${state.q}”`, href: findUrl({ ...EMPTY_FIND, q: state.q }) }] : []), { label: "All findings", onClick: () => go({ ...EMPTY_REVIEW }) }]} />
                      : <table className="pv-rev-table">
                        <thead><tr><th>Title</th><th>Finding</th></tr></thead>
                        <tbody onKeyDown={move}>{items.map(i => <tr key={i.id} data-id={i.id} tabIndex={0} className={i.id === state.id ? "is-cur" : undefined} aria-current={i.id === state.id ? "true" : undefined}
                          onClick={() => go({ id: i.id }, false)} onKeyDown={e => { if (e.key === "Enter") go({ id: i.id }, false); }}>
                          <td className="pv-title">{i.title || "Untitled"}<small>{i.artist || "Artist not recorded"}</small></td>
                          <td>{plainWords(i.summary)}{!state.check && <small>{checkName(i.check, summary.data?.checks)}</small>}</td>
                        </tr>)}</tbody>
                      </table>}
                    {page && total > 0 && <Foot from={offset + 1} to={Math.min(offset + REVIEW_PAGE, total)} total={total}
                      onPrev={state.page > 1 ? () => go({ page: state.page - 1, id: "" }) : undefined} onNext={offset + REVIEW_PAGE < total ? () => go({ page: state.page + 1, id: "" }) : undefined} />}
                  </div>
                  {state.id && <Detail key={state.id} id={state.id} />}
                </div>
              )}
            </>
          )}
        </section>
      </main>
    </div>
  );
}
