/**
 * Every Atlas view lives in the URL so it can be linked, bookmarked and shared.
 *
 *   path   names the view: /, /places, /texts, /objects, /people, /search, /place/<id>, /record/<id>,
 *          /work/<id>, /author/<id>, /source/<id>, /about, /compare/<a>,<b>,
 *          /candidates (pairs of records that may be one object) and /pair/<a>,<b> (two of them compared)
 *   query  holds filters and list state: period, from, to, type, facet, ds, sort, page,
 *          show (which list a page shows), find (a list's filter box), q (the search)
 *   hash   holds the map and overlays: #map=<zoom>/<lat>/<lng>/<bearing>/<pitch>&base=…&layers=…&ask=…
 */
import type { Filter } from "./api";

export const VIEWS = ["overview", "places", "texts", "objects", "people", "search", "place", "record", "work", "author", "source", "about", "compare", "candidates", "pair"] as const;
export type ViewName = typeof VIEWS[number];
/** The three lists, and the views where the filter bar does something. */
export const SECTIONS: ViewName[] = ["places", "texts", "objects", "people"];
export const FILTERED_VIEWS: ViewName[] = ["places", "texts", "objects", "place"];
const WITH_ID: ViewName[] = ["place", "record", "work", "author", "source", "compare", "pair"];

export interface Route extends Filter {
  view: ViewName;
  /** The place, record, work, author or source shown; two place ids joined by a comma for a comparison. */
  id: string;
  /** The search text (search view only) and the result type chosen there. */
  q: string; stype: string;
  sort: string; page: string;
  /** Which list a page shows (a record type on a place, "works" in Texts) and its filter box. */
  show: string; find: string;
  /** "1" lists sub-sites as places of their own. */
  subs: string;
}
export const EMPTY_ROUTE: Route = {
  view: "overview", id: "", q: "", stype: "", sort: "", page: "", show: "", find: "", subs: "",
  period: "", from: "", to: "", fam: "", facet: "", ds: "",
};

const YEAR = /^-?\d{1,4}$/;
/** Ids keep their colons and commas readable in the path; everything else is escaped. */
const segment = (id: string) => encodeURIComponent(id).replace(/%3A/gi, ":").replace(/%2C/gi, ",");
const decode = (text: string) => { try { return decodeURIComponent(text); } catch { return text; } };

function filterFrom(p: URLSearchParams, families: string): Filter {
  const from = p.get("from") || "", to = p.get("to") || "";
  return {
    period: p.get("period") || "", from: YEAR.test(from) ? from : "", to: YEAR.test(to) ? to : "",
    fam: families, facet: p.get("facet") || "", ds: p.get("ds") || "",
  };
}

/** Links from before the redesign named the view in the query (`?place=`, `?record=`, `?tab=`, `?cmp=`). */
function legacy(p: URLSearchParams): Route | null {
  if (!["place", "record", "tab", "cmp", "fam", "rank", "q"].some(k => p.has(k))) return null;
  const route: Route = { ...EMPTY_ROUTE, ...filterFrom(p, p.get("fam") || "") };
  const record = p.get("record") || "", tab = p.get("tab") || "";
  if (record) { route.view = viewOfId(record) === "place" ? "record" : viewOfId(record); route.id = record; }
  else if (p.get("cmp")) { route.view = "compare"; route.id = p.get("cmp") || ""; }
  else if (p.get("place")) {
    route.view = "place"; route.id = p.get("place") || ""; route.show = p.get("family") || ""; route.find = p.get("pq") || "";
    route.sort = p.get("sort") || "";
  } else if (tab === "search" || (!tab && p.get("q"))) { route.view = "search"; route.q = p.get("q") || ""; route.stype = p.get("type") || ""; }
  else if (tab === "texts") route.view = "texts";
  else if (tab === "collections") route.view = "objects";
  else if (tab === "sources") route.view = "about";
  else if (tab === "places" || tab === "time" || p.has("fam") || p.has("rank")) {
    route.view = "places"; route.sort = p.get("rank") || ""; route.subs = p.get("subs") === "1" ? "1" : "";
  }
  if (route.view === "objects" || route.view === "search") route.fam = "";
  return route;
}

