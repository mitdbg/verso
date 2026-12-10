/**
 * The record page: one work's file, each record shown as itself (services/atlas/workfile.py). This file holds the
 * page's address and the few things it works out from a record's own text; it adds no fact a record does not state.
 */
import { sourceWord, type FileRecord, type SourceInfo, type WorkAnswer, type WorkStop } from "../provenanceWorks";
import { dateWords } from "./findModel";
import { COMPARE_MAX } from "./compareModel";

export const FILE_PATH = "/provenance/file";
const segment = (id: string) => id.split("/").map(s => encodeURIComponent(s).replace(/%3A/gi, ":")).join("/");
export const fileUrl = (id: string) => `${FILE_PATH}/${segment(id)}`;
/** The record a file address names, or "" for any other address. */
export function fileId(pathname: string): string {
  if (!pathname.startsWith(`${FILE_PATH}/`)) return "";
  const rest = pathname.slice(FILE_PATH.length + 1).replace(/\/+$/, "");
  try { return decodeURIComponent(rest); } catch { return rest; }
}

/**
 * A line of a museum's ownership history as the museum publishes it, with the museum's own notes (which the export
 * keeps in braces after the step) set apart. Underscores mark a title in the note; they are dropped, the words kept.
 */
export function splitNotes(line: string): { step: string; notes: string[] } {
  const notes: string[] = [];
  const step = line.replace(/\{([^}]*)\}/g, (_, note: string) => { notes.push(note.replace(/_/g, "").trim()); return ""; }).trim();
  return { step, notes: notes.filter(Boolean) };
}

/** A record's citation as one line to copy: what it is, its holder's reference, its holder, and where it can be read. */
export function citeText(c: FileRecord["cite"]): string {
  const head = [c.artist, c.title].filter(Boolean).join(", ");
  return [head, c.identifier, c.source, c.uri].filter(Boolean).map(part => String(part).replace(/[.\s]+$/, "")).join(". ") + (c.uri ? "" : ".");
}

/** The records to open in Compare from a file: its own records and the others that state its numbers, at most six, this file's first. */
export function compareIds(w: Pick<WorkAnswer, "id" | "file">, extra: string[] = []): string[] {
  const own = w.file.records.map(r => r.id);
  return [...new Set([w.id, ...own, ...extra, ...w.file.numbers.others.items.map(o => o.id)])].slice(0, COMPARE_MAX);
}

/**
 * The places a file's records name, in the order of its path: the place, the first record's own words for it, and the
 * date as the record writes it. A step that names no place (an owner with no town, a museum's "…;") is not a place.
 */
export interface PlaceLine { n: number; id: string | null; name: string; kind: string; words: string; field: string; date: string; record: string; /** Set when the records name the place only on paper (a sale, a list), in the service's own words. */ paper: string }
export function placeLines(stops: WorkStop[]): PlaceLine[] {
  const out: PlaceLine[] = [];
  for (const s of stops) {
    const row = s.rows[0];
    const name = s.place?.name ?? row?.written;
    if (!row || !name) continue;
    out.push({ n: out.length + 1, id: s.place?.id ?? null, name, kind: s.place?.kind ?? "",
      words: row.words || row.written || "", field: row.field, date: dateWords(row.date_words), record: row.record_id, paper: s.paper || "" });
  }
  return out;
}

/** A record's kind in words: the service's own label, or the source's name where the service gave only the kind's key. */
export const kindWord = (r: Pick<FileRecord, "kind" | "kind_label">, sources?: Pick<SourceInfo, "kind" | "label">[] | null) =>
  r.kind_label && r.kind_label !== r.kind ? r.kind_label : sourceWord(r.kind, sources);

/** The sections a file has, for the links at its top: only those with something in them. */
export function sections(w: WorkAnswer): { id: string; label: string; count?: number }[] {
  const out: { id: string; label: string; count?: number }[] = [];
  if (w.file.numbers.stated.length) out.push({ id: "numbers", label: "Identifiers", count: w.file.numbers.stated.length });
  if (w.file.numbers.others.total) out.push({ id: "others", label: "Related", count: w.file.numbers.others.total });
  w.file.records.forEach((r, i) => out.push({ id: `record-${i}`, label: r.label || r.kind_label }));
  const places = placeLines(w.stops).length;
  if (places) out.push({ id: "places", label: "Locations", count: places });
  out.push({ id: "cite", label: "Citation" });
  return out;
}

