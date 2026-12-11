/**
 * Unified Triage Desk (/provenance/review & /provenance/ocr-queue).
 *
 * Museum-grade curatorial workbench uniting Link Correspondences, Concord
 * Provenance Checks, and Archival OCR Verification. On wide viewports a quiet
 * left index rail organizes queues; below 1180px it collapses cleanly into a
 * single native queue selector (zero wrapped walls of links or clipped rows),
 * and below 920px lists transition into full-width study sheets with Back +
 * Prev/Next stepping.
 */
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { AtlasApiError, provenance, type Finding, type FindingDecision, type FindingImage, type FindingSide, type FindingsPage, type FindingsSummary, type MatchQueuePage, type TriageMyActivity } from "../api";
import { fmt, works, type OcrQueueAnswer } from "../provenanceWorks";
import { useLoad } from "../useLoad";
import { openAuthModal, useAuth } from "./authStore";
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

const FINDING_DECISION_LABEL: Record<FindingDecision, string> = {
  unreviewed: "Unreviewed",
  confirmed: "Confirmed",
  needs_research: "Needs research",
  not_applicable: "Not applicable",
};

const FINDING_STATUS_TABS: { key: "all" | FindingDecision; label: string }[] = [
  { key: "all", label: "All" },
  { key: "unreviewed", label: "Unreviewed" },
  { key: "confirmed", label: "Confirmed" },
  { key: "needs_research", label: "Needs research" },
  { key: "not_applicable", label: "Not applicable" },
];

const FINDING_DOT_CLASS: Record<FindingDecision, string> = {
  unreviewed: "unreviewed",
  confirmed: "verified",
  needs_research: "disputed",
  not_applicable: "rejected",
};

const QUEUE_KIND_LABEL: Record<string, string> = {
  visual_candidate: "Image Match",
  candidate_match: "Record Match",
  finding: "Provenance Check",
  ocr: "OCR Verification",
};

const SHORT_CHECK_LABEL: Record<string, string> = {
  "museum-war-gap": "Museum war gaps",
  "knoedler-wartime": "Knoedler wartime",
  "war-gap": "War ownership gaps",
  "number": "MNR Munich numbers",
  "ledger-dates": "Ledger dates",
  "ledger-price": "Ledger prices",
  "kind": "Object type",
  "size": "Dimensions",
  "artist": "Artist attribution",
};

const FULL_CHECK_LABEL: Record<string, string> = {
  "museum-war-gap": "Museum Provenance Gaps (1933–1945)",
  "knoedler-wartime": "Knoedler Wartime Transfers (1933–1945)",
  "war-gap": "War-Era Ownership Gaps",
  "number": "Munich Numbers on French Notices",
  "ledger-dates": "Dealer Dates Against Ledger",
  "ledger-price": "Dealer Prices Against Ledger",
  "kind": "Object Type Discrepancies",
  "size": "Dimension Discrepancies",
  "artist": "Artist Attribution Discrepancies",
};

const shortLabel = (slug: string, fallback: string) => SHORT_CHECK_LABEL[slug] || fallback;
const fullLabel = (slug: string, fallback: string) => FULL_CHECK_LABEL[slug] || fallback;

const Picture = ({ image }: { image: FindingImage }) => {
  const rawUrl = image.url || "";
  const src = image.file
    ? provenance.imageUrl(image.file)
    : rawUrl.startsWith("https://www.artic.edu/")
      ? `/api/atlas/provenance/ext-image?url=${encodeURIComponent(rawUrl)}`
      : rawUrl;
  if (!src) return null;
  return <figure className="pv-plate-mat pv-rev-picture">
    <a href={rawUrl || src} target="_blank" rel="noreferrer" title="Inspect full-resolution plate"><img src={src} alt={image.caption} loading="lazy" /></a>
    <figcaption>{[image.caption, image.source, image.rights].filter(Boolean).join(" · ")}</figcaption>
  </figure>;
};

