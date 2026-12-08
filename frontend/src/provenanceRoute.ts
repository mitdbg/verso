/**
 * Every Art provenance view lives in the URL, in the same shape as the Ancient world's:
 *   path   /provenance, /provenance/places, /provenance/place/<id>, /provenance/works, /provenance/work/<record>,
 *          /provenance/record/<id>, /provenance/people, /provenance/person/<name>, /provenance/sources, /provenance/source/<kind>,
 *          /provenance/search?q=
 *   query  filters and list state: from, to, how, src, kind, at, held, sale, sort, page, show, find, q, all
 *   hash   the map: #map=<zoom>/<lat>/<lng>/<bearing>/<pitch>&base=…&types=…&layers=…
 * Older addresses (/provenance/map?y0=…&place=…&work=…) land on the matching view.
 */
import { cameraString, parseCamera, BASEMAPS, type Camera } from "./route";

export const PROV_VIEWS = ["start", "places", "place", "works", "work", "record", "people", "person", "sources", "source", "search"] as const;
export type ProvView = typeof PROV_VIEWS[number];
const WITH_ID: ProvView[] = ["place", "work", "record", "person", "source"];

export interface ProvRoute { view: ProvView; id: string; q: string; from: string; to: string; how: string; src: string; kind: string; /** A named place (its id) on a list: only works placed there. */ at: string; /** A holder (a place id): only works a record says it holds now. */ held: string; /** "1": only works where a check found two records differ. */ differ: string; /** One kind of difference (a check's key): only works where that check found two records differ. */ differs: string; /** An auction sale (its record id, "sale:D-51"): only its lots. */ sale: string; /** "1": only the records of a kind that describes an object that no work joins. */ loose: string; sort: string; page: string; show: string; find: string; all: string }
export const EMPTY_PROV: ProvRoute = { view: "start", id: "", q: "", from: "", to: "", how: "", src: "", kind: "", at: "", held: "", differ: "", differs: "", sale: "", loose: "", sort: "", page: "", show: "", find: "", all: "" };

const decode = (text: string) => { try { return decodeURIComponent(text); } catch { return text; } };
const YEAR = /^\d{4}$/;

export function parseProvRoute(pathname: string, search: string): ProvRoute {
  const p = new URLSearchParams(search);
  const [, , head = "", ...rest] = pathname.replace(/\/+$/, "").split("/");
  const tail = decode(rest.join("/"));
  const base: ProvRoute = { ...EMPTY_PROV, q: p.get("q") || "", from: YEAR.test(p.get("from") || "") ? p.get("from")! : "", to: YEAR.test(p.get("to") || "") ? p.get("to")! : "",
    how: p.get("how") || "", src: p.get("src") || "", kind: p.get("kind") || "", at: p.get("at") || "", held: p.get("held") || "", differ: p.get("differ") === "1" ? "1" : "", differs: /^[a-z-]{1,40}$/.test(p.get("differs") || "") ? p.get("differs")! : "", sale: /^sale:\S{1,100}$/.test(p.get("sale") || "") ? p.get("sale")! : "", loose: p.get("loose") === "1" ? "1" : "", sort: p.get("sort") || "", page: /^\d{1,6}$/.test(p.get("page") || "") ? p.get("page")! : "",
    show: p.get("show") || "", find: p.get("find") || "", all: p.get("all") === "1" ? "1" : "" };
  if (head === "map") {
    const y0 = p.get("y0") || "", y1 = p.get("y1") || "", work = p.get("work") || p.get("record") || "", place = p.get("place") || "";
    return { ...base, from: YEAR.test(y0) ? y0 : "", to: YEAR.test(y1) ? y1 : "", view: work ? "work" : place ? "place" : p.get("tab") === "works" ? "works" : "places", id: work || place };
  }
  if (!head || !(PROV_VIEWS as readonly string[]).includes(head) || head === "start") return { ...base, view: "start" };
  const view = head as ProvView;
  if (view === "people") return { ...base, view: "start" };
  if (WITH_ID.includes(view) && !tail) return { ...base, view: "start" };
  return { ...base, view, id: WITH_ID.includes(view) ? tail : "" };
}

const segment = (id: string) => id.split("/").map(s => encodeURIComponent(s).replace(/%3A/gi, ":")).join("/");

export function provUrl(r: ProvRoute): string {
  const p = new URLSearchParams();
  const set = (k: keyof ProvRoute, v: string) => { if (v) p.set(k, v); };
  if (r.view === "search") set("q", r.q);
  set("from", r.from); set("to", r.to); set("how", r.how); set("src", r.src); set("kind", r.kind); set("at", r.at); set("held", r.held); set("differ", r.differ); set("differs", r.differs); set("sale", r.sale); set("loose", r.loose);
  set("sort", r.sort); set("page", r.page); set("show", r.show); set("find", r.find); set("all", r.all);
  const s = p.toString().replace(/%2C/gi, ",");
  const path = r.view === "start" ? "/provenance" : `/provenance/${r.view}${WITH_ID.includes(r.view) ? `/${segment(r.id)}` : ""}`;
  return path + (s ? `?${s}` : "");
}

const FRESH = { sort: "", page: "", show: "", find: "", all: "" } as const;
const LIST_KEYS = ["from", "to", "how", "src", "kind", "at", "held", "differ", "differs", "sale", "loose", "find", "sort", "show"];

/** Where a move lands. The filters follow the reader across views; a list's own state does not. A filter change returns a list to its first page. */
export function provGo(current: ProvRoute, next: Partial<ProvRoute>): ProvRoute {
  const merged = { ...current, ...next };
  if (next.view === undefined || (next.view === current.view && (next.id === undefined || next.id === current.id))) {
    if (LIST_KEYS.some(k => k in next) && !("page" in next)) merged.page = "";
    return merged;
  }
  const fresh = { ...merged, ...FRESH, ...next };
  if (fresh.view !== "search") fresh.q = "";
  if (!WITH_ID.includes(fresh.view)) fresh.id = "";
  return fresh;
}

export interface ProvHash { camera: Camera | null; base: typeof BASEMAPS[number]; types: string[] | null; borders: boolean; relief: boolean }

export function parseProvHash(hash: string): ProvHash {
  const p = new URLSearchParams(hash.replace(/^#/, ""));
  const base = p.get("base") || "";
  const layers = p.get("layers");
  return { camera: parseCamera(p.get("map") || ""), base: (BASEMAPS as readonly string[]).includes(base) ? base as ProvHash["base"] : "historical",
    types: p.get("types") === null ? null : p.get("types")!.split(",").filter(Boolean), borders: layers === null || layers.split(",").includes("borders"), relief: layers === null || layers.split(",").includes("terrain") };
}

export function provHashString(h: ProvHash): string {
  const parts: string[] = [];
  if (h.camera) parts.push(`map=${cameraString(h.camera)}`);
  if (h.base !== "historical") parts.push(`base=${h.base}`);
  if (h.types) parts.push(`types=${h.types.join(",") || "none"}`);
  if (!h.borders || !h.relief) parts.push(`layers=${[h.borders && "borders", h.relief && "terrain"].filter(Boolean).join(",") || "none"}`);
  return parts.length ? `#${parts.join("&")}` : "";
}