/** The work-file service's names for what identifies an object, in a catalogue's words; one it adds later keeps its own name. */
const IDENT_LABEL: Record<string, string> = { artist: "Artist", catalogue: "Catalogue name", former: "Former attribution", date: "Date", material: "Object type / medium", size: "Dimensions", held: "Holder" };
export const identLabel = (row: { key: string; label: string }) => IDENT_LABEL[row.key] || row.label;

export interface ProvenanceStep {
  n: number;
  text: string;
  notes: string[];
  yearLabel: string;
  minYear: number | null;
  maxYear: number | null;
  wartime: boolean;
  isEllipsis: boolean;
  gapBefore?: { from: number; to: number };
}

/** Split a museum provenance line on top-level semicolons (ignoring semicolons inside (), [], or {}). */
function splitSemicolons(line: string): string[] {
  const parts: string[] = [];
  let buf = "";
  let paren = 0;
  let bracket = 0;
  let brace = 0;
  for (let i = 0; i < line.length; i++) {
    const ch = line[i];
    if (ch === "(") paren++;
    else if (ch === ")" && paren > 0) paren--;
    else if (ch === "[") bracket++;
    else if (ch === "]" && bracket > 0) bracket--;
    else if (ch === "{") brace++;
    else if (ch === "}" && brace > 0) brace--;
    if (ch === ";" && paren === 0 && bracket === 0 && brace === 0) {
      const t = buf.trim();
      if (t) parts.push(t);
      buf = "";
    } else {
      buf += ch;
    }
  }
  const tail = buf.trim();
  if (tail) parts.push(tail);
  return parts;
}

const YEAR_RE = /\b(1[4-9]\d{2}|20[0-2]\d)\b/g;

/**
 * Parse museum ownership history lines into a chronological timeline without inventing facts.
 * Extracts stated years and bracketed/braced scholarly notes, flags explicit 1933–1945 activity,
 * and annotates when consecutive dated entries jump across the 1933–1945 period.
 */
export function parseProvenanceTimeline(lines: string[]): ProvenanceStep[] {
  const rawSteps: string[] = [];
  for (const line of lines) {
    const { step, notes } = splitNotes(line);
    const chunks = splitSemicolons(step);
    if (chunks.length <= 1) {
      rawSteps.push(line);
    } else {
      chunks.forEach((c, idx) => {
        if (idx === chunks.length - 1 && notes.length > 0) {
          rawSteps.push(`${c} {${notes.join(" ")}}`);
        } else {
          rawSteps.push(c);
        }
      });
    }
  }

  const out: ProvenanceStep[] = [];
  let prevMaxYear: number | null = null;

  for (const raw of rawSteps) {
    const { step: afterBrace, notes: braceNotes } = splitNotes(raw);
    const bracketNotes: string[] = [];
    const text = afterBrace
      .replace(/\[([^\]]+)\]/g, (_, inner: string) => {
        const clean = inner.trim();
        if (clean) bracketNotes.push(clean);
        return "";
      })
      .replace(/\s{2,}/g, " ")
      .replace(/\s+([,.;:])/g, "$1")
      .replace(/;\s*$/, "")
      .trim();

    if (!text && braceNotes.length === 0 && bracketNotes.length === 0) continue;
    const isEllipsis = /^[.…\s;]+$/.test(text);
    const years = Array.from(text.matchAll(YEAR_RE), m => Number(m[1]));
    const minYear = years.length ? Math.min(...years) : null;
    const maxYear = years.length ? Math.max(...years) : null;
    const yearLabel = minYear === null ? "" : minYear === maxYear ? String(minYear) : `${minYear}–${maxYear}`;
    const wartime = years.some(y => y >= 1933 && y <= 1945);

    let gapBefore: { from: number; to: number } | undefined;
    if (prevMaxYear !== null && minYear !== null && prevMaxYear < 1933 && minYear > 1945) {
      gapBefore = { from: prevMaxYear, to: minYear };
    }
    if (maxYear !== null) prevMaxYear = maxYear;

    out.push({
      n: out.length + 1,
      text: isEllipsis ? "Undocumented interval (as marked by holding institution)" : text,
      notes: [...bracketNotes, ...braceNotes],
      yearLabel,
      minYear,
      maxYear,
      wartime,
      isEllipsis,
      gapBefore,
    });
  }
  return out;
}

/** Deduplicate identical place stops emitted from the same provenance clause while preserving order. */
export function dedupePlaceLines(lines: PlaceLine[]): PlaceLine[] {
  const seen = new Set<string>();
  const out: PlaceLine[] = [];
  for (const p of lines) {
    const key = `${(p.id || p.name).toLowerCase()}|${p.date.toLowerCase()}|${p.words.toLowerCase()}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({ ...p, n: out.length + 1 });
  }
  return out;
}
