/**
 * Start, Places, one place, and Sources: the addresses of Art provenance's own pages, which of the two layouts an
 * address opens, and the few things these pages work out from the service's answers.
 */
import { countryName, type FilterPlace, type ProvConfig, type SourceInfo } from "../provenanceWorks";
import { isComparePath } from "./compareModel";
import { isFindPath, PLACE_TYPES } from "./findModel";
import { fileId } from "./recordModel";
import { isReviewPath } from "./reviewModel";
import { isAskPath } from "./askModel";
import { isNetworkPath, NETWORK_PATH } from "./networkModel";

/** Find, shown as a map: the map of Art provenance. */
export const MAP_VIEW = "/provenance/find?view=map";
export const START_PATH = "/provenance", PLACES_PATH = "/provenance/places", COLLECTIONS_PATH = "/provenance/collections", SALES_PATH = "/provenance/sales", SOURCES_PATH = "/provenance/sources", OCR_QUEUE_PATH = "/provenance/ocr-queue", FRAMEWORKS_PATH = "/provenance/frameworks";
export { NETWORK_PATH };
const trim = (pathname: string) => pathname.replace(/\/+$/, "") || "/";
export const placeUrl = (id: string) => `/provenance/place/${encodeURIComponent(id)}`;
export const actorUrl = (id: string) => `/provenance/actor/${id.split("/").map(encodeURIComponent).join("/")}`;
export const collectionUrl = (slug: string) => `/provenance/collection/${slug.split("/").map(encodeURIComponent).join("/")}`;
export const saleUrl = (slug: string) => `/provenance/sale/${slug.split("/").map(encodeURIComponent).join("/")}`;
export const entityUrl = (type: "person" | "organization", slug: string) => `/provenance/entity/${type}/${slug.split("/").map(encodeURIComponent).join("/")}`;
export const briefUrl = (slug: string) => `/provenance/brief/${encodeURIComponent(slug)}`;
/** The place a place address names, or "". */
export function placeId(pathname: string): string {
  const m = /^\/provenance\/place\/([^/]+)\/?$/.exec(pathname);
  if (!m) return "";
  try { return decodeURIComponent(m[1]); } catch { return m[1]; }
}
/** The actor id from `/provenance/actor/<id>`, or "". */
export function actorId(pathname: string): string {
  const m = /^\/provenance\/actor\/(.+?)\/?$/.exec(pathname);
  if (!m) return "";
  try { return decodeURIComponent(m[1]); } catch { return m[1]; }
}
/** The shared brief slug from `/provenance/brief/<slug>`, or "". */
export function briefSlug(pathname: string): string {
  const m = /^\/provenance\/brief\/([^/]+)\/?$/.exec(pathname);
  if (!m) return "";
  try { return decodeURIComponent(m[1]); } catch { return m[1]; }
}

/** The collection slug from `/provenance/collection/<slug>`, or "". */
export function collectionId(pathname: string): string {
  const m = /^\/provenance\/collection\/(.+?)\/?$/.exec(pathname);
  if (!m) return "";
  try { return decodeURIComponent(m[1]); } catch { return m[1]; }
}
/** The sale slug from `/provenance/sale/<slug>`, or "". */
export function saleId(pathname: string): string {
  const m = /^\/provenance\/sale\/(.+?)\/?$/.exec(pathname);
  if (!m) return "";
  try { return decodeURIComponent(m[1]); } catch { return m[1]; }
}
/** The entity type & slug from `/provenance/entity/<person|organization>/<slug>`, or null. */
export function entityParams(pathname: string): { type: "person" | "organization"; id: string } | null {
  const m = /^\/provenance\/entity\/(person|organization)\/(.+?)\/?$/.exec(pathname);
  if (!m) return null;
  const type = m[1] as "person" | "organization";
  try { return { type, id: decodeURIComponent(m[2]) }; } catch { return { type, id: m[2] }; }
}

/** The work id from a legacy `/provenance/work/<id>` address, or "". */
export function legacyWorkId(pathname: string): string {
  const m = /^\/provenance\/work\/(.+?)\/?$/.exec(pathname);
  if (!m) return "";
  try { return decodeURIComponent(m[1]); } catch { return m[1]; }
}