/** Whether a URL is one of the old query-style links (the app then rewrites the address). */
export const isLegacy = (pathname: string, search: string) => pathname === "/" && legacy(new URLSearchParams(search)) !== null;
/** Old links opened Ask as a tab and the culture layer as a query key. */
export const legacyOverlays = (search: string) => {
  const p = new URLSearchParams(search);
  return { ask: p.get("tab") === "ask" ? p.get("ask") || "1" : "", culture: p.get("culture") === "1" };
};

export function parseRoute(pathname: string, search: string): Route {
  const p = new URLSearchParams(search);
  const [, head = "", ...rest] = pathname.split("/");
  const tail = decode(rest.join("/")).replace(/\/+$/, "");
  if (!head) { const old = legacy(p); if (old) return old; }
  const view: ViewName = (VIEWS as readonly string[]).includes(head) && head !== "overview" ? head as ViewName : "overview";
  if (WITH_ID.includes(view) && !tail) return { ...EMPTY_ROUTE };
  const searching = view === "search";
  const page = p.get("page") || "";
  return {
    ...EMPTY_ROUTE, view, id: WITH_ID.includes(view) ? tail : "",
    ...filterFrom(p, searching || view === "objects" ? "" : p.get("type") || ""),
    q: searching ? p.get("q") || "" : "", stype: searching ? p.get("type") || "" : "",
    sort: p.get("sort") || "", page: /^\d{1,6}$/.test(page) && Number(page) > 1 ? String(Number(page)) : "",
    show: p.get("show") || "", find: p.get("find") || "", subs: p.get("subs") === "1" ? "1" : "",
  };
}

export function routePath(route: Route): string {
  if (route.view === "overview") return "/";
  return WITH_ID.includes(route.view) ? `/${route.view}/${segment(route.id)}` : `/${route.view}`;
}

/** The path and query of a route (the hash is the map's, see `hashString`). */
export function routeUrl(route: Route): string {
  const p = new URLSearchParams();
  const set = (key: string, value: string) => { if (value) p.set(key, value); };
  if (route.view === "search") { set("q", route.q); set("type", route.stype); }
  set("period", route.period); set("from", route.from); set("to", route.to);
  if (route.view !== "search" && route.view !== "objects") set("type", route.fam);
  set("facet", route.facet); set("ds", route.ds); set("sort", route.sort); set("page", route.page);
  set("show", route.show); set("find", route.find); set("subs", route.subs);
  const s = p.toString().replace(/%3A/gi, ":").replace(/%2C/gi, ",").replace(/%7E/gi, "~");
  return routePath(route) + (s ? `?${s}` : "");
}

export const filterOf = (r: Route): Filter => ({ period: r.period, from: r.from, to: r.to, fam: r.fam, facet: r.facet, ds: r.ds });

/** The record type the Objects list shows: museum objects, or the coin hoards or coins `show` names. */
export const objectsFamily = (show: string): "objects" | "hoards" | "coins" => show === "hoards" || show === "coins" ? show : "objects";

/** The filter the map and the counts use. Objects lists one record type, so its map shows that type. */
export function mapFilter(r: Route): Filter {
  return r.view === "objects" ? { ...filterOf(r), fam: objectsFamily(r.show) } : filterOf(r);
}

/** The id of a graph node says which page shows it. */
export function viewOfId(id: string): ViewName {
  if (id.startsWith("pleiades:")) return "place";
  if (id.startsWith("work:")) return "work";
  if (id.startsWith("author:")) return "author";
  if (id.startsWith("dataset:")) return "source";
  return "record";
}

/** State that starts afresh on another page: the list shown, its filter box, its sort and its page. */
const NEW_PAGE = { sort: "", page: "", show: "", find: "", subs: "" } as const;
const FILTER_KEYS = ["period", "from", "to", "fam", "facet", "ds", "find", "sort", "show", "q", "stype", "subs"];

/**
 * Where a navigation lands. Another view keeps the dates and, between the place list
 * and a place, the record type and its properties; a list's own state and the search
 * text do not follow the reader. A filter change returns a list to its first page.
 */
