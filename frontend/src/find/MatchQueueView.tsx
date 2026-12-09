/**
 * Visual & Candidate Correspondences — Curatorial Review Workspace.
 *
 * Gallery-grade side-by-side inspection for archival photographs and catalogued
 * works, with an inline synchronized Dual-Plate Loupe (Side-by-Side synced
 * zoom/pan + interactive Curtain Wipe overlay) and single-key curatorial
 * triage shortcuts (J/K step, L loupe, V verify, D dispute, X dismiss).
 */
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent as ReactPointerEvent } from "react";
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

/** Inline Synchronized Dual-Plate Loupe: synced Side-by-Side zoom/pan + Curtain Wipe overlay. */
function DualPlateLightbox({
  item,
  onClose,
}: {
  item: MatchQueueItem;
  onClose: () => void;
}) {
  const [mode, setMode] = useState<"side" | "curtain">("side");
  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [split, setSplit] = useState(50);
  const [swapped, setSwapped] = useState(false);
  const [dragging, setDragging] = useState(false);
  const dragStart = useRef<{ x: number; y: number; px: number; py: number } | null>(null);
  const curtainRef = useRef<HTMLDivElement | null>(null);

  const srcA = item.a.picture_file ? provenance.imageUrl(item.a.picture_file) : "";
  const srcB = item.b.picture_file ? provenance.imageUrl(item.b.picture_file) : "";
  const topSrc = swapped ? srcB : srcA;
  const botSrc = swapped ? srcA : srcB;
  const topLabel = swapped ? `Plate B · ${item.b.kind_label || item.b.kind}` : `Plate A · ${item.a.kind_label || item.a.kind}`;
  const botLabel = swapped ? `Plate A · ${item.a.kind_label || item.a.kind}` : `Plate B · ${item.b.kind_label || item.b.kind}`;

  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === "Escape" || e.key === "l" || e.key === "L") {
        e.preventDefault();
        onClose();
      } else if (e.key === "+" || e.key === "=") {
        setZoom(z => Math.min(5, +(z * 1.35).toFixed(2)));
      } else if (e.key === "-") {
        setZoom(z => {
          const next = Math.max(1, +(z / 1.35).toFixed(2));
          if (next === 1) setPan({ x: 0, y: 0 });
          return next;
        });
      } else if (e.key === "0") {
        setZoom(1);
        setPan({ x: 0, y: 0 });
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const startPan = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (zoom <= 1) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    setDragging(true);
    dragStart.current = { x: e.clientX, y: e.clientY, px: pan.x, py: pan.y };
  };
  const movePan = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (!dragStart.current) return;
    setPan({
      x: dragStart.current.px + (e.clientX - dragStart.current.x),
      y: dragStart.current.py + (e.clientY - dragStart.current.y),
    });
  };
  const endPan = () => {
    dragStart.current = null;
    setDragging(false);
  };

  const updateCurtainAt = (clientX: number) => {
    const el = curtainRef.current;
    if (!el) return;
    const r = el.getBoundingClientRect();
    const pct = Math.max(0, Math.min(100, ((clientX - r.left) / r.width) * 100));
    setSplit(pct);
  };

  const imgStyle = {
    transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})`,
  };

  return (
    <div className="pv-lightbox-backdrop" role="dialog" aria-modal="true" aria-label="Synchronized dual-plate loupe" onClick={onClose}>
      <div className="pv-lightbox-bar" onClick={e => e.stopPropagation()}>
        <span className="pv-lightbox-cap">
          {item.b.title || item.a.title} · <span className="pv-mono-id" style={{ color: "#b5aea2" }}>{colophonLine(item)}</span>
        </span>
        {srcA && srcB && (
          <div className="pv-loupe-modes" role="group" aria-label="Comparison mode">
            <button type="button" className={`pv-btn pv-btn-sm${mode === "side" ? " is-primary" : ""}`} onClick={() => setMode("side")}>
              Side by Side
            </button>
            <button type="button" className={`pv-btn pv-btn-sm${mode === "curtain" ? " is-primary" : ""}`} onClick={() => setMode("curtain")}>
              Curtain Wipe
            </button>
          </div>
        )}
        {mode === "side" ? (
          <>
            <button type="button" className="pv-btn pv-btn-sm" disabled={zoom <= 1} onClick={() => setZoom(z => { const n = Math.max(1, +(z / 1.35).toFixed(2)); if (n === 1) setPan({ x: 0, y: 0 }); return n; })}>−</button>
            <span className="pv-mono-id" style={{ color: "#e6e0d4" }}>{Math.round(zoom * 100)}%</span>
            <button type="button" className="pv-btn pv-btn-sm" disabled={zoom >= 5} onClick={() => setZoom(z => Math.min(5, +(z * 1.35).toFixed(2)))}>+</button>
            <button type="button" className="pv-btn pv-btn-sm" disabled={zoom === 1 && pan.x === 0 && pan.y === 0} onClick={() => { setZoom(1); setPan({ x: 0, y: 0 }); }}>Fit</button>
          </>
        ) : (
          <button type="button" className="pv-btn pv-btn-sm" onClick={() => setSwapped(s => !s)}>
            Swap A / B
          </button>
        )}
        <button type="button" className="pv-btn pv-btn-sm is-primary" onClick={onClose}>Close</button>
      </div>

      <div className="pv-loupe-body" onClick={e => e.stopPropagation()}>
        {mode === "side" ? (
          <div className="pv-loupe-grid">
            {srcA && (
              <div
                className={`pv-loupe-pane${zoom > 1 ? (dragging ? " is-grabbing" : " is-grab") : ""}`}
                onPointerDown={startPan}
                onPointerMove={movePan}
                onPointerUp={endPan}
                onPointerCancel={endPan}
              >
                <span className="pv-loupe-tag">Plate A · {item.a.kind_label || item.a.kind}</span>
                <img src={srcA} alt={item.a.title} draggable={false} style={imgStyle} />
              </div>
            )}
            {srcB && (
              <div
                className={`pv-loupe-pane${zoom > 1 ? (dragging ? " is-grabbing" : " is-grab") : ""}`}
                onPointerDown={startPan}
                onPointerMove={movePan}
                onPointerUp={endPan}
                onPointerCancel={endPan}
              >
                <span className="pv-loupe-tag">Plate B · {item.b.kind_label || item.b.kind}</span>
                <img src={srcB} alt={item.b.title} draggable={false} style={imgStyle} />
              </div>
            )}
          </div>
        ) : (
          <div className="pv-curtain-wrap">
            <div
              ref={curtainRef}
              className="pv-curtain-stage"
              onPointerDown={e => { e.currentTarget.setPointerCapture(e.pointerId); updateCurtainAt(e.clientX); }}
              onPointerMove={e => { if (e.buttons === 1) updateCurtainAt(e.clientX); }}
            >
              <img className="pv-curtain-img" src={botSrc} alt={botLabel} draggable={false} />
              <img
                className="pv-curtain-img is-top"
                src={topSrc}
                alt={topLabel}
                draggable={false}
                style={{ clipPath: `inset(0 ${100 - split}% 0 0)` }}
              />
              <div className="pv-curtain-rule" style={{ left: `${split}%` }}>
                <span aria-hidden="true">‹ ›</span>
              </div>
              <span className="pv-loupe-tag is-left">{topLabel}</span>
              <span className="pv-loupe-tag is-right">{botLabel}</span>
            </div>
            <label className="pv-curtain-slider">
              <span>Wipe position</span>
              <input
                type="range"
                min={0}
                max={100}
                value={Math.round(split)}
                onChange={e => setSplit(Number(e.target.value))}
              />
            </label>
          </div>
        )}
      </div>
    </div>
  );
}

function Plate({
  side,
  plateLabel,
  onInspect,
}: {
  side: MatchQueueSide;
  plateLabel: string;
  onInspect?: () => void;
}) {
  return (
    <article className="pv-plate">
      <header className="pv-plate-head">
        <span className="pv-plate-label">{plateLabel}</span>
        <span className="pv-plate-kind">{side.kind_label || side.kind}</span>
      </header>
      {side.picture_file && (
        <figure className="pv-plate-mat">
          <button
            type="button"
            className="pv-plate-zoom-btn"
            title="Open synchronized plate loupe (L)"
            onClick={onInspect}
          >
            <img src={provenance.imageUrl(side.picture_file)} alt={side.title} loading="lazy" />
          </button>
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
  const [loupeOpen, setLoupeOpen] = useState(false);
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

  // Single-key curatorial triage shortcuts (ignored while typing in an input/textarea)
  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (loupeOpen || e.metaKey || e.ctrlKey || e.altKey) return;
      const t = e.target as HTMLElement | null;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
      if (!active) return;
      if (e.key === "j" || e.key === "J") {
        e.preventDefault();
        stepItem(1);
      } else if (e.key === "k" || e.key === "K") {
        e.preventDefault();
        stepItem(-1);
      } else if ((e.key === "l" || e.key === "L") && (active.a.picture_file || active.b.picture_file)) {
        e.preventDefault();
        setLoupeOpen(true);
      } else if (e.key === "v" || e.key === "V") {
        e.preventDefault();
        void submitDecision("verified");
      } else if (e.key === "d" || e.key === "D") {
        e.preventDefault();
        void submitDecision("disputed");
      } else if (e.key === "x" || e.key === "X") {
        e.preventDefault();
        void submitDecision("rejected");
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [active, loupeOpen, stepItem, submitDecision]);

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
  const hasPlates = !!(active?.a.picture_file || active?.b.picture_file);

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
                {hasPlates && (
                  <button type="button" className="pv-btn is-primary" onClick={() => setLoupeOpen(true)}>
                    Inspect plates <kbd style={{ marginLeft: 4, borderColor: "rgba(255,255,255,0.4)", color: "#fff" }}>L</kbd>
                  </button>
                )}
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
                <Plate side={active.a} plateLabel="Plate A" onInspect={hasPlates ? () => setLoupeOpen(true) : undefined} />
                <Plate side={active.b} plateLabel="Plate B" onInspect={hasPlates ? () => setLoupeOpen(true) : undefined} />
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
                    Verify correspondence <kbd style={{ marginLeft: 4, borderColor: "rgba(255,255,255,0.4)", color: "#fff" }}>V</kbd>
                  </button>
                  <button
                    type="button"
                    className="pv-btn"
                    disabled={saving}
                    onClick={() => void submitDecision("disputed")}
                  >
                    Flag disputed <kbd style={{ marginLeft: 4 }}>D</kbd>
                  </button>
                  <button
                    type="button"
                    className="pv-btn"
                    disabled={saving}
                    onClick={() => void submitDecision("rejected")}
                  >
                    Dismiss <kbd style={{ marginLeft: 4 }}>X</kbd>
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
                  <span className="pv-verdict-keys">
                    <kbd>J</kbd>/<kbd>K</kbd> step · <kbd>L</kbd> loupe
                  </span>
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

      {loupeOpen && active && hasPlates && (
        <DualPlateLightbox item={active} onClose={() => setLoupeOpen(false)} />
      )}
    </>
  );
}