export type Page = "start" | "find" | "compare" | "file" | "review" | "ask" | "network" | "places" | "place" | "collections" | "collection" | "sales" | "sale" | "entity" | "actor" | "brief" | "sources" | "ocr-queue" | "frameworks" | "map";
/** Unified Verso router: every address opens in the single Verso workbench layout. */
export function pageOf(pathname: string): Page {
  const p = trim(pathname);
  if (p === "/" || p === START_PATH) return "start";
  if (isFindPath(p)) return "find";
  if (isComparePath(p)) return "compare";
  if (fileId(p) || legacyWorkId(p)) return "file";
  if (isReviewPath(p)) return "review";
  if (isAskPath(p)) return "ask";
  if (isNetworkPath(p)) return "network";
  if (p === PLACES_PATH) return "places";
  if (placeId(p)) return "place";
  if (p === COLLECTIONS_PATH) return "collections";
  if (collectionId(p)) return "collection";
  if (p === SALES_PATH) return "sales";
  if (saleId(p)) return "sale";
  if (entityParams(p)) return "entity";
  if (actorId(p)) return "actor";
  if (briefSlug(p)) return "brief";
  if (p === SOURCES_PATH) return "sources";
  if (p === OCR_QUEUE_PATH) return "ocr-queue";
  if (p === FRAMEWORKS_PATH) return "frameworks";
  return "map";
}
/**
 * Unified Verso layout: always "new" so root `/`, `/provenance/work/...`, and `/provenance/map`
 * stay inside one cohesive Verso shell with zero Ancient-World split-brain reloads.
 */
export function layoutOf(_pathname: string, current: "new" | "map" | null = null, mapMarked = false): "new" | "map" {
  void _pathname;
  void current;
  void mapMarked;
  return "new";
}

/** A place type in the singular, for one place's page. */
const TYPE_ONE: Record<string, string> = { collecting: "Collecting point", depot: "Depot", museum: "Museum", site: "Site", town: "Town" };
export const typeOne = (kind: string) => TYPE_ONE[kind] || kind;

/** How many places there are of each type, for the tabs; only the types present, most places first. */
export function typeCounts(places: Pick<FilterPlace, "kind">[]): { kind: string; label: string; count: number }[] {
  const n: Record<string, number> = {};
  for (const p of places) n[p.kind] = (n[p.kind] || 0) + 1;
  return Object.entries(n).sort((a, b) => b[1] - a[1]).map(([kind, count]) => ({ kind, label: PLACE_TYPES[kind] || kind, count }));
}
/**
 * The tabs of a narrowed list: the types in the order the whole list has them, so a tab stays where it was, each with
 * the places it would list now; a type with none has no tab, except the one in use.
 */
