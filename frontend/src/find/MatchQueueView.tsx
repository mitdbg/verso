/**
 * Visual & Candidate Correspondences — Curatorial Review Workspace.
 *
 * Gallery-grade side-by-side inspection for archival photographs and catalogued
 * works. Zero pill soup, zero opaque scores, zero ML jargon on the primary
 * surface. Cleanly adapts from wide desktop split-pane to full-width
 * master-detail with Prev/Next stepping on narrower viewports.
 */
import { useCallback, useEffect, useMemo, useState, type KeyboardEvent } from "react";
import { provenance, type MatchDecision, type MatchKind, type MatchQueueItem, type MatchQueuePage, type MatchQueueSide } from "../api";
import { fmt } from "../provenanceWorks";
import { useLoad } from "../useLoad";
import { compareUrl } from "./compareModel";
import { Empty, Foot, Problem } from "./parts";
import { fileUrl } from "./recordModel";
import { pinToCase, removeFromCase, useCaseStore } from "./caseStore";

const DECISION_TABS: { key: "all" | MatchDecision; label: string }[] = [
  { key: "all", label: "All" },
  { key: "unreviewed", label: "Unreviewed" },
  { key: "verified", label: "Verified" },
  { key: "disputed", label: "Disputed" },
  { key: "rejected", label: "Dismissed" },
];

const DECISION_LABEL: Record<MatchDecision, string> = {
  unreviewed: "Unreviewed",
  verified: "Verified",
  disputed: "Disputed",
  rejected: "Dismissed",
};

const PAGE_SIZE = 30;
const REVIEWER_KEY = "verso:match-reviewer";

function colophonLine(item: MatchQueueItem): string {
  if (item.link_type === "visual_candidate") {
    const m = /^inliers:(\d+)$/.exec(item.identifier_value || "");
    const geom = m ? `${m[1]} matched geometric features` : "Visual correspondence";
    return `${geom} · ${DECISION_LABEL[item.decision]}${item.akmon_synced ? " · Recorded in Akmon" : ""}`;
  }
  const basis = item.identifier_value ? `Shared artist & title (${item.identifier_value})` : "Shared artist & title";
  return `${basis} · ${DECISION_LABEL[item.decision]}${item.akmon_synced ? " · Recorded in Akmon" : ""}`;
}

function Plate({ side, plateLabel }: { side: MatchQueueSide; plateLabel: string }) {
  return (
    <article className="pv-plate">
      <header className="pv-plate-head">
        <span className="pv-plate-label">{plateLabel}</span>
        <span className="pv-plate-kind">{side.kind_label || side.kind}</span>
      </header>
      {side.picture_file && (
        <figure className="pv-plate-mat">
          <a
            href={provenance.imageUrl(side.picture_file)}
            target="_blank"
            rel="noreferrer"
            title="Inspect full-resolution plate"
          >
            <img src={provenance.imageUrl(side.picture_file)} alt={side.title} loading="lazy" />
          </a>
        </figure>
      )}
      <div className="pv-plate-caption">
        <h3 className="pv-plate-title">
          <a href={fileUrl(side.id)}>{side.title || side.id}</a>
        </h3>
        <p className="pv-plate-byline">
          {side.artist || "Unattributed"}
          {side.source?.name ? ` — ${side.source.name}` : ""}
        </p>
        <p className="pv-plate-links">
          <span className="pv-mono-id">{side.source?.ref || side.id}</span>
          <span className="pv-plate-actions">
            <a href={fileUrl(side.id)}>Dossier</a>
            {side.source?.url && (
              <>
                <span aria-hidden="true">·</span>
                <a href={side.source.url} target="_blank" rel="noreferrer">
                  Source ↗
                </a>
              </>
            )}
          </span>
        </p>
        {side.fields.length > 0 && (
          <dl className="pv-kv pv-plate-kv">
            {side.fields.slice(0, 5).map((f, idx) => (
              <div key={idx}>
                <dt>{f.label}</dt>
                <dd>{f.value}</dd>
              </div>
            ))}
          </dl>
        )}
      </div>
    </article>
  );
}

