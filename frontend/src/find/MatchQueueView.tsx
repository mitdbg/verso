/**
 * Visual & Candidate Correspondences — Curatorial Review Workspace.
 *
 * Gallery-grade side-by-side inspection for archival photographs and catalogued
 * works, with an inline synchronized Dual-Plate Loupe (Side-by-Side synced
 * zoom/pan + interactive Curtain Wipe overlay) and single-key curatorial
 * triage shortcuts (J/K step, L loupe, V verify, D dispute, X dismiss).
 */
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent as ReactPointerEvent } from "react";
import { AtlasApiError, provenance, type MatchDecision, type MatchKind, type MatchQueueItem, type MatchQueuePage, type MatchQueueSide } from "../api";
import { fmt } from "../provenanceWorks";
import { useLoad } from "../useLoad";
import { openAuthModal, useAuth } from "./authStore";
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

const PAIR_FILTERS_BY_KIND: Record<"all" | MatchKind, { key: string; label: string }[]> = {
  all: [
    { key: "all", label: "All pairs" },
    { key: "cross_museum", label: "Museum ↔ Wartime" },
    { key: "auction_lot", label: "Auction ↔ Archive" },
    { key: "dealer_museum", label: "Dealer ↔ Museum" },
    { key: "wartime_wikidata", label: "Photo ↔ Wikidata" },
  ],
  visual_candidate: [
    { key: "all", label: "All pairs" },
    { key: "cross_museum", label: "Museum ↔ Wartime" },
    { key: "wartime_wikidata", label: "Photo ↔ Wikidata" },
  ],
  candidate_match: [
    { key: "all", label: "All pairs" },
    { key: "auction_lot", label: "Auction ↔ Archive" },
    { key: "cross_museum", label: "Museum ↔ Wartime" },
    { key: "dealer_museum", label: "Dealer ↔ Museum" },
  ],
};

const DECISION_LABEL: Record<MatchDecision, string> = {
  unreviewed: "Unreviewed",
  verified: "Verified",
  disputed: "Disputed",
  rejected: "Dismissed",
};

const PAGE_SIZE = 30;

function plateImgSrc(side: MatchQueueSide): string {
  if (side.picture_file) return provenance.imageUrl(side.picture_file);
  if (side.image_url) {
    if (side.image_url.startsWith("https://www.artic.edu/")) {
      return `/api/atlas/provenance/ext-image?url=${encodeURIComponent(side.image_url)}`;
    }
    return side.image_url;
  }
  return "";
}

function isBoilerplateTitle(title: string): boolean {
  const t = title.trim();
  return !t || /^munich photograph\b/i.test(t) || /^photo:/i.test(t) || /^card:/i.test(t) || /^260-mp-/i.test(t);
}

function pairHeadings(item: MatchQueueItem): { primary: string; secondary: string } {
  const aT = (item.a.title || "").trim();
  const bT = (item.b.title || "").trim();
  if (!isBoilerplateTitle(bT) && isBoilerplateTitle(aT)) {
    return { primary: bT, secondary: aT || item.a.id };
  }
  if (!isBoilerplateTitle(aT) && isBoilerplateTitle(bT)) {
    return { primary: aT, secondary: bT || item.b.id };
  }
  const primary = bT || aT || item.link_id;
  const secondary = aT && aT !== primary ? aT : item.b.id;
  return { primary, secondary };
}