export function typeTabs(all: Pick<FilterPlace, "kind">[], narrowed: Pick<FilterPlace, "kind">[], current: string): { kind: string; label: string; count: number }[] {
  const now = Object.fromEntries(typeCounts(narrowed).map(t => [t.kind, t.count]));
  return typeCounts(all).map(t => ({ ...t, count: now[t.kind] ?? 0 })).filter(t => t.count > 0 || t.kind === current);
}
export const PLACE_SORTS = ["works", "name", "type", "country"] as const;
export type PlaceSort = typeof PLACE_SORTS[number];
export const PLACES_PAGE = 100;
/** What the Places address says: the words searched, the type's tab, a country, the order and the page. */
export interface PlacesState { q: string; type: string; country: string; sort: PlaceSort; desc: boolean; page: number }
/** Places open with the most works first. */
export const EMPTY_PLACES: PlacesState = { q: "", type: "", country: "", sort: "works", desc: true, page: 1 };
export function parsePlaces(search: string): PlacesState {
  const p = new URLSearchParams(search);
  const text = (k: string) => (p.get(k) || "").trim();
  const sort = (PLACE_SORTS as readonly string[]).includes(text("sort")) ? text("sort") as PlaceSort : "works";
  return { q: text("q"), type: /^[a-z]{1,20}$/.test(text("type")) ? text("type") : "", country: /^[A-Za-z]{2}$/.test(text("country")) ? text("country").toUpperCase() : "", sort,
    desc: p.has("desc") ? p.get("desc") === "1" : sort === "works",
    page: /^\d{1,5}$/.test(text("page")) && Number(text("page")) > 0 ? Number(text("page")) : 1 };
}
export function placesUrl(s: PlacesState): string {
  const p = new URLSearchParams();
  if (s.q) p.set("q", s.q);
  if (s.type) p.set("type", s.type);
  if (s.country) p.set("country", s.country);
  if (s.sort !== "works") p.set("sort", s.sort);
  if (s.desc !== (s.sort === "works")) p.set("desc", s.desc ? "1" : "0");
  if (s.page > 1) p.set("page", String(s.page));
  const text = p.toString();
  return PLACES_PATH + (text ? `?${text}` : "");
}
/** The countries the places are in, most places first, for the Country filter. */
export function countryCounts(places: Pick<FilterPlace, "country">[]): { id: string; name: string; count: number }[] {
  const n: Record<string, number> = {};
  for (const p of places) if (p.country) n[p.country] = (n[p.country] || 0) + 1;
  return Object.entries(n).map(([id, count]) => ({ id, name: countryName(id) || id, count })).sort((a, b) => b.count - a.count || a.name.localeCompare(b.name));
}
/**
 * The places the page lists: those whose name or country holds the words searched, of the type and in the country
 * chosen (either left out by passing ""), in the order asked for. Equal places fall back to the name.
 */
export function listPlaces(places: FilterPlace[], s: Pick<PlacesState, "q" | "type" | "country" | "sort" | "desc">): FilterPlace[] {
  const said = s.q.trim().toLowerCase();
  const kept = places.filter(p => (!s.type || p.kind === s.type) && (!s.country || p.country === s.country)
    && (!said || p.name.toLowerCase().includes(said) || countryName(p.country).toLowerCase().includes(said)));
  const by: Record<PlaceSort, (a: FilterPlace, b: FilterPlace) => number> = {
    works: (a, b) => a.works - b.works, name: (a, b) => a.name.localeCompare(b.name),
    type: (a, b) => typeOne(a.kind).localeCompare(typeOne(b.kind)), country: (a, b) => countryName(a.country).localeCompare(countryName(b.country)),
  };
  const turn = s.desc ? -1 : 1;
  return kept.sort((a, b) => turn * by[s.sort](a, b) || a.name.localeCompare(b.name));
}

/** Who a source's records come from: its one provider, or how many and the two largest. */
export function providerLine(s: Pick<SourceInfo, "institutions">): string {
  const i = s.institutions;
  if (!i.length) return "";
  if (i.length === 1) return i[0].name;
  const top = i.slice(0, 2).map(x => x.name).join(", ");
  return i.length === 2 ? top : `${i.length.toLocaleString("en-US")} providers, most from ${top}`;
}
/** A source's terms of use as the export records them: its licence, else its rights statement, else nothing. */
export function licenceLine(s: Pick<SourceInfo, "licences" | "rights">): string {
  const all = [...(s.licences || []), ...s.rights].filter(x => x.name);
  if (!all.length) return "";
  const top = [...all].sort((a, b) => b.records - a.records)[0].name.replace(/\.$/, "");
  return all.length > 1 ? `${top} (+${all.length - 1} more)` : top;
}
/** Whether a source's records are joined into works, and how many works. */
export const linkedWorks = (s: Pick<SourceInfo, "work" | "works">): number | null => s.work === false || !s.works ? null : s.works;
/** The whole holding in numbers, for the line under a title. */
export function totals(cfg: ProvConfig): { records: number; sources: number; works: number; date: string } {
  const date = new Date(cfg.exported_at);
  return { records: cfg.sources.reduce((n, s) => n + s.records, 0), sources: cfg.sources.filter(s => s.records > 0).length, works: cfg.works,
    date: Number.isNaN(date.getTime()) ? "" : date.toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" }) };
}