export function go(current: Route, next: Partial<Route>): Route {
  const merged = { ...current, ...next };
  const moved = next.view !== undefined && (next.view !== current.view || (next.id !== undefined && next.id !== current.id));
  if (!moved) {
    if (FILTER_KEYS.some(k => k in next) && !("page" in next)) merged.page = "";
    return merged;
  }
  const fresh: Route = { ...merged, ...NEW_PAGE, ...next };
  if (fresh.view !== "search") { fresh.q = ""; fresh.stype = ""; }
  if (!WITH_ID.includes(fresh.view)) fresh.id = "";
  const sameList = (current.view === "places" || current.view === "place") && (fresh.view === "places" || fresh.view === "place");
  if (!sameList) {
    if (next.facet === undefined) fresh.facet = "";
    if (next.ds === undefined) fresh.ds = "";
    if (next.fam === undefined && (current.view === "objects" || fresh.view === "objects" || fresh.view === "texts")) fresh.fam = "";
  }
  return fresh;
}

/* ---------- the hash: map camera and overlays ---------- */

export interface Camera { zoom: number; lat: number; lng: number; bearing: number; pitch: number }
export const OVERLAYS = ["labels", "roads", "terrain", "culture", "hoards"] as const;
export type Overlay = typeof OVERLAYS[number];
export const DEFAULT_OVERLAYS: Overlay[] = ["terrain"];
/** Record types drawn on the map (the Layers panel): a few by default, so the map stays calm. */
export const MAP_TYPES = ["papyri", "inscriptions", "objects", "hoards", "finds", "specimens", "samples"] as const;
export type MapType = typeof MAP_TYPES[number];
export const DEFAULT_TYPES: MapType[] = ["papyri", "inscriptions", "objects", "hoards"];
export const BASEMAPS = ["historical", "satellite", "topographic"] as const;
export interface HashState {
  camera: Camera | null; base: typeof BASEMAPS[number]; overlays: Overlay[];
  /** Record types drawn on the map. */
  types: MapType[];
  /** "" closed, "1" open, or the id of a saved conversation. */
  ask: string;
}

export function parseCamera(text: string): Camera | null {
  if (!text) return null;
  const n = text.split("/").map(Number);
  if (n.length < 3 || n.slice(0, 3).some(v => !Number.isFinite(v))) return null;
  const [zoom, lat, lng, bearing = 0, pitch = 0] = n;
  if (zoom < 0 || zoom > 22 || Math.abs(lat) > 90 || Math.abs(lng) > 180) return null;
  return { zoom, lat, lng, bearing: Number.isFinite(bearing) ? bearing : 0, pitch: Number.isFinite(pitch) ? Math.min(85, Math.max(0, pitch)) : 0 };
}
const fixed = (n: number, digits: number) => String(Number(n.toFixed(digits)));
export const cameraString = (c: Camera) =>
  [fixed(c.zoom, 2), fixed(c.lat, 4), fixed(c.lng, 4), fixed(c.bearing, 1), fixed(c.pitch, 0)].join("/");

export function parseHash(hash: string): HashState {
  const p = new URLSearchParams(hash.replace(/^#/, ""));
  const base = p.get("base") || "";
  const layers = p.get("layers");
  return {
    camera: parseCamera(p.get("map") || ""),
    base: (BASEMAPS as readonly string[]).includes(base) ? base as HashState["base"] : "historical",
    // Objects placed by culture are never drawn and coin hoards are a record type now (types=): old links drop both.
    overlays: layers === null ? [...DEFAULT_OVERLAYS] : OVERLAYS.filter(x => x !== "culture" && x !== "hoards" && layers.split(",").includes(x)),
    types: p.get("types") === null ? [...DEFAULT_TYPES] : MAP_TYPES.filter(x => p.get("types")!.split(",").includes(x)),
    ask: p.get("ask") || "",
  };
}

export function hashString(state: HashState): string {
  const parts: string[] = [];
  if (state.camera) parts.push(`map=${cameraString(state.camera)}`);
  if (state.base !== "historical") parts.push(`base=${state.base}`);
  const overlays = OVERLAYS.filter(x => state.overlays.includes(x));
  if (overlays.join() !== OVERLAYS.filter(x => DEFAULT_OVERLAYS.includes(x)).join()) parts.push(`layers=${overlays.join(",") || "none"}`);
  const types = MAP_TYPES.filter(x => (state.types || DEFAULT_TYPES).includes(x));
  if (types.join() !== MAP_TYPES.filter(x => DEFAULT_TYPES.includes(x)).join()) parts.push(`types=${types.join(",") || "none"}`);
  if (state.ask) parts.push(`ask=${encodeURIComponent(state.ask)}`);
  return parts.length ? `#${parts.join("&")}` : "";
}
