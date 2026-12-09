/**
 * Unified Verso header: brand mark, live page search OR global typeahead lookup
 * (Works + Places via /api/atlas/provenance/works/lookup), section nav, and
 * persistent Research Case drawer button.
 */
import { useEffect, useRef, useState } from "react";
import { plainClick } from "../AppHeader";
import { countryName, KIND_WORDS, works, type LookupAnswer } from "../provenanceWorks";
import { EMPTY_FIND, findUrl } from "./findModel";
import { SearchBox, useLive } from "./parts";
import { placeUrl } from "./placesModel";
import { fileUrl } from "./recordModel";
import { navigateTo } from "./router";
import { toggleCaseDrawer, useCaseStore } from "./caseStore";

/** The section a page belongs to, marked in the header; "none" for the start page. */
export type Section = "find" | "review" | "ocr" | "places" | "network" | "sources" | "map" | "ask" | "none";
/** A page's own search: the words in its address, what the box says it searches, and where typing goes. */
export interface PageSearch { q: string; /** "findings", "places": the box reads "Search findings". */ what: string; hint: string; onLive: (words: string, push: boolean) => void }
export const RECORDS_HINT = "number, name or title";

const NOWHERE = () => undefined;

/** Reusable typeahead lookup popover used in both PvHeader and StartPage. */
export function GlobalTypeahead({
  value,
  onSelect,
  anchor = "bar",
}: {
  value: string;
  onSelect: () => void;
  anchor?: "bar" | "page";
}) {
  const [data, setData] = useState<LookupAnswer | null>(null);
  const q = value.trim();

  useEffect(() => {
    if (q.length < 2) {
      setData(null);
      return;
    }
    const ctrl = new AbortController();
    const timer = window.setTimeout(() => {
      works
        .lookup(q, ctrl.signal)
        .then(res => setData(res))
        .catch(() => {
          // ignore aborts or lookup errors
        });
    }, 160);
    return () => {
      clearTimeout(timer);
      ctrl.abort();
    };
  }, [q]);

  if (q.length < 2 || !data) return null;
  const hasWorks = data.works.length > 0;
  const hasPlaces = data.places.length > 0;
  if (!hasWorks && !hasPlaces) return null;

  return (
    <div className={`pv-typeahead is-${anchor}`} role="listbox" aria-label="Quick matches">
      {hasWorks && (
        <div className="pv-typeahead-group">
          <div className="pv-typeahead-head">Works &amp; Records</div>
          {data.works.slice(0, 6).map(w => (
            <button
              key={w.id}
              type="button"
              role="option"
              className="pv-typeahead-item"
              onMouseDown={e => {
                e.preventDefault();
                onSelect();
                navigateTo(fileUrl(w.id));
              }}
            >
              <span className="pv-typeahead-title">{w.title || w.id}</span>
              <span className="pv-typeahead-meta">{[w.artist, w.place].filter(Boolean).join(" · ") || w.id}</span>
            </button>
          ))}
        </div>
      )}
      {hasPlaces && (
        <div className="pv-typeahead-group">
          <div className="pv-typeahead-head">Places</div>
          {data.places.slice(0, 4).map(p => (
            <button
              key={p.id}
              type="button"
              role="option"
              className="pv-typeahead-item"
              onMouseDown={e => {
                e.preventDefault();
                onSelect();
                navigateTo(placeUrl(p.id));
              }}
            >
              <span className="pv-typeahead-title">{p.name}</span>
              <span className="pv-typeahead-meta">{[KIND_WORDS[p.kind] || p.kind, countryName(p.country)].filter(Boolean).join(" · ")}</span>
            </button>
          ))}
        </div>
      )}
      <button
        type="button"
        className="pv-typeahead-all"
        onMouseDown={e => {
          e.preventDefault();
          onSelect();
          navigateTo(findUrl({ ...EMPTY_FIND, q }));
        }}
      >
        Search all records for “{q}” →
      </button>
    </div>
  );
}

