/**
 * Unified Verso header: brand mark, live page search OR global typeahead lookup
 * (Works + Places via /api/atlas/provenance/works/lookup), section nav, and
 * persistent Research Case drawer button.
 */
import { useEffect, useRef, useState } from "react";
import { plainClick } from "../AppHeader";
import { countryName, fmt, KIND_WORDS, works, type LookupAnswer } from "../provenanceWorks";
import { EMPTY_FIND, findUrl } from "./findModel";
import { SearchBox, useLive } from "./parts";
import { actorUrl, placeUrl } from "./placesModel";
import { fileUrl } from "./recordModel";
import { navigateTo } from "./router";
import { toggleCaseDrawer, useCaseStore } from "./caseStore";
import { logout, openAuthModal, useAuth } from "./authStore";
import { VisualSearchModal } from "./VisualSearchModal";

const thumbUrl = (file: string) => `/api/atlas/provenance/images/${encodeURIComponent(file)}`;

/** The section a page belongs to, marked in the header; "none" for the start page. */
export type Section = "find" | "review" | "ocr" | "places" | "network" | "sources" | "map" | "ask" | "none";
/** A page's own search: the words in its address, what the box says it searches, and where typing goes. */
export interface PageSearch { q: string; /** "findings", "places": the box reads "Search findings". */ what: string; hint: string; onLive: (words: string, push: boolean) => void }
export const RECORDS_HINT = "number, dealer, artist, place, or title";

const NOWHERE = () => undefined;

