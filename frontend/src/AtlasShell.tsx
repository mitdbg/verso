/**
 * The one Atlas layout, for both knowledge bases: skip links, the header, the resizable panel, the map's stage and, on a
 * phone, the bottom sheet. AtlasApp and ProvenanceAtlas each fill it in; neither has a layout of its own.
 */
import { useEffect, useState, type ReactNode, type RefObject } from "react";
import { ArrowLeft, CaretDoubleLeft, CaretDoubleRight } from "@phosphor-icons/react";
import { BottomSheet, type Snap } from "./BottomSheet";
import { CopyButton } from "./lists";
import { maxWidth, SIDEBAR_MIN, type useSidebar } from "./useSidebar";

type MapComponent = typeof import("./AtlasMap").default;

export function useCompact() {
  const q = "(max-width: 899px)";
  const [compact, setCompact] = useState(() => matchMedia(q).matches);
  useEffect(() => {
    const list = matchMedia(q);
    const change = () => setCompact(list.matches);
    list.addEventListener("change", change);
    return () => list.removeEventListener("change", change);
  }, []);
  return compact;
}

/**
 * The map code, loaded on its own (1 MB). It is not a `lazy` component under Suspense: React
 * holds back content that resolves within 300 ms of its fallback, which delayed every map by
 * that much; and a failed download can be said and retried here.
 */
export function useMapCode() {
  const [state, setState] = useState<{ Map: MapComponent | null; error: string }>({ Map: null, error: "" });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let live = true;
    import("./AtlasMap").then(m => { if (live) setState({ Map: m.default, error: "" }); },
      (reason: unknown) => { if (live) setState({ Map: null, error: (reason as Error)?.message || "the download failed" }); });
    return () => { live = false; };
  }, [attempt]);
  return { ...state, retry: () => { setState({ Map: null, error: "" }); setAttempt(a => a + 1); } };
}

/** The panel's top line: Back, where you are, the page's actions, Copy link and Hide. */
export function PanelCrumbs({ start, onBack, backDisabled, trail, actions, link, onHide }: {
  /** The start page has no trail and no Back. */
  start: boolean; onBack: () => void; backDisabled: boolean; trail: ReactNode; actions?: ReactNode; link: () => string; onHide?: () => void;
}) {
  return <nav className={`at-crumbs${start ? " is-start" : ""}`} aria-label="Where you are">
    {!start && <button type="button" className="at-crumb-step" onClick={onBack} disabled={backDisabled} aria-label="Back" title="Back"><ArrowLeft size={16} aria-hidden="true" /></button>}
    {start ? <span className="at-crumb-trail" /> : <ol className="at-crumb-trail">{trail}</ol>}
    <span className="at-crumb-actions">
      {actions}
      <CopyButton className="at-crumb-icon" text={link} label="Copy link" title="Copy a link to this page and map view" />
      {onHide && <button type="button" className="at-crumb-step" onClick={onHide} aria-label="Hide the panel" title="Hide the panel"><CaretDoubleLeft size={16} aria-hidden="true" /></button>}
    </span>
  </nav>;
}

export function AtlasShell({ compact, sidebar, snap, onSnap, askOpen, panelRef, header, panelBody, ask, stage, foot, status, top }: {
  compact: boolean; sidebar: ReturnType<typeof useSidebar>; snap: Snap; onSnap: (s: Snap) => void; askOpen?: boolean;
  panelRef: RefObject<HTMLDivElement | null>; header: ReactNode; panelBody: ReactNode; ask?: ReactNode;
  /** The map and what sits on it. */ stage: ReactNode; foot: ReactNode; status?: ReactNode; top: ReactNode;
}) {
  const panelOpen = compact || sidebar.mode === "open";
  return <div ref={sidebar.shell} className={`at-shell${compact ? " at-compact" : ""} at-side-${compact ? "sheet" : sidebar.mode}${askOpen && !compact ? " has-ask" : ""}`}>
    {/* The hash holds the map, so the skip link moves focus itself instead of changing the address. */}
    <a className="at-skip" href="#at-panel" onClick={event => { event.preventDefault(); panelRef.current?.focus(); }}>Skip to the panel</a>
    <a className="at-skip" href="#at-map" onClick={event => { event.preventDefault(); document.getElementById("at-map-canvas")?.focus(); }}>Skip to the map</a>
    {header}
    {!compact && <aside className="at-sidebar" aria-label="Panel" hidden={sidebar.mode !== "open"}>{panelBody}</aside>}
    {!compact && sidebar.mode === "open" && <div className="at-resizer" role="separator" aria-orientation="vertical" aria-label="Resize the panel"
      aria-valuenow={sidebar.width} aria-valuemin={SIDEBAR_MIN} aria-valuemax={maxWidth()} tabIndex={0} title="Drag to resize; double-click to reset"
      {...sidebar.separator} />}
    {ask}
    <main className="at-stage" aria-label="Map">
      {stage}
      {!compact && !panelOpen && <button type="button" className="at-show-panel" onClick={() => sidebar.setMode("open")}><CaretDoubleRight size={16} aria-hidden="true" /> Show panel</button>}
      {status}
      <div className="at-map-top">{top}</div>
      <div className="at-map-foot">{foot}</div>
    </main>
    {compact && <BottomSheet snap={snap} onSnap={onSnap} label="Panel">{panelBody}</BottomSheet>}
  </div>;
}