export function PvHeader({ search, noSearch, onFind, current = "find", tone = "light" }: {
  /** The page's own list to search. Without it the box searches the records with live typeahead. */ search?: PageSearch;
  /** The page has its own box in the page (the start page). */ noSearch?: boolean;
  /** Explore was chosen while already on it. */ onFind?: () => void;
  /** Deprecated: kept optional for callers. */ onMap?: () => void;
  /** The section this page belongs to. */ current?: Section;
  /** "dark" melts seamlessly into the obsidian homepage exhibition stage. */ tone?: "light" | "dark";
}) {
  const live = useLive(search?.q ?? "", search ? search.onLive : NOWHERE);
  const box = useRef<HTMLInputElement>(null);
  const [focused, setFocused] = useState(false);
  const { items: caseItems } = useCaseStore();

  useEffect(() => {
    const slash = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (e.key !== "/" || e.metaKey || e.ctrlKey || e.altKey) return;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
      if (!box.current) return;
      e.preventDefault();
      box.current.focus();
      box.current.select();
    };
    addEventListener("keydown", slash);
    return () => removeEventListener("keydown", slash);
  }, []);

  const what = search?.what ?? "records";
  return (
    <header className={`pv-header${tone === "dark" ? " is-dark" : ""}`}>
      <a className="pv-brand" href="/">
        <svg className="pv-brand-mark" width="18" height="18" viewBox="0 0 20 20" fill="none" aria-hidden="true">
          <rect x="2.5" y="2.5" width="15" height="15" rx="2" stroke="currentColor" strokeWidth="1.6" />
          <path d="M6 7h8M6 10.5h5.5M6 14h4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
          <circle cx="14" cy="13.5" r="1.5" fill={tone === "dark" ? "#c9a362" : "#936c33"} />
        </svg>
        <span>Verso</span>
      </a>
      {noSearch ? (
        <span className="pv-header-gap" />
      ) : (
        <div
          className="pv-search-wrap"
          onFocus={() => setFocused(true)}
          onBlur={() => window.setTimeout(() => setFocused(false), 120)}
        >
          <SearchBox
            look="bar"
            inputRef={box}
            hint="/"
            label={`Search ${what}`}
            placeholder={`Search ${what}: ${search?.hint ?? RECORDS_HINT}`}
            value={live.typed}
            onChange={live.setTyped}
            onRest={live.rest}
            onClear={search ? live.clear : () => live.setTyped("")}
            onEnter={() => {
              setFocused(false);
              if (search) live.enter();
              else navigateTo(findUrl({ ...EMPTY_FIND, q: live.typed.trim() }));
            }}
          />
          {!search && focused && (
            <GlobalTypeahead value={live.typed} onSelect={() => setFocused(false)} anchor="bar" />
          )}
        </div>
      )}
      <nav className="pv-nav" aria-label="Verso">
        <a
          href={findUrl(EMPTY_FIND)}
          aria-current={current === "find" || current === "map" || current === "places" || current === "network" ? "page" : undefined}
          onClick={e => { if (!onFind || !plainClick(e)) return; e.preventDefault(); onFind(); }}
        >
          Explore
        </a>
        <a
          href="/provenance/review"
          aria-current={current === "review" || current === "ocr" ? "page" : undefined}
        >
          Triage
        </a>
        <a
          href="/provenance/ask"
          aria-current={current === "ask" ? "page" : undefined}
        >
          Ask
        </a>
        <span className="pv-nav-sep" aria-hidden="true" />
        <a
          href="/provenance/sources"
          className="pv-nav-util"
          aria-current={current === "sources" ? "page" : undefined}
        >
          Data
        </a>
      </nav>
      <button
        type="button"
        className={`pv-case-trigger${caseItems.length > 0 ? " has-items" : ""}`}
        onClick={toggleCaseDrawer}
        aria-label={`Open research case (${caseItems.length} pinned)`}
      >
        <span>Case</span>
        {caseItems.length > 0 && <b>{caseItems.length}</b>}
      </button>
    </header>
  );
}