/** Reusable 4-group instant omnibox used in both PvHeader and StartPage. */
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
    }, 140);
    return () => {
      clearTimeout(timer);
      ctrl.abort();
    };
  }, [q]);

  if (q.length < 2 || !data) return null;
  const nums = data.numbers ?? [];
  const actors = data.actors ?? [];
  const hasNumbers = nums.length > 0;
  const hasActors = actors.length > 0;
  const hasWorks = data.works.length > 0;
  const hasPlaces = data.places.length > 0;
  if (!hasNumbers && !hasActors && !hasWorks && !hasPlaces) return null;

  return (
    <div className={`pv-typeahead is-${anchor}`} role="listbox" aria-label="Quick matches">
      {hasNumbers && (
        <div className="pv-typeahead-group">
          <div className="pv-typeahead-head">Exact identifiers</div>
          {nums.slice(0, 4).map(n => (
            <button
              key={`num-${n.id}`}
              type="button"
              role="option"
              className="pv-typeahead-item"
              onMouseDown={e => {
                e.preventDefault();
                onSelect();
                navigateTo(fileUrl(n.id));
              }}
            >
              <span className="pv-typeahead-row">
                <span className="pv-typeahead-badge">{n.number_label}: {n.verbatim}</span>
                <span className="pv-typeahead-title">{n.title || n.id}</span>
              </span>
              <span className="pv-typeahead-meta">{[n.artist, n.kind_label].filter(Boolean).join(" · ") || n.id}</span>
            </button>
          ))}
        </div>
      )}
      {hasActors && (
        <div className="pv-typeahead-group">
          <div className="pv-typeahead-head">People, dealers &amp; agencies</div>
          {actors.slice(0, 4).map(a => (
            <button
              key={`act-${a.id}`}
              type="button"
              role="option"
              className="pv-typeahead-item"
              onMouseDown={e => {
                e.preventDefault();
                onSelect();
                navigateTo(actorUrl(a.id));
              }}
            >
              <span className="pv-typeahead-title">{a.label}</span>
              <span className="pv-typeahead-meta">
                {a.claims > 0 ? `${fmt(a.claims)} attributed ${a.claims === 1 ? "claim" : "claims"}` : "Provenance actor"}
              </span>
            </button>
          ))}
        </div>
      )}
      {hasWorks && (
        <div className="pv-typeahead-group">
          <div className="pv-typeahead-head">Works &amp; dossiers</div>
          {data.works.slice(0, 5).map(w => (
            <button
              key={w.id}
              type="button"
              role="option"
              className={`pv-typeahead-item${w.picture ? " has-thumb" : ""}`}
              onMouseDown={e => {
                e.preventDefault();
                onSelect();
                navigateTo(fileUrl(w.id));
              }}
            >
              {w.picture && <img src={thumbUrl(w.picture)} alt="" className="pv-typeahead-thumb" loading="lazy" />}
              <span className="pv-typeahead-copy">
                <span className="pv-typeahead-title">{w.title || w.id}</span>
                <span className="pv-typeahead-meta">{[w.artist, w.place, w.kind_label].filter(Boolean).join(" · ") || w.id}</span>
              </span>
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

export function PvHeader({ search, noSearch, onFind, current = "find" }: {
  /** The page's own list to search. Without it the box searches the records with live typeahead. */ search?: PageSearch;
  /** The page has its own box in the page (the start page). */ noSearch?: boolean;
  /** Explore was chosen while already on it. */ onFind?: () => void;
  /** Deprecated: kept optional for callers. */ onMap?: () => void;
  /** The section this page belongs to. */ current?: Section;
  /** Deprecated: kept optional for backwards compatibility. */ tone?: "light" | "dark";
}) {
  const live = useLive(search?.q ?? "", search ? search.onLive : NOWHERE);
  const box = useRef<HTMLInputElement>(null);
  const [focused, setFocused] = useState(false);
  const [photoOpen, setPhotoOpen] = useState(false);
  const [accountMenu, setAccountMenu] = useState(false);
  const { items: caseItems } = useCaseStore();
  const auth = useAuth();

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
  const showOmnibox = (!search || search.what === "records") && focused;
  return (
    <>
      <header className="pv-header">
        <a className="pv-brand" href="/">
          <svg className="pv-brand-mark" width="18" height="18" viewBox="0 0 20 20" fill="none" aria-hidden="true">
            <rect x="2.5" y="2.5" width="15" height="15" rx="2" stroke="currentColor" strokeWidth="1.6" />
            <path d="M6 7h8M6 10.5h5.5M6 14h4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
            <circle cx="14" cy="13.5" r="1.5" fill="var(--pv-gold)" />
          </svg>
          <span>Verso</span>
        </a>
        {noSearch ? (
          <span className="pv-header-gap" />
        ) : (
          <div
            className="pv-search-wrap"
            onFocus={() => setFocused(true)}
            onBlur={() => window.setTimeout(() => setFocused(false), 140)}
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
            >
              <button
                type="button"
                className="pv-photo-icon-btn"
                title="Search by photograph"
                aria-label="Search by photograph"
                onMouseDown={e => e.preventDefault()}
                onClick={() => { setFocused(false); setPhotoOpen(true); }}
              >
                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
                  <path d="M4 7h3l2-2h6l2 2h3a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1Z" />
                  <circle cx="12" cy="13" r="3.5" />
                </svg>
              </button>
            </SearchBox>
            {showOmnibox && (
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
      {auth.authenticated && auth.user ? (
        <div
          className="pv-account-wrap"
          onBlur={e => {
            if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setAccountMenu(false);
          }}
        >
          <button
            type="button"
            className="pv-account-trigger"
            aria-expanded={accountMenu}
            aria-haspopup="menu"
            onClick={() => setAccountMenu(o => !o)}
          >
            <span className="pv-account-avatar" aria-hidden="true">
              {(auth.user.display_name || auth.user.email || "U").slice(0, 1).toUpperCase()}
            </span>
            <span className="pv-account-name">{auth.user.display_name || auth.user.email}</span>
          </button>
          {accountMenu && (
            <div className="pv-account-menu" role="menu">
              <div className="pv-account-head">
                <strong>{auth.user.display_name}</strong>
                <small>{auth.user.email}</small>
              </div>
              <button
                type="button"
                role="menuitem"
                onClick={() => { setAccountMenu(false); toggleCaseDrawer(); }}
              >
                Workspaces &amp; briefs
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => { setAccountMenu(false); void logout(); }}
              >
                Sign out
              </button>
            </div>
          )}
        </div>
      ) : (
        <button
          type="button"
          className="pv-signin-trigger"
          onClick={() => openAuthModal()}
        >
          Sign in
        </button>
      )}
      </header>
      <VisualSearchModal open={photoOpen} onClose={() => setPhotoOpen(false)} />
    </>
  );
}