function Side({ side, openText }: { side: FindingSide; openText: boolean }) {
  const images = side.images || [];
  const quotes = side.quotes || [];
  const facts = side.facts || [];
  const steps = side.steps || [];
  const cards = side.cards || [];
  const others = side.others || [];
  return <section className="pv-rev-side">
    <h3 className="pv-plate-label">{side.label}</h3>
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
        {c.size_text && <div><dt>Dimensions</dt><dd>{c.size_text}</dd></div>}
        {c.depot && <div><dt>Depot</dt><dd>{c.depot}</dd></div>}
        <div><dt>Series</dt><dd>{c.series}</dd></div>
      </dl>
      {(c.images || []).slice(0, 1).map(i => <Picture key={i.file} image={i} />)}
      {c.text && <details className="pv-rev-text" open={openText}><summary>Transcription</summary><pre>{c.text}</pre></details>}
    </div>)}
    {others.length > 0 && <ul className="pv-list">{others.map(o => <li key={o.ref}><a href={o.url} target="_blank" rel="noreferrer">{o.title || o.ref}</a><small>{o.label}</small></li>)}</ul>}
  </section>;
}

function Detail({
  id,
  onBack,
  position,
  total,
  onPrev,
  onNext,
  onReviewed,
}: {
  id: string;
  onBack: () => void;
  position: number;
  total: number;
  onPrev?: () => void;
  onNext?: () => void;
  onReviewed?: () => void;
}) {
  const auth = useAuth();
  const [reloadNonce, setReloadNonce] = useState(0);
  const load = useLoad<Finding>(`review|${id}|${reloadNonce}`, s => provenance.finding(id, s));
  const { items: caseItems, workspaces, activeWorkspaceId } = useCaseStore();
  const activeWsName = workspaces.find(w => w.id === activeWorkspaceId)?.name;
  const f = load.data;
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const fNote = f?.review?.note ?? "";
  useEffect(() => {
    setNote(fNote);
    setFeedback(null);
  }, [id, fNote]);

  const needsSignIn = auth.aiRequiresLogin && !auth.authenticated;
  const record = f ? recordIdOf(f.artifact) : "";
  const records = f ? recordsOf(f) : [];
  const pinned = record ? caseItems.some(i => i.key === record || i.ids.includes(record)) : false;
  const wsLabel = activeWsName ? `“${activeWsName}”` : "Workspace";
  const chkName = f?.check_info?.name || f?.check || "Finding";
  const askHref = f ? `/provenance/ask?q=${encodeURIComponent(`Explain the discrepancy "${chkName}" for "${f.title || record}" (${record || f.id}) and cite both sides.`)}` : "";
  const curDecision: FindingDecision = f?.review?.decision || "unreviewed";

  const submitFindingDecision = async (decision: FindingDecision) => {
    if (!f || saving) return;
    if (needsSignIn) {
      openAuthModal("Sign in with a free Verso account to record provenance check determinations.");
      return;
    }
    setSaving(true);
    setFeedback(null);
    try {
      const res = await provenance.decideFinding(f.id, { decision, note: note.trim() });
      const who = res.review.reviewer ? ` by ${res.review.reviewer}` : "";
      setFeedback({ kind: "ok", text: `Marked ${FINDING_DECISION_LABEL[decision].toLowerCase()}${who}.` });
      setReloadNonce(n => n + 1);
      onReviewed?.();
    } catch (err) {
      if (err instanceof AtlasApiError && err.status === 401) {
        openAuthModal("Sign in with a free Verso account to record provenance check determinations.");
      }
      setFeedback({ kind: "err", text: err instanceof Error ? err.message : String(err) });
    } finally {
      setSaving(false);
    }
  };

  return <aside className="pv-split-detail" aria-label="Finding">
    <div className="pv-study">
      <div className="pv-study-nav">
        <button type="button" className="pv-back-btn" onClick={onBack}>← Index</button>
        <span className="pv-colophon">{chkName}</span>
        <div className="pv-stepper">
          {position > 0 && <span className="pv-stepper-pos">{position} / {fmt(total)}</span>}
          <button type="button" className="pv-btn" disabled={!onPrev} onClick={onPrev}>‹ Prev</button>
          <button type="button" className="pv-btn" disabled={!onNext} onClick={onNext}>Next ›</button>
        </div>
      </div>

      {load.missing ? <p className="pv-empty-line">This finding is not in the current data release.</p>
        : load.error ? <p className="pv-problem pv-problem-flush" role="alert">Couldn’t load this finding. <button type="button" className="pv-link" onClick={load.retry}>Retry</button></p>
        : !f ? <div className="pv-skel-block" aria-busy="true" aria-label="Loading"><i style={{ width: "60%" }} /><i style={{ width: "90%" }} /><i style={{ width: "80%" }} /><i style={{ width: "50%" }} /></div>
        : <>
          <div className="pv-study-title-row">
            <h2 className="pv-study-title">{f.title || "Untitled"}</h2>
            <span className={`pv-dot-status is-${FINDING_DOT_CLASS[curDecision]}`}>
              <i aria-hidden="true" />
              {FINDING_DECISION_LABEL[curDecision]}
            </span>
          </div>
          <p className="pv-plate-byline">{f.artist || "Artist not recorded"}</p>
          <p className="pv-rev-summary">{plainWords(f.summary)}</p>
          <div className="pv-study-bar">
            {record && <a className="pv-btn is-primary" href={fileUrl(record)}>Open dossier</a>}
            {records.length > 1 && <a className="pv-btn" href={compareUrl({ ids: records.slice(0, 6), view: "fields", differ: false })}>Compare {Math.min(6, records.length)}</a>}
            {record && <button type="button" className={`pv-btn${pinned ? " is-pinned" : ""}`} onClick={() => pinned ? void removeFromCase(record) : void pinToCase({ id: record, title: f.title || record, artist: f.artist || "", kind: chkName })}>{pinned ? `Saved in ${wsLabel}` : `Save to ${wsLabel}`}</button>}
            {askHref && <a className="pv-btn" href={askHref}>Ask about finding</a>}
          </div>
          {f.window && openYears(f.window) && <p className="pv-meta">Undocumented interval: {openYears(f.window)} · checked {f.window.from}–{f.window.to}</p>}
          <div className={`pv-rev-sides${(f.sides || []).length > 1 ? " is-two" : ""}`}>{(f.sides || []).map((s, i) => <Side key={i} side={s} openText={f.check === "number-artist"} />)}</div>
          {f.note && <p className="pv-rev-note">{plainWords(f.note)}</p>}

          <section className="pv-verdict" aria-label="Provenance check triage">
            <div className="pv-verdict-head">
              <div>
                <h3>Curatorial triage</h3>
                <p>
                  {f.review?.reviewer
                    ? `Last marked ${FINDING_DECISION_LABEL[curDecision].toLowerCase()} by ${f.review.reviewer}${f.review.updated_at ? ` · ${new Date(f.review.updated_at).toLocaleDateString()}` : ""}.`
                    : "Record whether this gap or discrepancy warrants follow-up archival inquiry."}
                </p>
              </div>
              {auth.authenticated && auth.user && (
                <span className="pv-reviewer-chip">
                  Recording as <strong>{auth.user.display_name}</strong>
                </span>
              )}
            </div>
            {needsSignIn ? (
              <div className="pv-triage-gate">
                <p>Browsing is open to everyone. Sign in with a free Verso account to triage checks under your name and keep a personal log.</p>
                <button
                  type="button"
                  className="pv-btn is-primary"
                  onClick={() => openAuthModal("Sign in to record curatorial determinations under your account.")}
                >
                  Sign in to record triage
                </button>
              </div>
            ) : (
              <>
                <div className="pv-verdict-inputs">
                  <input
                    type="text"
                    className="pv-mq-input"
                    placeholder="Working note — archival query needed, catalogue ref, or resolution (optional)"
                    value={note}
                    onChange={e => setNote(e.target.value)}
                    maxLength={1000}
                  />
                </div>
                <div className="pv-verdict-actions">
                  <button type="button" className="pv-btn is-primary" disabled={saving} onClick={() => void submitFindingDecision("confirmed")}>
                    Confirm finding
                  </button>
                  <button type="button" className="pv-btn" disabled={saving} onClick={() => void submitFindingDecision("needs_research")}>
                    Needs archival research
                  </button>
                  <button type="button" className="pv-btn" disabled={saving} onClick={() => void submitFindingDecision("not_applicable")}>
                    Not applicable
                  </button>
                  {curDecision !== "unreviewed" && (
                    <button type="button" className="pv-link" disabled={saving} onClick={() => void submitFindingDecision("unreviewed")}>
                      Reset
                    </button>
                  )}
                </div>
              </>
            )}
            {feedback && <p className={`pv-verdict-note is-${feedback.kind}`} role="status">{feedback.text}</p>}
          </section>

          {f.related && f.related.length > 0 && <>
            <h3 className="pv-h3">Related findings</h3>
            <ul className="pv-list">{f.related.map(r => <li key={r.finding}><a href={reviewUrl({ ...EMPTY_REVIEW, id: r.finding })}>{r.text}</a><small>{r.note}</small></li>)}</ul>
          </>}
          {f.check_info && <div className="pv-check-colophon">
            <h3>Methodology</h3>
            <p>{[f.check_info.question, f.check_info.asked ? `${decidedLine(f.check_info)}.` : "", plainWords(f.check_info.caution || "")].filter(Boolean).join(" ")}</p>
          </div>}
        </>}
    </div>
  </aside>;
}

