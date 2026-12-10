/**
 * Lightweight History-API SPA router for Verso.
 * Intercepts same-origin Verso links so switching between Home, Records, Review,
 * Places, Network, Sources, Map, Compare, Ask, and Record Dossiers is instant
 * with zero full-page reloads, preserving API cache and Case Drawer state.
 */

export const NAV_EVENT = "verso:navigate";

export function navigateTo(url: string, { replace = false }: { replace?: boolean } = {}): void {
  if (typeof window === "undefined") return;
  const target = new URL(url, window.location.origin);
  if (target.origin !== window.location.origin) {
    window.location.assign(url);
    return;
  }
  const next = target.pathname + target.search + target.hash;
  const current = window.location.pathname + window.location.search + window.location.hash;
  if (next === current) return;
  if (replace) {
    window.history.replaceState(null, "", next);
  } else {
    window.history.pushState(null, "", next);
  }
  window.dispatchEvent(new CustomEvent(NAV_EVENT, { detail: { url: next } }));
}

export function isVersoInternalPath(pathname: string): boolean {
  if (pathname === "/" || pathname === "/provenance") return true;
  if (pathname.startsWith("/provenance/")) return true;
  return false;
}

/**
 * Install a single document-level click delegate for plain clicks on internal
 * Verso `<a href="...">` links so every page benefits from SPA transitions.
 */
export function installLinkInterceptor(): () => void {
  const onClick = (e: MouseEvent) => {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const target = e.target as Element | null;
    const anchor = target?.closest?.("a[href]") as HTMLAnchorElement | null;
    if (!anchor) return;
    if (anchor.hasAttribute("download")) return;
    const targetAttr = anchor.getAttribute("target");
    if (targetAttr && targetAttr !== "_self") return;
    const rawHref = anchor.getAttribute("href") || "";
    if (!rawHref || rawHref.startsWith("#") || rawHref.startsWith("mailto:") || rawHref.startsWith("javascript:")) return;
    let parsed: URL;
    try {
      parsed = new URL(anchor.href);
    } catch {
      return;
    }
    if (parsed.origin !== window.location.origin) return;
    if (parsed.pathname.startsWith("/api/")) return;
    if (!isVersoInternalPath(parsed.pathname)) return;
    // Allow pure same-page hash jumps to behave natively
    if (parsed.pathname === window.location.pathname && parsed.search === window.location.search && parsed.hash) return;
    e.preventDefault();
    navigateTo(parsed.pathname + parsed.search + parsed.hash);
  };
  document.addEventListener("click", onClick);
  return () => document.removeEventListener("click", onClick);
}