export function MatchQueueView({
  kind,
  q,
  selectedId,
  page,
  onSelect,
  onPage,
}: {
  kind: MatchKind;
  q: string;
  selectedId: string;
  page: number;
  onSelect: (id: string) => void;
  onPage: (page: number) => void;
}) {
  const [decisionFilter, setDecisionFilter] = useState<"all" | MatchDecision>("all");
  const [reloadNonce, setReloadNonce] = useState(0);
  const [narrowDetailOpen, setNarrowDetailOpen] = useState(false);
  const [note, setNote] = useState("");
  const [reviewer, setReviewer] = useState(() => {
    try { return localStorage.getItem(REVIEWER_KEY) || ""; } catch { return ""; }
  });
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const { items: caseItems } = useCaseStore();

  const offset = (page - 1) * PAGE_SIZE;
  const load = useLoad<MatchQueuePage>(
    `match-queue|${kind}|${decisionFilter}|${q}|${offset}|${reloadNonce}`,
    s => provenance.matchQueue({ kind, decision: decisionFilter, q, offset, limit: PAGE_SIZE }, s),
  );
  const data = load.data ?? load.previous;
  const items = useMemo(() => data?.items ?? [], [data]);
  const total = data?.total ?? 0;

  const activeIdx = useMemo(() => {
    if (!items.length) return -1;
    const found = items.findIndex(i => i.link_id === selectedId);
    return found >= 0 ? found : 0;
  }, [items, selectedId]);
  const active = activeIdx >= 0 ? items[activeIdx] : null;

  useEffect(() => {
    if (!selectedId && items.length > 0) {
      onSelect(items[0].link_id);
    }
  }, [selectedId, items, onSelect]);

  const activeId = active?.link_id ?? "";
  const activeNote = active?.note ?? "";
  useEffect(() => {
    if (!activeId) return;
    setNote(activeNote);
    setFeedback(null);
  }, [activeId, activeNote]);

  const pickItem = useCallback((id: string) => {
    onSelect(id);
    setNarrowDetailOpen(true);
  }, [onSelect]);

  const stepItem = useCallback((delta: number) => {
    if (activeIdx < 0) return;
    const target = items[activeIdx + delta];
    if (target) onSelect(target.link_id);
  }, [activeIdx, items, onSelect]);

  const submitDecision = useCallback(async (decision: MatchDecision) => {
    if (!active || saving) return;
    setSaving(true);
    setFeedback(null);
    try {
      if (reviewer.trim()) {
        try { localStorage.setItem(REVIEWER_KEY, reviewer.trim()); } catch { /* ignore */ }
      }
      const res = await provenance.decideMatch(active.link_id, {
        decision,
        note: note.trim(),
        reviewer: reviewer.trim(),
      });
      setFeedback({
        kind: "ok",
        text: res.review.akmon_synced
          ? `Recorded as ${DECISION_LABEL[decision].toLowerCase()} in Akmon.`
          : `Recorded as ${DECISION_LABEL[decision].toLowerCase()}.`,
      });
      setReloadNonce(n => n + 1);
    } catch (err) {
      setFeedback({ kind: "err", text: `Could not save determination: ${err instanceof Error ? err.message : String(err)}` });
    } finally {
      setSaving(false);
    }
  }, [active, saving, note, reviewer]);

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    const here = (e.target as HTMLElement).closest("[data-id]")?.getAttribute("data-id") || active?.link_id || "";
    const idx = items.findIndex(i => i.link_id === here);
    const next = items[idx + (e.key === "ArrowDown" ? 1 : -1)];
    if (!next) return;
    e.preventDefault();
    onSelect(next.link_id);
    const row = e.currentTarget.querySelector(`[data-id="${CSS.escape(next.link_id)}"]`) as HTMLElement | null;
    row?.focus({ preventScroll: true });
    row?.scrollIntoView({ block: "nearest" });
  };

  const decCounts = data?.counts_by_decision;
  const totalForKind = data ? (data.counts_by_kind[kind] ?? total) : 0;
  const pinnedA = active ? caseItems.some(i => i.key === active.a.id || i.ids.includes(active.a.id)) : false;

  return (
    <>
      <div className="pv-filter-strip" role="tablist" aria-label="Filter by status">
        {DECISION_TABS.map(tab => {
          const cnt = tab.key === "all" ? totalForKind : (decCounts?.[tab.key] ?? 0);
          return (
            <button
              key={tab.key}
              type="button"
              role="tab"
              aria-selected={decisionFilter === tab.key}
              className={`pv-filter-tab${decisionFilter === tab.key ? " is-on" : ""}`}
              onClick={() => {
                setDecisionFilter(tab.key);
                setNarrowDetailOpen(false);
                onPage(1);
              }}
            >
              <span>{tab.label}</span>
              <em>{fmt(cnt)}</em>
            </button>
          );
        })}
      </div>

      <div className={`pv-split${narrowDetailOpen ? " is-detail" : ""}`}>
        <div className={`pv-split-list${load.loading && data ? " is-updating" : ""}`}>
          {load.error ? (
            <Problem what="the correspondence queue" retry={load.retry} />
          ) : !data ? (
            <div className="pv-skel-block pv-rev-skel" aria-busy="true" aria-label="Loading">
              <i style={{ width: "70%" }} />
              <i style={{ width: "90%" }} />
              <i style={{ width: "60%" }} />
            </div>
          ) : total === 0 ? (
            <Empty
              title="No correspondences in this view"
              text={q ? `No pair matches “${q}”.` : "Switch status filters above to inspect other determinations."}
              actions={[{ label: "Show all", onClick: () => { setDecisionFilter("all"); onPage(1); } }]}
            />
          ) : (
            <div className="pv-mq-list" role="listbox" aria-label="Candidate pairs" onKeyDown={onKeyDown}>
              {items.map(item => {
                const isCur = active?.link_id === item.link_id;
                const primaryTitle = item.b.title || item.a.title || item.link_id;
                const secondaryTitle = item.a.title && item.a.title !== primaryTitle ? item.a.title : item.b.id;
                return (
                  <button
                    key={item.link_id}
                    type="button"
                    role="option"
                    aria-selected={isCur}
                    data-id={item.link_id}
                    className={`pv-mq-card${isCur ? " is-cur" : ""}`}
                    onClick={() => pickItem(item.link_id)}
                  >
                    {(item.a.picture_file || item.b.picture_file) && (
                      <span className="pv-mq-thumbs" aria-hidden="true">
                        {item.a.picture_file && (
                          <img className="pv-mq-thumb" src={provenance.imageUrl(item.a.picture_file)} alt="" loading="lazy" />
                        )}
                        {item.b.picture_file && (
                          <img className="pv-mq-thumb" src={provenance.imageUrl(item.b.picture_file)} alt="" loading="lazy" />
                        )}
                      </span>
                    )}
                    <span className="pv-mq-card-body">
                      <span className="pv-mq-card-top">
                        <strong className="pv-mq-card-title">{primaryTitle}</strong>
                        <span className={`pv-dot-status is-${item.decision}`}>
                          <i aria-hidden="true" />
                          {DECISION_LABEL[item.decision]}
                        </span>
                      </span>
                      <span className="pv-mq-card-sub">{secondaryTitle}</span>
                      <span className="pv-mq-card-meta">
                        {[item.b.artist || item.a.artist, `${item.a.kind_label || item.a.kind} · ${item.b.kind_label || item.b.kind}`]
                          .filter(Boolean)
                          .join(" — ")}
                      </span>
                    </span>
                  </button>
                );
              })}
            </div>
          )}
          {total > PAGE_SIZE && (
            <Foot
              from={offset + 1}
              to={Math.min(offset + PAGE_SIZE, total)}
              total={total}
              onPrev={page > 1 ? () => onPage(page - 1) : undefined}
              onNext={offset + PAGE_SIZE < total ? () => onPage(page + 1) : undefined}
            />
          )}
        </div>

        <aside className="pv-split-detail" aria-label="Curatorial inspection">
          {!active ? (
            <p className="pv-empty-line">Select a pair from the index to inspect both plates side by side.</p>
          ) : (
            <div className="pv-study">
              <div className="pv-study-nav">
                <button
                  type="button"
                  className="pv-back-btn"
                  onClick={() => setNarrowDetailOpen(false)}
                >
                  ← Index
                </button>
                <span className="pv-colophon">{colophonLine(active)}</span>
                <div className="pv-stepper">
                  <span className="pv-stepper-pos">
                    {offset + activeIdx + 1} / {fmt(total)}
                  </span>
                  <button
                    type="button"
                    className="pv-btn"
                    disabled={activeIdx <= 0}
                    onClick={() => stepItem(-1)}
                    aria-label="Previous pair"
                  >
                    ‹ Prev
                  </button>
                  <button
                    type="button"
                    className="pv-btn"
                    disabled={activeIdx < 0 || activeIdx >= items.length - 1}
                    onClick={() => stepItem(1)}
                    aria-label="Next pair"
                  >
                    Next ›
                  </button>
                </div>
              </div>

              <div className="pv-study-bar">
                <a className="pv-btn" href={compareUrl({ ids: [active.a.id, active.b.id], view: "fields", differ: false })}>
                  Full field comparison
                </a>
                <button
                  type="button"
                  className={`pv-btn${pinnedA ? " is-pinned" : ""}`}
                  onClick={() =>
                    pinnedA
                      ? void removeFromCase(active.a.id)
                      : void pinToCase({
                          id: active.a.id,
                          title: `${active.b.title || active.a.title}`,
                          artist: active.b.artist || active.a.artist || "",
                          kind: active.link_type === "visual_candidate" ? "Visual correspondence" : "Candidate correspondence",
                        })
                  }
                >
                  {pinnedA ? "Saved to Case" : "Save to Case"}
                </button>
              </div>

              <div className="pv-plates">
                <Plate side={active.a} plateLabel="Plate A" />
                <Plate side={active.b} plateLabel="Plate B" />
              </div>

              <section className="pv-verdict" aria-label="Curatorial determination">
                <div className="pv-verdict-head">
                  <h3>Curatorial determination</h3>
                  <p>Recorded in Akmon provenance history; works are never merged automatically.</p>
                </div>
                <div className="pv-verdict-inputs">
                  <input
                    type="text"
                    className="pv-mq-input"
                    placeholder="Curatorial note (e.g., frame crop and brushwork match Munich photo #7620)"
                    value={note}
                    onChange={e => setNote(e.target.value)}
                    maxLength={1000}
                  />
                  <input
                    type="text"
                    className="pv-mq-input is-reviewer"
                    placeholder="Curator / initials"
                    value={reviewer}
                    onChange={e => setReviewer(e.target.value)}
                    maxLength={120}
                  />
                </div>
                <div className="pv-verdict-actions">
                  <button
                    type="button"
                    className="pv-btn is-primary"
                    disabled={saving}
                    onClick={() => void submitDecision("verified")}
                  >
                    Verify correspondence
                  </button>
                  <button
                    type="button"
                    className="pv-btn"
                    disabled={saving}
                    onClick={() => void submitDecision("disputed")}
                  >
                    Flag disputed
                  </button>
                  <button
                    type="button"
                    className="pv-btn"
                    disabled={saving}
                    onClick={() => void submitDecision("rejected")}
                  >
                    Dismiss
                  </button>
                  {active.decision !== "unreviewed" && (
                    <button
                      type="button"
                      className="pv-link"
                      disabled={saving}
                      onClick={() => void submitDecision("unreviewed")}
                    >
                      Reset
                    </button>
                  )}
                </div>
                {feedback && (
                  <p className={`pv-verdict-note is-${feedback.kind}`} role="status">
                    {feedback.text}
                  </p>
                )}
              </section>
            </div>
          )}
        </aside>
      </div>
    </>
  );
}
