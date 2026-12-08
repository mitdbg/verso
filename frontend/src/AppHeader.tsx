/** Top header for Verso's map/detail shell: brand, search box, and section navigation. */
import { createContext, type MouseEvent, type ReactNode, type RefObject } from "react";
import type { KbId } from "./kbs";

export interface KbSwitch { current: KbId; go: (id: KbId) => void; switched?: RefObject<boolean> }
export const KbContext = createContext<KbSwitch>({ current: "provenance", go: () => {} });

/** A plain click stays in the app; a modified one opens the link the browser's way. */
export const plainClick = (e: MouseEvent) => e.button === 0 && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey;

/** Verso mark, inline SVG. */
export function BrandMark({ size = 18 }: { size?: number }) {
  return <svg width={size} height={size} viewBox="0 0 32 32" fill="none" aria-hidden="true">
    <circle cx="14.111" cy="17.889" r="11" stroke="currentColor" strokeWidth="2" />
    <circle cx="21.889" cy="10.111" r="7" stroke="currentColor" strokeWidth="1.8" />
    <circle cx="26.839" cy="5.161" r="2.2" fill="currentColor" />
  </svg>;
}

export function AppHeader({ onHome, search, sections, children }: {
  onHome?: () => void;
  others?: boolean;
  search?: ReactNode;
  sections?: ReactNode;
  children?: ReactNode;
}) {
  return <header className="at-header">
    <a className="at-brand" href="/provenance" onClick={e => { if (!onHome || !plainClick(e)) return; e.preventDefault(); onHome(); }}>
      <BrandMark /><span>Verso</span>
    </a>
    {search ?? <span className="at-header-gap" />}
    {sections}
    {children}
  </header>;
}
