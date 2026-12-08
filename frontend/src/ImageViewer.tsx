/**
 * Records' images, large: every image of the set side by side, front and back together, each one
 * zoomed and moved on its own. Keys act on the pane with focus: + - 0 zoom, arrows move, r turns.
 */
import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent, type WheelEvent } from "react";
import { createPortal } from "react-dom";
import { ArrowClockwise, ArrowsOut, Minus, Plus, X } from "@phosphor-icons/react";
import { provenance, type ImageCredit, type RecordImage } from "./api";

export const imageSrc = (image: RecordImage) => image.file ? provenance.imageUrl(image.file) : image.url || "";

/** The end of an image's caption: its rights, and for a CC BY image the credit, its page, its licence and the change made. */
export function ImageRights({ image }: { image: ImageCredit & { rights: string } }) {
  if (!image.credit) return <>{image.rights}</>;
  return <>Credit: {image.credit}. <a href={image.source_url} target="_blank" rel="noreferrer noopener">File page<span className="at-sr"> (opens in a new tab)</span></a>. <a href={image.licence_url} target="_blank" rel="noreferrer noopener license">{image.rights}<span className="at-sr"> (opens in a new tab)</span></a>. {image.change}</>;
}

/** A catalogue entry for an image: what it is, then where it comes from and on what terms. */
export function ImageCaption({ image }: { image: ImageCredit & { rights: string; caption: string; source: string } }) {
  return <figcaption className="at-caption"><span className="at-cap">{image.caption.replace(/\.$/, "")}.</span> <span className="at-credit">{image.source}. <ImageRights image={image} /></span></figcaption>;
}

/** An image that says so when it does not load, and points at the original. */
export function RecordPicture({ image, className, onOpen, alt }: { image: RecordImage; className?: string; onOpen?: () => void; alt?: string }) {
  const [failed, setFailed] = useState(false);
  const src = imageSrc(image);
  if (failed) return <p className="at-img-failed">This image did not load{image.url ? " from the National Archives" : ""}. {image.url && <a href={image.url} target="_blank" rel="noreferrer noopener">Try the original</a>}</p>;
  const picture = <img className={className} src={src} alt={alt ?? image.caption} loading="lazy" referrerPolicy="no-referrer" onError={() => setFailed(true)} />;
  return onOpen ? <button type="button" className="at-img-open" onClick={onOpen} aria-label={`Open large: ${image.caption}`}>{picture}</button> : picture;
}

const clamp = (value: number, low: number, high: number) => Math.min(high, Math.max(low, value));

