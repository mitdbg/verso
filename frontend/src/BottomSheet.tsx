import { useEffect, useRef, type ReactNode } from "react";

export type Snap = "peek" | "half" | "full";
/** Sheet heights as a share of the space under the header. */
export const SNAP_HEIGHT: Record<Snap, number> = { peek: 0.22, half: 0.55, full: 1 };

/**
 * The phone panel: a sheet over the map that snaps to peek, half or full.
 * Drag the handle (or tap it to cycle); the map keeps the space above.
 */
export function BottomSheet({ snap, onSnap, children, label }: { snap: Snap; onSnap: (snap: Snap) => void; children: ReactNode; label: string }) {
  const sheet = useRef<HTMLDivElement>(null);
  const drag = useRef<{ y: number; h: number; moved: boolean } | null>(null);
  useEffect(() => { sheet.current?.style.removeProperty("--sheet-drag"); }, [snap]);
  const available = () => (sheet.current?.parentElement?.clientHeight || innerHeight);
  const onPointerDown = (event: React.PointerEvent<HTMLButtonElement>) => {
    event.currentTarget.setPointerCapture(event.pointerId);
    drag.current = { y: event.clientY, h: sheet.current?.getBoundingClientRect().height || 0, moved: false };
  };
  const onPointerMove = (event: React.PointerEvent<HTMLButtonElement>) => {
    const d = drag.current;
    if (!d) return;
    const dy = event.clientY - d.y;
    if (Math.abs(dy) > 4) d.moved = true;
    const h = Math.min(available(), Math.max(72, d.h - dy));
    sheet.current?.style.setProperty("--sheet-drag", `${h}px`);
  };
  const onPointerUp = (event: React.PointerEvent<HTMLButtonElement>) => {
    const d = drag.current;
    drag.current = null;
    if (!d) return;
    if (!d.moved) { onSnap(snap === "peek" ? "half" : snap === "half" ? "full" : "peek"); return; }
    const share = Math.min(available(), Math.max(72, d.h - (event.clientY - d.y))) / available();
    const next = (Object.entries(SNAP_HEIGHT) as [Snap, number][]).reduce((best, cur) => Math.abs(cur[1] - share) < Math.abs(best[1] - share) ? cur : best)[0];
    sheet.current?.style.removeProperty("--sheet-drag");
    onSnap(next);
  };
  return <div ref={sheet} className={`at-sheet at-sheet-${snap}`} role="region" aria-label={label}>
    <button type="button" className="at-sheet-handle" aria-label={`Panel size: ${snap}. Tap to change, or drag.`}
      onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={onPointerUp} onPointerCancel={() => { drag.current = null; sheet.current?.style.removeProperty("--sheet-drag"); }}
      onKeyDown={event => {
        if (event.key === "ArrowUp") { event.preventDefault(); onSnap(snap === "peek" ? "half" : "full"); }
        if (event.key === "ArrowDown") { event.preventDefault(); onSnap(snap === "full" ? "half" : "peek"); }
      }}><span aria-hidden="true" /></button>
    {children}
  </div>;
}
