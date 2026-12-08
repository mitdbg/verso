import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";

export const SIDEBAR_DEFAULT = 460;
export const SIDEBAR_MIN = 320;
const KEY = "atlas.sidebar.width";

export const maxWidth = () => Math.max(SIDEBAR_MIN, Math.round(window.innerWidth * 0.7));
export const clampWidth = (w: number) => Math.min(maxWidth(), Math.max(SIDEBAR_MIN, Math.round(w)));

function stored(): number {
  try {
    const v = Number(localStorage.getItem(KEY));
    return Number.isFinite(v) && v > 0 ? clampWidth(v) : SIDEBAR_DEFAULT;
  } catch { return SIDEBAR_DEFAULT; }
}
function save(w: number) {
  try { localStorage.setItem(KEY, String(w)); } catch { /* private window: keep it for this visit only */ }
}

/**
 * The sidebar width: drag the divider (one CSS variable write per animation
 * frame), arrow keys on the focused divider, double-click to reset. The width
 * is remembered per viewer in localStorage.
 */
export function useSidebar() {
  const [width, setWidth] = useState(stored);
  const [mode, setMode] = useState<"open" | "rail" | "hidden">("open");
  const widthRef = useRef(width);
  const frame = useRef(0);
  const shell = useRef<HTMLDivElement>(null);
  const apply = useCallback((w: number) => {
    widthRef.current = w;
    cancelAnimationFrame(frame.current);
    frame.current = requestAnimationFrame(() => shell.current?.style.setProperty("--sidebar-width", `${w}px`));
  }, []);
  useEffect(() => { shell.current?.style.setProperty("--sidebar-width", `${width}px`); }, [width]);
  useEffect(() => {
    const onResize = () => { const w = clampWidth(widthRef.current); if (w !== widthRef.current) { apply(w); setWidth(w); } };
    addEventListener("resize", onResize);
    return () => removeEventListener("resize", onResize);
  }, [apply]);
  const commit = (w: number) => { setWidth(w); save(w); };
  const onPointerDown = (event: PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    event.preventDefault();
    const handle = event.currentTarget;
    handle.setPointerCapture(event.pointerId);
    const startX = event.clientX, start = widthRef.current;
    document.body.classList.add("is-resizing");
    const move = (e: globalThis.PointerEvent) => apply(clampWidth(start + e.clientX - startX));
    const up = () => {
      handle.removeEventListener("pointermove", move);
      handle.removeEventListener("pointerup", up);
      handle.removeEventListener("pointercancel", up);
      document.body.classList.remove("is-resizing");
      commit(widthRef.current);
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", up);
    handle.addEventListener("pointercancel", up);
  };
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const step = event.shiftKey ? 80 : 20;
    let next: number | null = null;
    if (event.key === "ArrowLeft") next = widthRef.current - step;
    else if (event.key === "ArrowRight") next = widthRef.current + step;
    else if (event.key === "Home") next = SIDEBAR_MIN;
    else if (event.key === "End") next = maxWidth();
    else if (event.key === "Enter") next = SIDEBAR_DEFAULT;
    if (next === null) return;
    event.preventDefault();
    const w = clampWidth(next);
    apply(w); commit(w);
  };
  const reset = () => { apply(SIDEBAR_DEFAULT); commit(SIDEBAR_DEFAULT); };
  return { width, mode, setMode, shell, separator: { onPointerDown, onKeyDown, onDoubleClick: reset } };
}
