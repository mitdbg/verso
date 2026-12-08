/**
 * Focus follows the reader to a new page's heading. A page that loads its data shows a
 * heading at once and replaces it when the data arrives; the request stays open until the
 * loaded heading has taken focus, unless the reader has moved focus elsewhere meanwhile.
 */
import { useEffect, type RefObject } from "react";

let pending = false;
let asked = 0;
export const requestHeadingFocus = () => { pending = true; asked = Date.now(); };

export function useHeadingFocus(heading: RefObject<HTMLElement | null>, loaded: boolean) {
  useEffect(() => {
    // A request is for the page being opened now; one left over from a page that was already
    // loaded must not pull focus much later.
    if (pending && Date.now() - asked > 10000) pending = false;
    if (!pending || !heading.current) return;
    const active = document.activeElement;
    if (active && active !== document.body && active.tagName !== "H1" && !active.hasAttribute("data-row") && !active.closest(".at-crumbs")) { pending = false; return; }
    heading.current.focus({ preventScroll: true });
    if (loaded) pending = false;
  }, [heading, loaded]);
}
