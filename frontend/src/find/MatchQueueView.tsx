/**
 * Visual & Candidate Match Review Queue.
 *
 * Presents unmerged cross-source leads (``visual_candidate`` from the 2-stage
 * Multi-Vector DINOv2 + RootSIFT/USAC_MAGSAC pipeline and ``candidate_match``
 * from artist+title linking) side-by-side for human provenance review.
 * Decisions (Verify, Flag Disputed, Reject, Reset) persist into PostgreSQL
 * (``verso_app.link_reviews``) and write back to Akmon Chronos without ever
 * auto-merging works or exposing opaque numeric match scores.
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
  { key: "unreviewed", label: "Unreviewed" },
  { key: "verified", label: "Verified" },
  { key: "disputed", label: "Disputed" },
  { key: "rejected", label: "Rejected" },
  { key: "all", label: "All" },
];

const DECISION_LABEL: Record<MatchDecision, string> = {
  unreviewed: "Unreviewed",
  verified: "Verified",
  disputed: "Disputed",
  rejected: "Rejected",
};

const PAGE_SIZE = 30;
const REVIEWER_KEY = "verso:match-reviewer";

function evidenceBadge(item: MatchQueueItem): string {
  if (item.link_type === "visual_candidate") {
    const m = /^inliers:(\d+)$/.exec(item.identifier_value || "");
    if (m) return `Geometric keypoints · ${m[1]} RootSIFT/MAGSAC inliers`;
    return "Visual + geometric keypoint candidate";
  }
  return item.identifier_value ? `Artist + title basis · ${item.identifier_value}` : "Artist + title candidate";
}

function SideCard({ side, roleLabel }: { side: MatchQueueSide; roleLabel: string }) {
  return (
    <section className="pv-mq-side">
      <div className="pv-mq-side-head">
        <span className="pv-tag">{side.kind_label || side.kind}</span>
        <span className="pv-mq-role">{roleLabel}</span>
      </div>
      {side.picture_file && (
        <figure className="pv-mq-figure">
          <a
            href={provenance.imageUrl(side.picture_file)}
            target="_blank"
            rel="noreferrer"
            title="Open full-resolution archival image"
          >
            <img src={provenance.imageUrl(side.picture_file)} alt={side.title} loading="lazy" />
          </a>
        </figure>
      )}
      <h3 className="pv-mq-side-title">
        <a href={fileUrl(side.id)}>{side.title || side.id}</a>
      </h3>
      <p className="pv-meta">
        {side.artist || "Artist not recorded"}
        {side.source?.name ? ` · ${side.source.name}` : ""}
      </p>
      <p className="pv-mq-side-links">
        <a className="pv-link" href={fileUrl(side.id)}>Open dossier</a>
        {side.source?.url && (
          <>
            {" · "}
            <a className="pv-link" href={side.source.url} target="_blank" rel="noreferrer">
              Original source ↗
            </a>
          </>
        )}
      </p>
      {side.fields.length > 0 && (
        <dl className="pv-kv pv-mq-kv">
          {side.fields.slice(0, 6).map((f, idx) => (
            <div key={idx}>
              <dt>{f.label}</dt>
              <dd>{f.value}</dd>
            </div>
          ))}
        </dl>
      )}
    </section>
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

  const active = useMemo(
    () => items.find(i => i.link_id === selectedId) ?? items[0] ?? null,
    [items, selectedId],
  );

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
          ? `Marked ${DECISION_LABEL[decision].toLowerCase()} and written back to Akmon Chronos.`
          : `Marked ${DECISION_LABEL[decision].toLowerCase()} in Verso review ledger.`,
      });
      setReloadNonce(n => n + 1);
    } catch (err) {
      setFeedback({ kind: "err", text: `Could not save decision: ${err instanceof Error ? err.message : String(err)}` });
    } finally {
      setSaving(false);
    }
  }, [active, saving, note, reviewer]);

  const onKeyDown = (e: KeyboardEvent<HTMLTableSectionElement>) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    const here = (e.target as HTMLElement).closest("tr")?.getAttribute("data-id") || active?.link_id || "";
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
      <div className="pv-mq-subbar" role="tablist" aria-label="Review status">
        {DECISION_TABS.map(tab => {
          const cnt = tab.key === "all" ? totalForKind : (decCounts?.[tab.key] ?? 0);
          return (
            <button
              key={tab.key}
              type="button"
              role="tab"
              aria-selected={decisionFilter === tab.key}
              className={`pv-mq-pill${decisionFilter === tab.key ? " is-on" : ""}`}
              onClick={() => {
                setDecisionFilter(tab.key);
                onPage(1);
              }}
            >
              <span>{tab.label}</span>
              <b>{fmt(cnt)}</b>
            </button>
          );
        })}
        <span className="pv-mq-epistemic">
          Unmerged leads only · no automated merges or opaque scores
        </span>
      </div>

      <div className="pv-body pv-rev-body pv-mq-body">
        <div className={`pv-table${load.loading && data ? " is-updating" : ""}`}>
          {load.error ? (
            <Problem what="the candidate review queue" retry={load.retry} />
          ) : !data ? (
            <div className="pv-skel-block pv-rev-skel" aria-busy="true" aria-label="Loading">
              <i style={{ width: "70%" }} />
              <i style={{ width: "90%" }} />
              <i style={{ width: "60%" }} />
            </div>
          ) : total === 0 ? (
            <Empty
              title={kind === "visual_candidate" ? "No visual leads in this view" : "No candidate matches in this view"}
              text={q ? `No candidate pair matches “${q}”.` : "Switch status filters to view verified, disputed, or rejected leads."}
              actions={[{ label: "Show all leads", onClick: () => { setDecisionFilter("all"); onPage(1); } }]}
            />
          ) : (
            <table className="pv-rev-table pv-mq-table">
              <thead>
                <tr>
                  <th>Record A</th>
                  <th>Candidate B</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody onKeyDown={onKeyDown}>
                {items.map(item => (
                  <tr
                    key={item.link_id}
                    data-id={item.link_id}
                    tabIndex={0}
                    className={active?.link_id === item.link_id ? "is-cur" : undefined}
                    aria-current={active?.link_id === item.link_id ? "true" : undefined}
                    onClick={() => onSelect(item.link_id)}
                    onKeyDown={e => { if (e.key === "Enter") onSelect(item.link_id); }}
                  >
                    <td className="pv-title">
                      <div className="pv-mq-row-cell">
                        {item.a.picture_file && (
                          <img
                            className="pv-mq-thumb"
                            src={provenance.imageUrl(item.a.picture_file)}
                            alt=""
                            loading="lazy"
                          />
                        )}
                        <div>
                          <span>{item.a.title || item.a.id}</span>
                          <small>{[item.a.artist, item.a.kind_label].filter(Boolean).join(" · ")}</small>
                        </div>
                      </div>
                    </td>
                    <td className="pv-title">
                      <div className="pv-mq-row-cell">
                        {item.b.picture_file && (
                          <img
                            className="pv-mq-thumb"
                            src={provenance.imageUrl(item.b.picture_file)}
                            alt=""
                            loading="lazy"
                          />
                        )}
                        <div>
                          <span>{item.b.title || item.b.id}</span>
                          <small>{[item.b.artist, item.b.kind_label].filter(Boolean).join(" · ")}</small>
                        </div>
                      </div>
                    </td>
                    <td>
                      <span className={`pv-mq-status is-${item.decision}`}>
                        {DECISION_LABEL[item.decision]}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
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

        <aside className="pv-preview pv-rev-detail pv-mq-detail" aria-label="Candidate match review">
          {!active ? (
            <p className="pv-empty-line">Select a candidate pair to inspect both records side by side.</p>
          ) : (
            <>
              <div className="pv-preview-top pv-mq-detail-top">
                <span className="pv-tag">{evidenceBadge(active)}</span>
                <span className={`pv-mq-status is-${active.decision}`}>
                  {DECISION_LABEL[active.decision]}
                  {active.akmon_synced ? " · Akmon" : ""}
                </span>
              </div>

              <p className="pv-rev-summary">{active.why}</p>

              <p className="pv-preview-actions" style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                <a className="pv-btn is-primary" href={compareUrl({ ids: [active.a.id, active.b.id], view: "fields", differ: false })}>
                  Compare both records
                </a>
                <button
                  type="button"
                  className={`pv-btn${pinnedA ? " is-pinned" : ""}`}
                  onClick={() =>
                    pinnedA
                      ? void removeFromCase(active.a.id)
                      : void pinToCase({
                          id: active.a.id,
                          title: `${active.a.title} ↔ ${active.b.title}`,
                          artist: active.b.artist || active.a.artist || "",
                          kind: active.link_type === "visual_candidate" ? "Visual candidate" : "Candidate match",
                        })
                  }
                >
                  {pinnedA ? "Pinned ✓" : "Pin to Case"}
                </button>
              </p>

              <div className="pv-mq-sides">
                <SideCard side={active.a} roleLabel="Record A" />
                <SideCard side={active.b} roleLabel="Record B" />
              </div>

              <section className="pv-mq-decision-box" aria-label="Researcher decision">
                <h3 className="pv-h3">Researcher determination</h3>
                <p className="pv-mq-hint">
                  Decisions write back to Akmon Chronos edge provenance without auto-merging works.
                </p>
                <div className="pv-mq-inputs">
                  <input
                    type="text"
                    className="pv-mq-input"
                    placeholder="Optional note (e.g., frame crop matches Munich card #4553, same composition)"
                    value={note}
                    onChange={e => setNote(e.target.value)}
                    maxLength={1000}
                  />
                  <input
                    type="text"
                    className="pv-mq-input is-reviewer"
                    placeholder="Reviewer initials / name (optional)"
                    value={reviewer}
                    onChange={e => setReviewer(e.target.value)}
                    maxLength={120}
                  />
                </div>
                <div className="pv-mq-actions">
                  <button
                    type="button"
                    className="pv-btn pv-mq-btn-verify"
                    disabled={saving}
                    onClick={() => void submitDecision("verified")}
                  >
                    ✓ Verify match
                  </button>
                  <button
                    type="button"
                    className="pv-btn pv-mq-btn-dispute"
                    disabled={saving}
                    onClick={() => void submitDecision("disputed")}
                  >
                    ⚠ Flag disputed
                  </button>
                  <button
                    type="button"
                    className="pv-btn pv-mq-btn-reject"
                    disabled={saving}
                    onClick={() => void submitDecision("rejected")}
                  >
                    ✕ Reject
                  </button>
                  {active.decision !== "unreviewed" && (
                    <button
                      type="button"
                      className="pv-btn"
                      disabled={saving}
                      onClick={() => void submitDecision("unreviewed")}
                    >
                      ↺ Reset
                    </button>
                  )}
                </div>
                {feedback && (
                  <p className={`pv-mq-feedback is-${feedback.kind}`} role="status">
                    {feedback.text}
                  </p>
                )}
              </section>
            </>
          )}
        </aside>
      </div>
    </>
  );
}
