import type { FamilyId, MapPlace } from "./api";
import type { MapType } from "./route";

export type Bounds = [number, number, number, number];

/**
 * The places as the map draws them: only the record types that are on (Layers) count, a place
 * with none of them leaves the map, and objects placed by culture are never drawn (a culture's
 * centre is not a find place). Literary works follow the papyri that carry them.
 */
export function applyLayers(places: MapPlace[], types: MapType[]): MapPlace[] {
  return places.map(p => {
    const counts = { ...p.counts };
    for (const f of Object.keys(counts) as FamilyId[]) if (f !== "texts" && !types.includes(f as MapType)) counts[f] = 0;
    if (!types.includes("papyri")) counts.texts = 0;
    const total = (Object.keys(counts) as FamilyId[]).reduce((n, f) => n + (f === "texts" ? 0 : counts[f] || 0), 0);
    return { ...p, counts, total, attributed: 0 };
  }).filter(p => p.total > 0);
}

/**
 * The box to ask the service about: the view rounded outwards (west and south down, east and north
 * up) at a precision that follows its size, so nearby views share answers and the box never shrinks.
 */
export function outwardBox(b: Bounds): Bounds {
  const span = Math.max(b[2] - b[0], b[3] - b[1]);
  const step = span >= 10 ? 0.1 : span >= 1 ? 0.01 : 0.001;
  const down = (v: number) => Math.floor(v / step) * step, up = (v: number) => Math.ceil(v / step) * step;
  const fix = (v: number) => Number(v.toFixed(3));
  return [fix(Math.max(-180, down(b[0]))), fix(Math.max(-90, down(b[1]))), fix(Math.min(180, up(b[2]))), fix(Math.min(90, up(b[3])))];
}

export const inBounds = (b: Bounds | null, p: { lat: number; lon: number }) =>
  !!b && p.lon >= b[0] && p.lon <= b[2] && p.lat >= b[1] && p.lat <= b[3];

/**
 * The places in view, most records first (of the types that are on), then by name. Sub-sites are
 * counted with their larger place unless the reader lists them on their own.
 */
export function rankInView(places: MapPlace[], bounds: Bounds | null, withSubSites: boolean): MapPlace[] {
  return places.filter(p => p.total > 0 && inBounds(bounds, p) && (withSubSites || !p.parent))
    .sort((a, b) => b.total - a.total || a.name.localeCompare(b.name));
}

/**
 * The part of the world the reader can see: the map minus what overlays cover (the phone's sheet,
 * the timeline), from the four corners so a turned or tilted map is covered, within ±180° and ±90°.
 */
export function visibleBounds(map: { getCanvas(): { clientWidth: number; clientHeight: number }; unproject(p: [number, number]): { lng: number; lat: number };
    getBounds(): { getWest(): number; getSouth(): number; getEast(): number; getNorth(): number }; getZoom(): number }, pad: { top: number; bottom: number; left: number; right: number }): Bounds {
  const canvas = map.getCanvas();
  const w = canvas.clientWidth, h = canvas.clientHeight;
  const x0 = Math.min(pad.left, w - 1), x1 = Math.max(x0 + 1, w - pad.right), y0 = Math.min(pad.top, h - 1), y1 = Math.max(y0 + 1, h - pad.bottom);
  const corners = [[x0, y0], [x1, y0], [x0, y1], [x1, y1]].map(([x, y]) => map.unproject([x, y]));
  // Zoomed out, the corners lie off the globe: the map's own bounds are the better answer there.
  if (!w || !h || map.getZoom() < 3 || corners.some(c => !Number.isFinite(c.lng) || !Number.isFinite(c.lat))) {
    const b = map.getBounds();
    return [Math.max(-180, b.getWest()), Math.max(-90, b.getSouth()), Math.min(180, b.getEast()), Math.min(90, b.getNorth())];
  }
  const lngs = corners.map(c => c.lng), lats = corners.map(c => c.lat);
  return [Math.max(-180, Math.min(...lngs)), Math.max(-90, Math.min(...lats)), Math.min(180, Math.max(...lngs)), Math.min(90, Math.max(...lats))];
}
