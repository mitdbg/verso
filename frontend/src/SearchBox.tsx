import { useEffect, useId, useRef, useState } from "react";
import { api, plural, yearRange, type Lookup } from "./api";

export type SearchPick =
  | { kind: "place"; id: string } | { kind: "record"; id: string }
  | { kind: "period"; id: string } | { kind: "search"; q: string };

export interface Option { key: string; group: string; label: string; meta: string; pick: SearchPick }

/** Where the quick matches come from, and how they are worded. */
export interface SearchSource<T> { lookup: (q: string, signal: AbortSignal) => Promise<T & { query: string }>; options: (found: (T & { query: string }) | null, q: string) => Option[]; placeholder: string }
const ANCIENT: SearchSource<Lookup> = { lookup: (q, signal) => api.lookup(q, signal), options: (f, q) => options(f, q), placeholder: "Search places, works, authors, people, periods and records" };

function options(found: Lookup | null, q: string): Option[] {
  const out: Option[] = [];
  if (found) {
    found.places.forEach(p => out.push({ key: p.id, group: "Places", label: p.title, meta: plural(p.records, ["linked record", "linked records"]), pick: { kind: "place", id: p.id } }));
    found.authors.forEach(a => out.push({ key: a.id, group: "Authors", label: a.name, meta: a.evidence ? plural(a.evidence, ["linked record", "linked records"]) : "Author", pick: { kind: "record", id: a.id } }));
    (found.people || []).forEach(x => out.push({ key: x.id, group: "People", label: x.name, meta: [yearRange(x.start_year, x.end_year), x.description].filter(Boolean).join(" · ") || "Person", pick: { kind: "record", id: x.id } }));
    found.works.forEach(w => out.push({ key: w.id, group: "Works", label: w.title, meta: [w.author, w.counts.papyri ? `${w.counts.papyri.toLocaleString()} papyri` : ""].filter(Boolean).join(" · "), pick: { kind: "record", id: w.id } }));
    found.periods.forEach(p => out.push({ key: p.id, group: "Periods", label: p.short, meta: `${yearRange(p.start, p.end)} · show on map`, pick: { kind: "period", id: p.id } }));
  }
  if (q.trim()) out.push({ key: "search", group: "Everything", label: `Search all records for “${q.trim()}”`, meta: "Papyri, inscriptions, dictionary entries…", pick: { kind: "search", q: q.trim() } });
  return out;
}

/** The one search box: quick matches as you type, Enter for a full search. */
export function SearchBox<T = Lookup>({ initial, onPick, compact, source = ANCIENT as unknown as SearchSource<T> }: { initial: string; onPick: (pick: SearchPick) => void; compact?: boolean; source?: SearchSource<T> }) {
  const [text, setText] = useState(initial);
  const [found, setFound] = useState<(T & { query: string }) | null>(null);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const listId = useId();
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => { setText(initial); }, [initial]);
  useEffect(() => {
    const q = text.trim();
    if (q.length < 2) { setFound(null); return; }
    const controller = new AbortController();
    const timer = setTimeout(() => {
      source.lookup(q, controller.signal).then(setFound).catch(() => { /* quick matches are optional */ });
    }, 140);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [text]);
  const list = source.options(found && found.query === text.trim() ? found : null, text);
  const choose = (option: Option | undefined) => {
    if (!option) return;
    setOpen(false); setActive(-1);
    if (option.pick.kind !== "search") setText("");
    input.current?.blur();
    onPick(option.pick);
  };
  let lastGroup = "";
  return <form className={`at-searchbox${compact ? " at-searchbox-compact" : ""}`} role="search" onSubmit={event => {
    event.preventDefault();
    choose(active >= 0 ? list[active] : list[list.length - 1]);
  }}>
    <label htmlFor={`${listId}-input`} className="at-sr">{source.placeholder}</label>
    <input id={`${listId}-input`} ref={input} type="search" data-global-search value={text} autoComplete="off" spellCheck={false}
      placeholder={compact ? "Search" : source.placeholder}
      role="combobox" aria-expanded={open && list.length > 0} aria-controls={listId} aria-autocomplete="list"
      aria-activedescendant={active >= 0 ? `${listId}-${active}` : undefined}
      onChange={event => { setText(event.target.value); setOpen(true); setActive(-1); }}
      onFocus={() => setOpen(true)}
      onBlur={() => setTimeout(() => setOpen(false), 120)}
      onKeyDown={event => {
        if (event.key === "ArrowDown") { event.preventDefault(); setOpen(true); setActive(i => Math.min(list.length - 1, i + 1)); }
        else if (event.key === "ArrowUp") { event.preventDefault(); setActive(i => Math.max(-1, i - 1)); }
        else if (event.key === "Escape" && open && list.length > 0) { event.preventDefault(); setOpen(false); setActive(-1); }
      }} />
    {!compact && <kbd aria-hidden="true">/</kbd>}
    {open && list.length > 0 && <ul id={listId} role="listbox" className="at-suggest" aria-label="Quick matches">
      {list.map((option, i) => {
        const header = option.group !== lastGroup ? option.group : null;
        lastGroup = option.group;
        return <li key={`${option.group}-${option.key}`} id={`${listId}-${i}`} role="option" aria-selected={i === active}
          className={header ? "at-suggest-first" : undefined}
          onMouseDown={event => { event.preventDefault(); choose(option); }} onMouseEnter={() => setActive(i)}>
          {header && <span className="at-suggest-group" aria-hidden="true">{header}</span>}
          <span className="at-suggest-label">{option.label}</span>
          <span className="at-suggest-meta">{option.meta}</span>
        </li>;
      })}
    </ul>}
  </form>;
}
