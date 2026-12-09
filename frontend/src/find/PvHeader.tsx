/**
 * The header of Verso's workbench pages: the brand, the page's one search box, and the
 * sections. The box searches what the page lists (records, findings, places) and the list follows the typing; on a
 * page with no list of its own it searches the records and opens them on Enter.
 */
import { useEffect, useRef } from "react";
import { plainClick } from "../AppHeader";
import { EMPTY_FIND, findUrl } from "./findModel";
import { SearchBox, useLive } from "./parts";

/** The section a page belongs to, marked in the header; "none" for the start page. */
export type Section = "find" | "review" | "places" | "network" | "sources" | "map" | "ask" | "none";
/** A page's own search: the words in its address, what the box says it searches, and where typing goes. */
export interface PageSearch { q: string; /** "findings", "places": the box reads "Search findings". */ what: string; hint: string; onLive: (words: string, push: boolean) => void }
export const RECORDS_HINT = "number, name or title";

const NOWHERE = () => undefined;
export function PvHeader({ search, noSearch, onFind, onMap, current = "find" }: {
  /** The page's own list to search. Without it the box searches the records. */ search?: PageSearch;
  /** The page has its own box in the page (the start page). */ noSearch?: boolean;
  /** Records was chosen while already on it. */ onFind?: () => void;
  /** On Records: show the result in hand as a map without leaving the page. */ onMap?: () => void;
  /** The section this page belongs to. */ current?: Section;
}) {
  const live = useLive(search?.q ?? "", search ? search.onLive : NOWHERE);
  const box = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const slash = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (e.key !== "/" || e.metaKey || e.ctrlKey || e.altKey) return;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
      if (!box.current) return;
      e.preventDefault(); box.current.focus(); box.current.select();
    };
    addEventListener("keydown", slash);
    return () => removeEventListener("keydown", slash);
  }, []);
  const what = search?.what ?? "records";
  return <header className="pv-header">
    <a className="pv-brand" href="/provenance">Verso</a>
    {noSearch ? <span className="pv-header-gap" /> : <SearchBox look="bar" inputRef={box} hint="/" label={`Search ${what}`} placeholder={`Search ${what}: ${search?.hint ?? RECORDS_HINT}`}
      value={live.typed} onChange={live.setTyped} onRest={live.rest} onClear={search ? live.clear : undefined}
      onEnter={() => { if (search) live.enter(); else location.assign(findUrl({ ...EMPTY_FIND, q: live.typed.trim() })); }} />}
    <nav className="pv-nav" aria-label="Verso">
      <a href={findUrl(EMPTY_FIND)} aria-current={current === "find" ? "page" : undefined} onClick={e => { if (!onFind || !plainClick(e)) return; e.preventDefault(); onFind(); }}>Records</a>
      <a href="/provenance/review" aria-current={current === "review" ? "page" : undefined}>Review</a>
      <a href="/provenance/places" aria-current={current === "places" ? "page" : undefined}>Places</a>
      <a href="/provenance/network" aria-current={current === "network" ? "page" : undefined}>Network</a>
      <a href="/provenance/sources" aria-current={current === "sources" ? "page" : undefined}>Sources</a>
      <a href="/provenance/find?view=map" aria-current={current === "map" ? "page" : undefined} onClick={e => { if (!onMap || !plainClick(e)) return; e.preventDefault(); onMap(); }}>Map</a>
      <a href="/provenance/ask" aria-current={current === "ask" ? "page" : undefined}>Ask</a>
    </nav>
  </header>;
}