function colophonLine(item: MatchQueueItem): string {
  if (item.link_type === "visual_candidate") {
    const m = /^inliers:(\d+)$/.exec(item.identifier_value || "") || /(\d+)\s+RootSIFT\/MAGSAC/i.exec(item.why || "");
    const geom = m ? `${m[1]} matching geometric keypoints` : "Visual match lead";
    return `${geom} · ${item.a.kind_label || item.a.kind} ↔ ${item.b.kind_label || item.b.kind}`;
  }
  const basis = item.identifier_value ? `Shared artist & title (${item.identifier_value})` : "Shared artist & title";
  return `${basis} · ${item.a.kind_label || item.a.kind} ↔ ${item.b.kind_label || item.b.kind}`;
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

  const srcA = plateImgSrc(item.a);
  const srcB = plateImgSrc(item.b);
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
            <span className="pv-mono-id" style={{ color: "#e4e4e7" }}>{Math.round(zoom * 100)}%</span>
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
  const imgSrc = plateImgSrc(side);
  return (
    <article className="pv-plate">
      <header className="pv-plate-head">
        <span className="pv-plate-label">{plateLabel}</span>
        <span className="pv-plate-kind">{side.kind_label || side.kind}</span>
      </header>
      {imgSrc ? (
        <figure className="pv-plate-mat">
          <button
            type="button"
            className="pv-plate-zoom-btn"
            title="Open synchronized plate loupe (L)"
            onClick={onInspect}
          >
            <img src={imgSrc} alt={side.title} loading="lazy" />
          </button>
        </figure>
      ) : (
        <div className="pv-plate-text-only">
          <span>Archival text record</span>
          <small>No image scan in source registry</small>
        </div>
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
  onKindChange,
  onReviewed,
}: {
  kind: "all" | MatchKind;
  q: string;
  selectedId: string;
  page: number;
  onSelect: (id: string) => void;
  onPage: (page: number) => void;
  onKindChange?: (next: "all" | MatchKind) => void;
  onReviewed?: () => void;
}) {
  const auth = useAuth();
  const [decisionFilter, setDecisionFilter] = useState<"all" | MatchDecision>("all");
  const [pairFilter, setPairFilter] = useState<string>("all");
  const [mineOnly, setMineOnly] = useState(false);
  const [reloadNonce, setReloadNonce] = useState(0);
  const [narrowDetailOpen, setNarrowDetailOpen] = useState(false);
  const [loupeOpen, setLoupeOpen] = useState(false);
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const { items: caseItems, workspaces, activeWorkspaceId } = useCaseStore();
  const activeWsName = workspaces.find(w => w.id === activeWorkspaceId)?.name;

  const needsSignInToDecide = auth.aiRequiresLogin && !auth.authenticated;
  const offset = (page - 1) * PAGE_SIZE;
  const load = useLoad<MatchQueuePage>(
    `match-queue|${kind}|${decisionFilter}|${pairFilter}|${mineOnly ? 1 : 0}|${q}|${offset}|${reloadNonce}`,
    s =>
      provenance.matchQueue(
        {
          kind,
          decision: decisionFilter,
          pair: pairFilter === "all" ? "" : pairFilter,
          mine: mineOnly ? 1 : undefined,
          q,
          offset,
          limit: PAGE_SIZE,
        },
        s,
      ),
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
    if (needsSignInToDecide) {
      openAuthModal("Sign in with a free Verso account to record curatorial determinations under your name.");
      return;
    }
    setSaving(true);
    setFeedback(null);
    try {
      const res = await provenance.decideMatch(active.link_id, {
        decision,
        note: note.trim(),
      });
      const who = res.review.reviewer ? ` by ${res.review.reviewer}` : "";
      setFeedback({
        kind: "ok",
        text: res.review.akmon_synced
          ? `Recorded as ${DECISION_LABEL[decision].toLowerCase()}${who} and synced to Akmon.`
          : `Recorded as ${DECISION_LABEL[decision].toLowerCase()}${who}.`,
      });
      setReloadNonce(n => n + 1);
      onReviewed?.();
    } catch (err) {
      if (err instanceof AtlasApiError && err.status === 401) {
        openAuthModal("Sign in with a free Verso account to record curatorial determinations under your name.");
      }
      setFeedback({ kind: "err", text: err instanceof Error ? err.message : String(err) });
    } finally {
      setSaving(false);
    }
  }, [active, saving, needsSignInToDecide, note, onReviewed]);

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
      } else if ((e.key === "l" || e.key === "L") && (plateImgSrc(active.a) || plateImgSrc(active.b))) {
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
  const pairCounts = data?.counts_by_pair;
  const visCount = data?.counts_by_kind?.visual_candidate ?? 0;
  const candCount = data?.counts_by_kind?.candidate_match ?? 0;
  const totalForKind = kind === "all" ? visCount + candCount : (data?.counts_by_kind?.[kind] ?? total);
  const pinnedA = active ? caseItems.some(i => i.key === active.a.id || i.ids.includes(active.a.id)) : false;
  const hasPlates = !!(active && (plateImgSrc(active.a) || plateImgSrc(active.b)));
  const pairOptions = PAIR_FILTERS_BY_KIND[kind];
  const wsLabel = activeWsName ? `“${activeWsName}”` : "Workspace";
  const askPairHref = active
    ? `/provenance/ask?q=${encodeURIComponent(
        `Evaluate the unmerged ${active.link_type === "visual_candidate" ? "visual" : "archival"} candidate pair [${active.a.id}] ("${active.a.title || active.a.id}") and [${active.b.id}] ("${active.b.title || active.b.id}"). Compare their recorded dates, artists, dimensions, shared Munich/ERR/MNR/inventory numbers, dealers, and any provenance discrepancies between 1933 and 1945 without assuming they are the same work.`,
      )}`
    : "";

  return (
    <>
      <div className="pv-triage-controls-row">
        {onKindChange && (
          <div className="pv-seg pv-seg-words" role="group" aria-label="Match signal type">
            <button
              type="button"
              className={kind === "all" ? "is-on" : undefined}
              aria-pressed={kind === "all"}
              onClick={() => {
                setPairFilter("all");
                setNarrowDetailOpen(false);
                onKindChange("all");
              }}
            >
              All <em>{fmt(visCount + candCount)}</em>
            </button>
            <button
              type="button"
              className={kind === "visual_candidate" ? "is-on" : undefined}
              aria-pressed={kind === "visual_candidate"}
              onClick={() => {
                setPairFilter("all");
                setNarrowDetailOpen(false);
                onKindChange("visual_candidate");
              }}
            >
              Visual <em>{fmt(visCount)}</em>
            </button>
            <button
              type="button"
              className={kind === "candidate_match" ? "is-on" : undefined}
              aria-pressed={kind === "candidate_match"}
              onClick={() => {
                setPairFilter("all");
                setNarrowDetailOpen(false);
                onKindChange("candidate_match");
              }}
            >
              Text <em>{fmt(candCount)}</em>
            </button>
          </div>
        )}

        <div className="pv-filter-strip pv-filter-strip-inline" role="tablist" aria-label="Filter by status">
          {DECISION_TABS.map(tab => {
            const cnt = tab.key === "all" ? totalForKind : (decCounts?.[tab.key] ?? 0);
            return (
              <button
                key={tab.key}
                type="button"
                role="tab"
                aria-selected={decisionFilter === tab.key && !mineOnly}
                className={`pv-filter-tab${decisionFilter === tab.key && !mineOnly ? " is-on" : ""}`}
                onClick={() => {
                  setDecisionFilter(tab.key);
                  setMineOnly(false);
                  setNarrowDetailOpen(false);
                  onPage(1);
                }}
              >
                <span>{tab.label}</span>
                <em>{fmt(cnt)}</em>
              </button>
            );
          })}
          {auth.authenticated && (
            <button
              type="button"
              role="tab"
              aria-selected={mineOnly}
              className={`pv-filter-tab${mineOnly ? " is-on" : ""}`}
              onClick={() => {
                setMineOnly(v => !v);
                setDecisionFilter("all");
                setNarrowDetailOpen(false);
                onPage(1);
              }}
            >
              <span>My reviews</span>
            </button>
          )}
        </div>
      </div>

      <div className="pv-pair-strip" role="group" aria-label="Filter by archive pair">
        {pairOptions.map(opt => {
          const cnt = opt.key === "all" ? totalForKind : (pairCounts?.[opt.key] ?? 0);
          if (opt.key !== "all" && pairCounts && cnt === 0) return null;
          return (
            <button
              key={opt.key}
              type="button"
              aria-pressed={pairFilter === opt.key}
              className={`pv-pair-pill${pairFilter === opt.key ? " is-on" : ""}`}
              onClick={() => {
                setPairFilter(opt.key);
                setNarrowDetailOpen(false);
                onPage(1);
              }}
            >
              <span>{opt.label}</span>
              {pairCounts && <em>{fmt(cnt)}</em>}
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
              title="No matches in this view"
              text={
                mineOnly
                  ? "You have not recorded any determinations in this queue yet."
                  : q
                    ? `No pair matches “${q}”.`
                    : "Switch status or archive-pair filters above to view other leads."
              }
              actions={[
                {
                  label: "Show all",
                  onClick: () => {
                    setDecisionFilter("all");
                    setPairFilter("all");
                    setMineOnly(false);
                    onPage(1);
                  },
                },
              ]}
            />
          ) : (
            <div className="pv-mq-list" role="listbox" aria-label="Candidate pairs" onKeyDown={onKeyDown}>
              {items.map(item => {
                const isCur = active?.link_id === item.link_id;
                const { primary: primaryTitle, secondary: secondaryTitle } = pairHeadings(item);
                const thumbA = plateImgSrc(item.a);
                const thumbB = plateImgSrc(item.b);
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
                    {(thumbA || thumbB) && (
                      <span className="pv-mq-thumbs" aria-hidden="true">
                        {thumbA && <img className="pv-mq-thumb" src={thumbA} alt="" loading="lazy" />}
                        {thumbB && <img className="pv-mq-thumb" src={thumbB} alt="" loading="lazy" />}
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
                        {[
                          item.b.artist || item.a.artist,
                          `${item.a.kind_label || item.a.kind} ↔ ${item.b.kind_label || item.b.kind}`,
                          item.reviewer ? `Reviewed by ${item.reviewer}` : "",
                        ]
                          .filter(Boolean)
                          .join(" · ")}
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

        <aside className="pv-split-detail" aria-label="Match review">
          {!active ? (
            <p className="pv-empty-line">Select a pair to review.</p>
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
                    Compare images <kbd style={{ marginLeft: 4, borderColor: "rgba(255,255,255,0.4)", color: "#fff" }}>L</kbd>
                  </button>
                )}
                <a className="pv-btn" href={compareUrl({ ids: [active.a.id, active.b.id], view: "fields", differ: false })}>
                  Compare fields
                </a>
                {askPairHref && (
                  <a className="pv-btn" href={askPairHref}>
                    Ask about this pair
                  </a>
                )}
                <button
                  type="button"
                  className={`pv-btn${pinnedA ? " is-pinned" : ""}`}
                  onClick={() =>
                    pinnedA
                      ? void removeFromCase(active.a.id)
                      : void pinToCase({
                          id: active.a.id,
                          title: pairHeadings(active).primary,
                          artist: active.b.artist || active.a.artist || "",
                          kind: active.link_type === "visual_candidate" ? "Image match lead" : "Record match lead",
                        })
                  }
                >
                  {pinnedA ? `Saved in ${wsLabel}` : `Save to ${wsLabel}`}
                </button>
              </div>

              <div className="pv-plates">
                <Plate side={active.a} plateLabel="Plate A" onInspect={hasPlates ? () => setLoupeOpen(true) : undefined} />
                <Plate side={active.b} plateLabel="Plate B" onInspect={hasPlates ? () => setLoupeOpen(true) : undefined} />
              </div>

              <section className="pv-verdict" aria-label="Review decision">
                <div className="pv-verdict-head">
                  <div>
                    <h3>Curatorial determination</h3>
                    <p>
                      {active.reviewer
                        ? `Last marked ${DECISION_LABEL[active.decision].toLowerCase()} by ${active.reviewer}${active.updated_at ? ` · ${new Date(active.updated_at).toLocaleDateString()}` : ""}.`
                        : "Attributed to your account in the review log. Records are never merged automatically."}
                    </p>
                  </div>
                  {auth.authenticated && auth.user && (
                    <span className="pv-reviewer-chip">
                      Recording as <strong>{auth.user.display_name}</strong>
                    </span>
                  )}
                </div>

                {needsSignInToDecide ? (
                  <div className="pv-triage-gate">
                    <p>Browsing is open to everyone. Sign in with a free Verso account to record determinations under your name and track your review history.</p>
                    <button
                      type="button"
                      className="pv-btn is-primary"
                      onClick={() => openAuthModal("Sign in to record curatorial determinations under your account.")}
                    >
                      Sign in to record decision
                    </button>
                  </div>
                ) : (
                  <>
                    <div className="pv-verdict-inputs">
                      <input
                        type="text"
                        className="pv-mq-input"
                        placeholder="Curatorial note — visible provenance markings, frame details, or discrepancy (optional)"
                        value={note}
                        onChange={e => setNote(e.target.value)}
                        maxLength={1000}
                      />
                    </div>
                    <div className="pv-verdict-actions">
                      <button
                        type="button"
                        className="pv-btn is-primary"
                        disabled={saving}
                        onClick={() => void submitDecision("verified")}
                      >
                        Confirm match <kbd style={{ marginLeft: 4, borderColor: "rgba(255,255,255,0.4)", color: "#fff" }}>V</kbd>
                      </button>
                      <button
                        type="button"
                        className="pv-btn"
                        disabled={saving}
                        onClick={() => void submitDecision("disputed")}
                      >
                        Dispute <kbd style={{ marginLeft: 4 }}>D</kbd>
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
                  </>
                )}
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