function MyActivityView({
  activity,
  loading,
  onJump,
}: {
  activity: TriageMyActivity | null;
  loading: boolean;
  onJump: (next: Partial<ReviewState>) => void;
}) {
  const auth = useAuth();
  if (!auth.authenticated) {
    return (
      <div className="pv-activity-empty">
        <h2>Sign in to track your curatorial review log</h2>
        <p className="pv-sub">
          Every match determination, provenance check note, and OCR correction you record is attributed to your account and gathered here alongside your saved Workspaces.
        </p>
        <p style={{ marginTop: 14 }}>
          <button
            type="button"
            className="pv-btn is-primary"
            onClick={() => openAuthModal("Sign in to track your curatorial determinations and Workspaces.")}
          >
            Sign in or create account
          </button>
        </p>
      </div>
    );
  }
  if (loading && !activity) {
    return (
      <div className="pv-skel-block pv-rev-skel" aria-busy="true" aria-label="Loading activity">
        <i style={{ width: "60%" }} />
        <i style={{ width: "85%" }} />
        <i style={{ width: "70%" }} />
      </div>
    );
  }
  const counts = activity?.counts ?? { visual_candidate: 0, candidate_match: 0, finding: 0, ocr: 0, total: 0 };
  const recent = activity?.recent ?? [];
  return (
    <div className="pv-activity-shell">
      <div className="pv-activity-stats">
        <button type="button" className="pv-activity-stat" onClick={() => onJump({ mode: "visual", id: "", page: 1 })}>
          <span>Image Matches</span>
          <strong>{fmt(counts.visual_candidate)}</strong>
        </button>
        <button type="button" className="pv-activity-stat" onClick={() => onJump({ mode: "candidates", id: "", page: 1 })}>
          <span>Record Matches</span>
          <strong>{fmt(counts.candidate_match)}</strong>
        </button>
        <button type="button" className="pv-activity-stat" onClick={() => onJump({ mode: "findings", check: "", id: "", page: 1 })}>
          <span>Provenance Checks</span>
          <strong>{fmt(counts.finding)}</strong>
        </button>
        <button type="button" className="pv-activity-stat" onClick={() => onJump({ mode: "ocr", id: "", page: 1 })}>
          <span>OCR Cards</span>
          <strong>{fmt(counts.ocr)}</strong>
        </button>
      </div>

      {recent.length === 0 ? (
        <Empty
          title="No determinations recorded yet"
          text="Start with Image Matches, Record Matches, Provenance Checks, or OCR Verification — everything you review appears here."
          actions={[
            { label: "Review Image Matches", onClick: () => onJump({ mode: "visual", id: "", page: 1 }) },
            { label: "Review Provenance Checks", onClick: () => onJump({ mode: "findings", check: "", id: "", page: 1 }) },
          ]}
        />
      ) : (
        <table className="pv-rev-table pv-activity-table">
          <thead>
            <tr>
              <th>Queue</th>
              <th>Item</th>
              <th>Decision</th>
              <th>Note</th>
              <th>Date</th>
            </tr>
          </thead>
          <tbody>
            {recent.map(ev => {
              const targetMode: ReviewMode =
                ev.queue_kind === "visual_candidate"
                  ? "visual"
                  : ev.queue_kind === "candidate_match"
                    ? "candidates"
                    : ev.queue_kind === "ocr"
                      ? "ocr"
                      : "findings";
              return (
                <tr
                  key={ev.id}
                  tabIndex={0}
                  onClick={() => {
                    if (ev.queue_kind === "ocr") {
                      window.location.href = fileUrl(ev.target_id);
                    } else {
                      onJump({ mode: targetMode, id: ev.target_id, check: "", page: 1 });
                    }
                  }}
                >
                  <td><span className="pv-mono-id">{QUEUE_KIND_LABEL[ev.queue_kind] || ev.queue_kind}</span></td>
                  <td className="pv-title">
                    {ev.title || ev.target_id}
                    {ev.artist && <small>{ev.artist}</small>}
                  </td>
                  <td>
                    <span className={`pv-dot-status is-${ev.decision === "confirmed" || ev.decision === "verified" || ev.decision === "corrected" ? "verified" : ev.decision === "disputed" || ev.decision === "needs_research" || ev.decision === "flagged" ? "disputed" : ev.decision === "rejected" || ev.decision === "not_applicable" ? "rejected" : "unreviewed"}`}>
                      <i aria-hidden="true" />
                      {ev.decision.replace(/_/g, " ")}
                    </span>
                  </td>
                  <td>{ev.note || <span className="pv-meta">—</span>}</td>
                  <td className="pv-mono-id">{ev.created_at ? new Date(ev.created_at).toLocaleDateString() : ""}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </div>
  );
}

export function ReviewPage({ initialMode }: { initialMode?: ReviewMode } = {}) {
  const auth = useAuth();
  const [state, setState] = useState<ReviewState>(() => {
    const parsed = parseReview(location.search);
    if (initialMode && !parsed.mode) return { ...parsed, mode: initialMode };
    return parsed;
  });
  const [narrowFindingOpen, setNarrowFindingOpen] = useState(false);
  const [findingStatus, setFindingStatus] = useState<"all" | FindingDecision>("all");
  const [findingMine, setFindingMine] = useState(false);
  const [activityNonce, setActivityNonce] = useState(0);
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
  const matchCounts = useLoad<MatchQueuePage>(`match-queue-counts|${activityNonce}`, s => provenance.matchQueue({ kind: "all", decision: "all", q: "", offset: 0, limit: 1 }, s));
  const ocrCounts = useLoad<OcrQueueAnswer>(`triage-ocr-counts|${activityNonce}`, s => works.ocrQueue({ status: "unreviewed", q: "", offset: 0, limit: 1 }, s));
  const myActivity = useLoad<TriageMyActivity>(
    auth.authenticated ? `triage-my-activity|${auth.user?.id || ""}|${activityNonce}` : null,
    s => provenance.triageActivity(s),
  );

  const offset = (state.page - 1) * REVIEW_PAGE;
  const list = useLoad<FindingsPage>(
    mode === "findings" ? `review-list|${state.check}|${findingStatus}|${findingMine ? 1 : 0}|${state.q}|${offset}|${activityNonce}` : null,
    s => provenance.findings({
      check: state.check,
      q: state.q,
      status: findingStatus === "all" ? "" : findingStatus,
      mine: findingMine ? 1 : undefined,
      offset,
      limit: REVIEW_PAGE,
    }, s),
  );
  const page = list.data ?? list.previous;
  const items = useMemo(() => page?.items || [], [page]);
  const checks = useMemo(() => checkTabs(summary.data), [summary.data]);
  const tabs = useMemo(() => tabsFor(checks, page?.by_check, state.check), [checks, page, state.check]);

  useEffect(() => {
    const label =
      mode === "visual"
        ? "Image Matches"
        : mode === "candidates"
          ? "Record Matches"
          : mode === "ocr"
            ? "OCR Verification"
            : mode === "activity"
              ? "My Triage Activity"
              : "Provenance Checks";
    document.title = state.q ? `${state.q} · ${label} · Verso` : `${label} · Verso`;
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
  const bumpActivity = useCallback(() => setActivityNonce(n => n + 1), []);

  const visCount = matchCounts.data?.counts_by_kind?.visual_candidate ?? 0;
  const candCount = matchCounts.data?.counts_by_kind?.candidate_match ?? 0;
  const ocrTotal = ocrCounts.data?.summary?.unreviewed ?? ocrCounts.data?.total;
  const myTotal = myActivity.data?.counts?.total ?? 0;
  const activeCheckObj = state.check ? checks.find(c => c.slug === state.check) : undefined;
  const activeCheckLabel = activeCheckObj ? fullLabel(activeCheckObj.slug, activeCheckObj.name) : "All Provenance Checks";

  const stageTitle = mode === "visual"
    ? "Image Matches"
    : mode === "candidates"
      ? "Record Matches"
      : mode === "activity"
        ? "My Triage Activity"
        : activeCheckLabel;
  const stageLine = mode === "visual"
    ? "Cross-museum and archival photo matches ranked by visual geometry. Review before linking."
    : mode === "candidates"
      ? "Records in different archives that may describe the same work — forced sales, museum holdings, and dealer ledgers."
      : mode === "activity"
        ? auth.authenticated && auth.user
          ? `Determinations recorded under ${auth.user.display_name} (${auth.user.email}).`
          : "Sign in to view your recorded determinations."
        : summary.error ? "Couldn’t load totals." : !summary.data || !page ? "Loading…"
          : `${countOf(total, summary.data.findings, "record", "records", answeredQ.current)}${!answeredQ.current && !state.check ? ` across ${fmt(checks.length)} checks` : ""}`;

  const pickerValue = mode === "visual" ? "visual" : mode === "candidates" ? "candidates" : mode === "ocr" ? "ocr" : mode === "activity" ? "activity" : `check:${state.check}`;
  const onPickQueue = (val: string) => {
    setNarrowFindingOpen(false);
    if (val === "visual" || val === "candidates" || val === "ocr" || val === "activity") {
      go({ mode: val, check: "", q: "", id: "", page: 1 });
    } else if (val.startsWith("check:")) {
      go({ mode: "findings", check: val.slice(6), id: "", page: 1 });
    }
  };

  const activeFindingIdx = items.findIndex(i => i.id === state.id);
  const searchWhat = mode === "ocr" ? "OCR cards" : mode === "findings" ? "provenance checks" : "correspondences";
  const byDec = page?.by_decision;

  return (
    <div className="pv">
      <PvHeader
        current={mode === "ocr" ? "ocr" : "review"}
        search={{
          q: state.q,
          what: searchWhat,
          hint: mode === "ocr" ? "card ID, artist, owner, or number" : "title, artist, or catalogue number",
          onLive: (q, push) => go({ q, id: "" }, push),
        }}
      />

      <main className="pv-main pv-triage-shell" id="pv-main">
        <aside className="pv-triage-nav" aria-label="Review queues">
          <div className="pv-triage-group pv-triage-user-group">
            <p className="pv-triage-label">Your Desk</p>
            {auth.authenticated && auth.user ? (
              <>
                <div className="pv-triage-user-card">
                  <strong>{auth.user.display_name}</strong>
                  <span>{auth.user.email}</span>
                </div>
                <a
                  href={reviewUrl({ ...EMPTY_REVIEW, mode: "activity" })}
                  className={`pv-triage-item${mode === "activity" ? " is-on" : ""}`}
                  aria-current={mode === "activity" ? "page" : undefined}
                  onClick={e => { e.preventDefault(); go({ mode: "activity", check: "", q: "", id: "", page: 1 }); }}
                >
                  <span>My Activity</span>
                  <b>{fmt(myTotal)}</b>
                </a>
              </>
            ) : (
              <div className="pv-triage-guest-note">
                <p>Browsing openly. Sign in to record determinations and track your review log.</p>
                <button
                  type="button"
                  className="pv-btn pv-btn-sm"
                  onClick={() => openAuthModal("Sign in with a free Verso account to record determinations and track your review history.")}
                >
                  Sign in
                </button>
              </div>
            )}
          </div>

          <div className="pv-triage-group">
            <p className="pv-triage-label">Matches</p>
            <a
              href={reviewUrl({ ...EMPTY_REVIEW, mode: "visual" })}
              className={`pv-triage-item${mode === "visual" ? " is-on" : ""}`}
              aria-current={mode === "visual" ? "page" : undefined}
              onClick={e => { e.preventDefault(); go({ mode: "visual", check: "", q: "", id: "", page: 1 }); }}
            >
              <span>Image Matches</span>
              <b>{fmt(visCount)}</b>
            </a>
            <a
              href={reviewUrl({ ...EMPTY_REVIEW, mode: "candidates" })}
              className={`pv-triage-item${mode === "candidates" ? " is-on" : ""}`}
              aria-current={mode === "candidates" ? "page" : undefined}
              onClick={e => { e.preventDefault(); go({ mode: "candidates", check: "", q: "", id: "", page: 1 }); }}
            >
              <span>Record Matches</span>
              <b>{fmt(candCount)}</b>
            </a>
          </div>

          <div className="pv-triage-group">
            <p className="pv-triage-label">Provenance Checks</p>
            <a
              href={reviewUrl({ ...EMPTY_REVIEW, mode: "findings" })}
              className={`pv-triage-item${mode === "findings" && !state.check ? " is-on" : ""}`}
              aria-current={mode === "findings" && !state.check ? "page" : undefined}
              onClick={e => { e.preventDefault(); setNarrowFindingOpen(false); go({ mode: "findings", check: "", id: "", page: 1 }); }}
            >
              <span>All Checks</span>
              {summary.data && <b>{fmt(page?.matched ?? summary.data.findings)}</b>}
            </a>
            {tabs.map(t => (
              <a
                key={t.slug}
                href={reviewUrl({ ...EMPTY_REVIEW, mode: "findings", q: state.q, check: t.slug })}
                className={`pv-triage-item is-sub${mode === "findings" && state.check === t.slug ? " is-on" : ""}`}
                aria-current={mode === "findings" && state.check === t.slug ? "page" : undefined}
                onClick={e => { e.preventDefault(); setNarrowFindingOpen(false); go({ mode: "findings", check: t.slug, id: "", page: 1 }); }}
              >
                <span>{shortLabel(t.slug, t.name)}</span>
                <b>{fmt(t.count)}</b>
              </a>
            ))}
          </div>

          <div className="pv-triage-group">
            <p className="pv-triage-label">Archival Scans</p>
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

        <section className="pv-triage-stage" aria-label="Active queue">
          <div className="pv-triage-picker-bar">
            <label className="pv-picker-wrap">
              <span>Queue</span>
              <select
                className="pv-triage-picker"
                value={pickerValue}
                onChange={e => onPickQueue(e.target.value)}
                aria-label="Select curatorial queue"
              >
                {auth.authenticated && (
                  <optgroup label="Your Desk">
                    <option value="activity">My Activity ({fmt(myTotal)})</option>
                  </optgroup>
                )}
                <optgroup label="Matches">
                  <option value="visual">Image Matches ({fmt(visCount)})</option>
                  <option value="candidates">Record Matches ({fmt(candCount)})</option>
                </optgroup>
                <optgroup label="Provenance Checks">
                  <option value="check:">All Checks ({fmt(page?.matched ?? summary.data?.findings ?? 0)})</option>
                  {tabs.map(t => (
                    <option key={t.slug} value={`check:${t.slug}`}>
                      {shortLabel(t.slug, t.name)} ({fmt(t.count)})
                    </option>
                  ))}
                </optgroup>
                <optgroup label="Archival Scans">
                  <option value="ocr">OCR Verification ({ocrTotal !== undefined ? fmt(ocrTotal) : "…"})</option>
                </optgroup>
              </select>
            </label>
          </div>

          {mode === "ocr" ? (
            <OcrQueuePage embedded externalQ={state.q} onReviewed={bumpActivity} />
          ) : (
            <>
              <header className="pv-triage-head">
                <div>
                  <h1 className="pv-triage-h1">{stageTitle}</h1>
                  <p className="pv-sub">{stageLine}</p>
                </div>
              </header>

              {mode === "activity" ? (
                <MyActivityView
                  activity={myActivity.data ?? myActivity.previous ?? null}
                  loading={myActivity.loading}
                  onJump={next => go(next)}
                />
              ) : mode === "visual" || mode === "candidates" ? (
                <MatchQueueView
                  key={mode}
                  kind={mode === "visual" ? "visual_candidate" : "candidate_match"}
                  q={state.q}
                  selectedId={state.id}
                  page={state.page}
                  onSelect={onMatchSelect}
                  onPage={onMatchPage}
                  onReviewed={bumpActivity}
                />
              ) : (
                <>
                  <div className="pv-filter-strip" role="tablist" aria-label="Filter provenance checks by triage status">
                    {FINDING_STATUS_TABS.map(tab => {
                      const cnt =
                        tab.key === "all"
                          ? (byDec ? byDec.unreviewed + byDec.confirmed + byDec.needs_research + byDec.not_applicable : total)
                          : (byDec?.[tab.key] ?? 0);
                      return (
                        <button
                          key={tab.key}
                          type="button"
                          role="tab"
                          aria-selected={findingStatus === tab.key && !findingMine}
                          className={`pv-filter-tab${findingStatus === tab.key && !findingMine ? " is-on" : ""}`}
                          onClick={() => {
                            setFindingStatus(tab.key);
                            setFindingMine(false);
                            setNarrowFindingOpen(false);
                            go({ page: 1, id: "" });
                          }}
                        >
                          <span>{tab.label}</span>
                          {byDec && <em>{fmt(cnt)}</em>}
                        </button>
                      );
                    })}
                    {auth.authenticated && (
                      <button
                        type="button"
                        role="tab"
                        aria-selected={findingMine}
                        className={`pv-filter-tab${findingMine ? " is-on" : ""}`}
                        onClick={() => {
                          setFindingMine(v => !v);
                          setFindingStatus("all");
                          setNarrowFindingOpen(false);
                          go({ page: 1, id: "" });
                        }}
                      >
                        <span>My reviews</span>
                      </button>
                    )}
                  </div>

                  <div className={`pv-split${narrowFindingOpen ? " is-detail" : ""}`}>
                    <div className={`pv-split-list${list.loading && page ? " is-updating" : ""}`}>
                      {list.error ? <Problem what="the findings" retry={list.retry} />
                        : !page ? <div className="pv-skel-block pv-rev-skel" aria-busy="true" aria-label="Loading"><i style={{ width: "70%" }} /><i style={{ width: "90%" }} /><i style={{ width: "60%" }} /></div>
                        : total === 0 ? <Empty title="No findings" text={findingMine ? "You have not triaged any provenance checks yet." : state.q ? `No finding matches “${state.q}”${state.check ? " under this check" : ""}.` : "No findings match the current filter."}
                          actions={[...(state.q ? [{ label: `Search Explore for “${state.q}”`, href: findUrl({ ...EMPTY_FIND, q: state.q }) }] : []), { label: "Show all", onClick: () => { setFindingStatus("all"); setFindingMine(false); go({ ...EMPTY_REVIEW }); } }]} />
                        : <table className="pv-rev-table">
                          <thead><tr><th>Work</th><th>Note</th></tr></thead>
                          <tbody onKeyDown={move}>{items.map(i => {
                            const dec = i.decision || "unreviewed";
                            return <tr key={i.id} data-id={i.id} tabIndex={0} className={i.id === state.id ? "is-cur" : undefined} aria-current={i.id === state.id ? "true" : undefined}
                              onClick={() => { go({ id: i.id }, false); setNarrowFindingOpen(true); }} onKeyDown={e => { if (e.key === "Enter") { go({ id: i.id }, false); setNarrowFindingOpen(true); } }}>
                              <td className="pv-title">
                                {i.title || "Untitled"}
                                <small>{i.artist || "Artist not recorded"}</small>
                              </td>
                              <td>
                                {plainWords(i.summary)}
                                <small className="pv-rev-row-meta">
                                  {!state.check && <span>{checkName(i.check, summary.data?.checks)}</span>}
                                  {dec !== "unreviewed" && (
                                    <span className={`pv-dot-status is-${FINDING_DOT_CLASS[dec]}`}>
                                      <i aria-hidden="true" />
                                      {FINDING_DECISION_LABEL[dec]}{i.reviewer ? ` · ${i.reviewer}` : ""}
                                    </span>
                                  )}
                                </small>
                              </td>
                            </tr>;
                          })}</tbody>
                        </table>}
                      {page && total > 0 && <Foot from={offset + 1} to={Math.min(offset + REVIEW_PAGE, total)} total={total}
                        onPrev={state.page > 1 ? () => go({ page: state.page - 1, id: "" }) : undefined} onNext={offset + REVIEW_PAGE < total ? () => go({ page: state.page + 1, id: "" }) : undefined} />}
                    </div>
                    {state.id && (
                      <Detail
                        key={state.id}
                        id={state.id}
                        onBack={() => setNarrowFindingOpen(false)}
                        position={activeFindingIdx >= 0 ? offset + activeFindingIdx + 1 : 0}
                        total={total}
                        onPrev={activeFindingIdx > 0 ? () => go({ id: items[activeFindingIdx - 1].id }, false) : undefined}
                        onNext={activeFindingIdx >= 0 && activeFindingIdx < items.length - 1 ? () => go({ id: items[activeFindingIdx + 1].id }, false) : undefined}
                        onReviewed={bumpActivity}
                      />
                    )}
                  </div>
                </>
              )}
            </>
          )}
        </section>
      </main>
    </div>
  );
}