function Pane({ image, autoFocus, reading, readingLabel }: { image: RecordImage; autoFocus: boolean;
  /** A typed reading of this image, shown under it line by line so the two can be read against each other. */ reading?: string; readingLabel?: string }) {
  const [view, setView] = useState({ scale: 1, x: 0, y: 0, turn: 0 });
  const [failed, setFailed] = useState(false);
  const drag = useRef<{ x: number; y: number; id: number } | null>(null);
  const pane = useRef<HTMLDivElement>(null);
  useEffect(() => { if (autoFocus) pane.current?.focus({ preventScroll: true }); }, [autoFocus]);
  const zoom = (factor: number, cx = 0, cy = 0) => setView(v => {
    const scale = clamp(v.scale * factor, 1, 12);
    const k = scale / v.scale;
    return scale === 1 ? { ...v, scale, x: 0, y: 0 } : { ...v, scale, x: cx - (cx - v.x) * k, y: cy - (cy - v.y) * k };
  });
  const onWheel = (e: WheelEvent) => {
    if (!e.ctrlKey && !e.metaKey && view.scale === 1 && Math.abs(e.deltaY) < 1) return;
    const box = e.currentTarget.getBoundingClientRect();
    zoom(e.deltaY < 0 ? 1.25 : 0.8, e.clientX - box.left - box.width / 2, e.clientY - box.top - box.height / 2);
  };
  const onDown = (e: PointerEvent) => {
    if (view.scale === 1 || (e.target as HTMLElement).closest("button")) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    drag.current = { x: e.clientX - view.x, y: e.clientY - view.y, id: e.pointerId };
  };
  const onMove = (e: PointerEvent) => {
    const d = drag.current;
    if (d && d.id === e.pointerId) setView(v => ({ ...v, x: e.clientX - d.x, y: e.clientY - d.y }));
  };
  const onKey = (e: KeyboardEvent) => {
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const step = 60;
    const moves: Record<string, [number, number]> = { ArrowLeft: [step, 0], ArrowRight: [-step, 0], ArrowUp: [0, step], ArrowDown: [0, -step] };
    if (e.key === "+" || e.key === "=") zoom(1.25);
    else if (e.key === "-") zoom(0.8);
    else if (e.key === "0") setView(v => ({ ...v, scale: 1, x: 0, y: 0 }));
    else if (e.key === "r") setView(v => ({ ...v, turn: (v.turn + 90) % 360 }));
    else if (moves[e.key] && view.scale > 1) setView(v => ({ ...v, x: v.x + moves[e.key][0], y: v.y + moves[e.key][1] }));
    else return;
    e.preventDefault();
  };
  return <figure className={`at-pane${reading ? " has-reading" : ""}`}>
    <div ref={pane} className={`at-pane-stage${view.scale > 1 ? " is-zoomed" : ""}`} tabIndex={0} role="group" aria-label={`${image.caption}. Plus and minus zoom, arrows move, zero resets, r turns.`}
      onWheel={onWheel} onPointerDown={onDown} onPointerMove={onMove} onPointerUp={() => { drag.current = null; }} onKeyDown={onKey}>
      {failed ? <p className="at-img-failed">This image did not load. {image.url && <a href={image.url} target="_blank" rel="noreferrer noopener">Try the original</a>}</p>
        : <img src={imageSrc(image)} alt={image.caption} draggable={false} referrerPolicy="no-referrer" onError={() => setFailed(true)}
          style={{ transform: `translate(${view.x}px, ${view.y}px) scale(${view.scale}) rotate(${view.turn}deg)` }} />}
    </div>
    {reading && <div className="at-pane-reading" tabIndex={0} role="group" aria-label={readingLabel || "Reading of this image"}>
      {readingLabel && <p>{readingLabel}</p>}<pre>{reading}</pre></div>}
    <div className="at-pane-bar">
      <button type="button" aria-label="Zoom in" onClick={() => zoom(1.5)}><Plus size={14} aria-hidden="true" /></button>
      <button type="button" aria-label="Zoom out" onClick={() => zoom(1 / 1.5)}><Minus size={14} aria-hidden="true" /></button>
      <button type="button" aria-label="Fit" onClick={() => setView(v => ({ ...v, scale: 1, x: 0, y: 0 }))}><ArrowsOut size={14} aria-hidden="true" /></button>
      <button type="button" aria-label="Turn a quarter" onClick={() => setView(v => ({ ...v, turn: (v.turn + 90) % 360 }))}><ArrowClockwise size={14} aria-hidden="true" /></button>
      <span className="at-pane-zoom">{Math.round(view.scale * 100)}%</span>
      <ImageCaption image={image} />
      {image.url && <a href={image.url} target="_blank" rel="noreferrer noopener">Original<span className="at-sr"> (opens in a new tab)</span></a>}
    </div>
  </figure>;
}

export function ImageViewer({ images, title, onClose, readings, readingLabel }: { images: RecordImage[]; title: string; onClose: () => void;
  /** A typed reading for each image, in the images' order; a missing one leaves its image alone. */ readings?: (string | undefined)[]; readingLabel?: string }) {
  const dialog = useRef<HTMLDivElement>(null);
  // Taken while rendering: a pane takes focus in its own effect, which runs before this one's.
  const [before] = useState(() => document.activeElement as HTMLElement | null);
  // A ref, so a parent's render does not run the effect's cleanup while the viewer is open.
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const keys = (e: globalThis.KeyboardEvent) => {
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close.current(); return; }
      if (e.key !== "Tab" || !dialog.current) return;
      const stops = [...dialog.current.querySelectorAll<HTMLElement>("button, a[href], [tabindex='0']")];
      const first = stops[0], last = stops[stops.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    };
    addEventListener("keydown", keys, true);
    return () => { removeEventListener("keydown", keys, true); before?.focus?.({ preventScroll: true }); };
  }, [before]);
  // At the top of the page, not inside the panel: on a phone the panel is a sheet under the site's header, and the header
  // would cover the viewer's title and its Close button.
  return createPortal(<div ref={dialog} className="at-viewer" role="dialog" aria-modal="true" aria-label={`Images: ${title}`}>
    <header className="at-viewer-head">
      <h2>{title}</h2>
      <p>Scroll or + and - to zoom, drag to move, r to turn, Esc to close</p>
      <button type="button" onClick={onClose} aria-label="Close the images"><X size={18} aria-hidden="true" /><span>Close</span></button>
    </header>
    <div className="at-viewer-panes" data-count={Math.min(images.length, 4)}>
      {images.map((image, i) => <Pane key={`${imageSrc(image)}|${i}`} image={image} autoFocus={i === 0} reading={readings?.[i]} readingLabel={readingLabel} />)}
    </div>
  </div>, document.body);
}
