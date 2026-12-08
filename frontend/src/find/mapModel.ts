/** The map view of Find: the marks it draws and the few numbers it works out. Nothing here asks the service. */
import type { FilterPlace } from "../provenanceWorks";

export interface MapMark { /** A whole number for the map's own bookkeeping. */ n: number; id: string; name: string; lat: number; lon: number; works: number; /** Type and country, in words. */ note: string }

/** The places of a result that have a position and at least one work, most works first. */
export function marksOf(places: FilterPlace[], note: (p: FilterPlace) => string): MapMark[] {
  return places.filter(p => p.works > 0 && Number.isFinite(p.lat) && Number.isFinite(p.lon) && !(p.lat === 0 && p.lon === 0))
    .sort((a, b) => b.works - a.works || a.name.localeCompare(b.name))
    .map((p, n) => ({ n, id: p.id, name: p.name, lat: p.lat, lon: p.lon, works: p.works, note: note(p) }));
}

/**
 * The box the map moves to: where the middle four fifths of the works are, so one far place (a museum across an
 * ocean) does not shrink everything else to a dot. Null with no marks.
 */
export function fitOf(marks: MapMark[]): [[number, number], [number, number]] | null {
  if (!marks.length) return null;
  const total = marks.reduce((sum, m) => sum + m.works, 0);
  const span = (value: (m: MapMark) => number): [number, number] => {
    const order = [...marks].sort((a, b) => value(a) - value(b));
    let seen = 0, low = value(order[0]), high = value(order[order.length - 1]), lowSet = false;
    for (const m of order) {
      seen += m.works;
      if (!lowSet && seen >= total * 0.1) { low = value(m); lowSet = true; }
      if (seen >= total * 0.9) { high = value(m); break; }
    }
    return [low, high];
  };
  const [west, east] = span(m => m.lon), [south, north] = span(m => m.lat);
  const pad = (a: number, b: number) => Math.max(0.4, (b - a) * 0.08);
  return [[west - pad(west, east), south - pad(south, north)], [east + pad(west, east), north + pad(south, north)]];
}

/** The share of the largest place's works, for the bar beside a place in the list: never thinner than a hairline. */
export const share = (works: number, most: number): number => most > 0 ? Math.max(0.02, works / most) : 0;
