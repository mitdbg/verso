import { useCallback, useEffect, useRef, useState } from "react";
import maplibregl, { type ExpressionSpecification, type GeoJSONSource, type Map as MapLibreMap } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { applyAtlasMode, atlasStyle, configureAtlasScrollZoom, setTerrain } from "./mapRendering";
import { glyphUrl } from "./historicalStyle";
import type { Camera } from "./route";
import { pmtilesProtocol } from "./pmtiles";
import { seededBlocks } from "./prefetch";
import { BASEMAP_HANDOFF_ZOOM, BASEMAP_SOURCE_ID, REGIONAL_MINZOOM, RIVER_COLOR, WORLD_SOURCE_ID, worldManifest } from "./basemap";
import type { AtlasMode } from "./mapMode";
import { api, dominantFamily, query, yearRange, type FamilyId, type Filter, type MapPlace } from "./api";
import { ANCIENT_MARKS, type MarkKit } from "./mapMarks";
import { visibleBounds } from "./inview";
import { ATTRIBUTED_COLOR, FAMILY_COLORS } from "./palette";
import { markerColors } from "./markerColors";

interface Point { type: "Point"; coordinates: number[] }
interface FeatureCollection<G> { type: "FeatureCollection"; features: { type: "Feature"; geometry: G; properties: Record<string, unknown> }[] }

export interface Highlight {
  lon: number; lat: number; label: string;
  /** Written beside the mark on the map, as a place's name is. */
  name?: string;
  /** A count: the point is then drawn as a circle sized by it ("12 papyri"), in `unit`. */
  weight?: number; unit?: string;
  /** What the point is, which sets its colour: a place linked by culture only, a mint, coin finds, a museum's find places. */
  tone?: "culture" | "mint" | "coins" | "objects" | "step";
  /** For a step of a work's path: the step numbers at this place, written inside the mark ("1", "2·5"). */
  no?: string;
  /** The place or record the point opens when clicked. */
  id?: string;
}
/** A line between two points ([lon, lat]), drawn under the marks: a mint and a place its coins were found at. */
export interface MapLine { from: [number, number]; to: [number, number]; weight: number; dotted?: boolean; arrow?: boolean }
export interface Focus { id: string; lon: number; lat: number; label: string; precision?: string | null }
/** How close a place opens: near enough to see a site; wider when its position is only approximate. */
const FOCUS_ZOOM: Record<string, number> = { precise: 11, related: 9.5, rough: 7.5 };
export type RoadState = "off" | "loading" | "ready" | "unavailable";


/** Block size for the world archive, whose tiles are 1 to 10 KB each. */
const WORLD_BLOCK_BYTES = 16 * 1024;
performance.mark("atlas:map-module");
let protocolAdded = false;
function ensureProtocol() {
  if (protocolAdded) return;
  // Every archive is read in cached blocks. The world archive (0.6 MB) uses small ones: the opening
  // view needs about a fifth of it, and on a slow link the rest would hold the first map up.
  maplibregl.addProtocol("pmtiles", pmtilesProtocol(undefined, { blockBytes: { [worldManifest.asset]: WORLD_BLOCK_BYTES },
    // The opening view's world blocks, asked for by index.html while the scripts were on their way.
    seed: path => path === worldManifest.asset ? seededBlocks(path, WORLD_BLOCK_BYTES) : null }));
  protocolAdded = true;
}

export { dominantFamily };

export function placeFeatures(places: PlaceMark[], marks: MarkKit = ANCIENT_MARKS): FeatureCollection<Point> {
  return {
    type: "FeatureCollection",
    features: places.filter(p => p.total > 0).map(p => ({
      type: "Feature",
      geometry: { type: "Point", coordinates: [p.lon, p.lat] },
      properties: {
        id: p.id, name: p.uncertain ? `${p.name} (?)` : p.name, precise: p.precise, total: p.total, fam: marks.dominant(p.counts),
        sub: !!p.parent, n__total: p.total, ...Object.fromEntries(marks.families.map(f => [`n_${f}`, p.counts[f] || 0])),
      },
    })),
  };
}

/** A place as the map draws it; `counts` is keyed by whatever the marks' kit calls its kinds. */
export type PlaceMark = Omit<MapPlace, "counts"> & { counts: Record<string, number> };

const attributedFeatures = (places: PlaceMark[]): FeatureCollection<Point> => ({
  type: "FeatureCollection",
  features: places.filter(p => p.attributed > 0).map(p => ({ type: "Feature", geometry: { type: "Point", coordinates: [p.lon, p.lat] },
    properties: { id: p.id, name: p.name, attributed: p.attributed } })),
});

const points = (items: Highlight[]): FeatureCollection<Point> => ({
  type: "FeatureCollection",
  features: items.map(h => ({ type: "Feature", geometry: { type: "Point", coordinates: [h.lon, h.lat] },
    properties: { label: h.label, weight: h.weight ?? 1, tone: h.tone || "", unit: h.unit || "papyri", id: h.id || "", name: h.name || "", no: h.no || "" } })),
});

interface LineString { type: "LineString"; coordinates: number[][] }
const lineFeatures = (lines: MapLine[]): FeatureCollection<LineString> => ({
  type: "FeatureCollection",
  features: lines.map(l => ({ type: "Feature", geometry: { type: "LineString", coordinates: [l.from, l.to] }, properties: { weight: l.weight, dotted: !!l.dotted, arrow: !!l.arrow } })),
});
/** An arrow at the middle of each line that has a direction, turned along it. (A single point, because a line crossing tiles would draw one per tile.) */
const arrowFeatures = (lines: MapLine[]): FeatureCollection<Point> => ({
  type: "FeatureCollection",
  features: lines.filter(l => l.arrow).map(l => {
    const lon = (l.from[0] + l.to[0]) / 2, lat = (l.from[1] + l.to[1]) / 2;
    const east = (l.to[0] - l.from[0]) * Math.cos(lat * Math.PI / 180), north = l.to[1] - l.from[1];
    return { type: "Feature", geometry: { type: "Point", coordinates: [lon, lat] }, properties: { turn: -Math.atan2(north, east) * 180 / Math.PI } };
  }),
});
/** Coin finds (hoards or coins) as points; `approx`: drawn at the linked place, not at the find's own coordinates. */
const findFeatures = (rows: [string, number, number, string, number | null, number | null, number][]): FeatureCollection<Point> => ({
  type: "FeatureCollection",
  features: rows.map(([id, lat, lon, title, start, end, approx]) => ({ type: "Feature", geometry: { type: "Point", coordinates: [lon, lat] },
    properties: { id, title, dates: yearRange(start, end), approx: !!approx } })),
});


export { ringImageId, parseRingId } from "./mapMarks";

/** How long camera requests wait for a later one, and how long an explicit framing outranks automatic moves. */
const CAMERA_SETTLE_MS = 90;
const CAMERA_GRACE_MS = 1500;

export function AtlasMap({ places, culture, focus, highlights, lines, coinLayer, dim, hideRest, mode, roads, roadsAttempt, relief, regionLabels, filter, onSelect, onRecord, onRoadState, updating, fitKey, padding, onView,
  initialCamera, restore, onCamera, onDrawn, onFailed, singleRecords = true, onMap, flat = false, marks = ANCIENT_MARKS, fitRoom }: {
  /** How much of the map a fit may give to margins (a share of each side); by default the margins are cut to a third when tight. */
  fitRoom?: number;
  places: PlaceMark[]; culture: boolean; focus: Focus | null;
  /** Which kinds of thing a ring and a dot divide into, and the words and colours for them. */
  marks?: MarkKit; highlights: Highlight[]; dim: boolean; mode: AtlasMode;
  /** With `dim`: take the places and rings off the map instead of fading them, so only the highlighted marks and their lines show. */
  hideRest?: boolean;
  /** Lines drawn under the marks (a mint to the find places of its coins). */
  lines?: MapLine[];
  /** Coin finds drawn as their own layer under the current filter: hoards or coins, or none. */
  coinLayer?: FamilyId | null;
  roads: boolean; relief: boolean; regionLabels: boolean; filter: Filter;
  onSelect: (id: string) => void; onRecord: (id: string) => void; onRoadState: (state: RoadState) => void;
  /** Incremented to load the roads again after a failure. */
  roadsAttempt: number;
  compact: boolean; updating: boolean;
  /**
   * When this changes, frame the open place or the marked points. Nothing else moves the
   * camera: a filter, a change of section or a page reached with Back leave the view alone.
   */
  fitKey: number | null;
  /** The camera a shared link asks for (the map then opens there and frames nothing). */
  initialCamera: Camera | null;
  /** Return to a camera kept in the address (Back and Forward). */
  restore: { n: number; camera: Camera } | null;
  /** Reports the camera after every move, for the address. */
  onCamera: (camera: Camera) => void;
  /** Called once, when the basemap has drawn. */
  onDrawn: () => void;
  /** Called when the map cannot be drawn at all (no WebGL). */
  onFailed?: (message: string) => void;
  /** Map area hidden by overlays (the phone sheet), so fits and centres avoid it. */
  padding: { top: number; bottom: number; left: number; right: number };
  /** Reports the visible bounds [west, south, east, north] and zoom after every move (Ask's view context). */
  onView?: (view: { bounds: [number, number, number, number]; zoom: number; pitch: number }) => void;
  /** False: no single records of the graph at close zoom, for a page that draws its own marks. */
  singleRecords?: boolean;
  /** Draw on a flat (mercator) map at every zoom, from the first frame, not the globe. */
  flat?: boolean;
  /** Called once the map is ready, for a page that adds layers of its own. It may return how to take them off. */
  onMap?: (map: MapLibreMap) => (() => void) | void;
}) {
  const element = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  const [ready, setReady] = useState(false);
  const onSelectRef = useRef(onSelect); onSelectRef.current = onSelect;
  const onRecordRef = useRef(onRecord); onRecordRef.current = onRecord;
  const onRoadStateRef = useRef(onRoadState); onRoadStateRef.current = onRoadState;
  const paddingRef = useRef(padding); paddingRef.current = padding;
  const filterRef = useRef(filter); filterRef.current = filter;
  const onViewRef = useRef(onView); onViewRef.current = onView;
  const onCameraRef = useRef(onCamera); onCameraRef.current = onCamera;
  const onDrawnRef = useRef(onDrawn); onDrawnRef.current = onDrawn;
  const onFailedRef = useRef(onFailed); onFailedRef.current = onFailed;
  const singleRecordsRef = useRef(singleRecords); singleRecordsRef.current = singleRecords;
  const onMapRef = useRef(onMap); onMapRef.current = onMap;
  const kit = useRef(marks).current;

  // Camera moves from different effects (a place's focus, a filter's framing, highlights) can be asked for
  // within milliseconds of each other, e.g. when Ask opens a place and then frames several. They wait a moment
  // and only the last one runs; an explicit framing of highlights outranks an automatic recentring that is
  // asked for shortly after it (a place summary that loads later must not pull the camera back).
  const cameraPending = useRef<{ run: () => void; explicit: boolean } | null>(null);
  const cameraTimer = useRef(0);
  const lastExplicit = useRef(-Infinity);
  const camera = useCallback((run: () => void, explicit: boolean) => {
    if (!explicit && (cameraPending.current?.explicit || performance.now() - lastExplicit.current < CAMERA_GRACE_MS)) return;
    cameraPending.current = { run, explicit };
    clearTimeout(cameraTimer.current);
    cameraTimer.current = window.setTimeout(() => {
      const next = cameraPending.current;
      cameraPending.current = null;
      if (!next) return;
      if (next.explicit) lastExplicit.current = performance.now();
      next.run();
    }, CAMERA_SETTLE_MS);
  }, []);
  useEffect(() => () => clearTimeout(cameraTimer.current), []);
  const modeRef = useRef(mode); modeRef.current = mode;
  const settled = useRef(false);  // the first map (places and basemap) has been drawn

  useEffect(() => {
    if (!element.current) return;
    ensureProtocol();
    const home = { center: [10.0, 48.5] as [number, number], zoom: 4.2 };
    const make = () => new maplibregl.Map({
      container: element.current!, style: flat ? { ...atlasStyle(mode), projection: { type: "mercator" } } : atlasStyle(mode),
      ...(initialCamera ? { center: [initialCamera.lng, initialCamera.lat] as [number, number], zoom: initialCamera.zoom, bearing: initialCamera.bearing, pitch: initialCamera.pitch }
        : home),
      // Right-drag or ctrl-drag tilts and turns the view (mountains stand up when tilted); the compass resets it.
      maxZoom: 16, maxPitch: 75, attributionControl: false, renderWorldCopies: false,
      // The Latin glyph ranges come from Atlas itself (historicalStyle.ts LOCAL_GLYPHS).
      transformRequest: (url, kind) => kind === "Glyphs" ? { url: glyphUrl(url) } : undefined,
    });
    let map: MapLibreMap;
    try { map = make(); } catch (error) {
      // No WebGL, or a context the browser refuses: the page says so and the lists work without the map.
      console.error(`Atlas map: ${(error as Error).message}`);
      onFailedRef.current?.((error as Error).message || "the browser could not draw it");
      return;
    }
    mapRef.current = map;
    performance.mark("atlas:map-created");
    // Diagnostic only: ?profile=1 exposes the map for performance runs.
    if (new URLSearchParams(location.search).get("profile") === "1") (window as unknown as { __atlasMap: MapLibreMap }).__atlasMap = map;
    configureAtlasScrollZoom(map.scrollZoom);
    map.keyboard.enable();
    // The canvas is the map's one Tab stop and takes the keys; say what they do and where the same places are as text.
    const canvas = map.getCanvas();
    canvas.id = "at-map-canvas";
    canvas.setAttribute("aria-label", "Map of places with records. Arrow keys move it, plus and minus zoom, Shift with the arrow keys turns and tilts it. The Places list holds the same places as text.");
    // Zoom only: tilt and turn are in the Layers panel ("3D view") and on right-drag; a turned map levels from there too.
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    const tilt = (event: Event) => {
      const on = (event as CustomEvent<boolean>).detail;
      map.easeTo({ pitch: on ? 60 : 0, bearing: on ? map.getBearing() : 0, duration: 600 });
    };
    addEventListener("atlas:tilt", tilt);
    map.once("remove", () => removeEventListener("atlas:tilt", tilt));
    const popup = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 10, className: "at-popup" });
    // OpenFreeMap's planet tiles only add detail from zoom 8; add that source when first needed.
    const addFineWater = () => {
      if (map.getZoom() < 6 || map.getSource("geography")) return;
      map.addSource("geography", { type: "vector", url: "https://tiles.openfreemap.org/planet" });
      map.addLayer({ id: "water", type: "fill", source: "geography", "source-layer": "water", minzoom: 6.5,
        filter: ["!=", ["get", "brunnel"], "tunnel"], paint: { "fill-color": "#9dbec4", "fill-antialias": true } },
        );
      map.moveLayer("water", "basemap-coastline");
      // Rivers and streams past the local archive's last zoom, from the same tiles as the fine water.
      // Placed just above that water, so they stay under the roads, places and labels added earlier.
      map.addLayer({ id: "rivers-fine", type: "line", source: "geography", "source-layer": "waterway", minzoom: BASEMAP_HANDOFF_ZOOM + 1,
        filter: ["all", ["!=", ["get", "brunnel"], "tunnel"], ["in", ["get", "class"], ["literal", ["river", "canal", "stream"]]]],
        layout: { "line-join": "round", "line-cap": "round" },
        paint: { "line-color": RIVER_COLOR, "line-width": ["interpolate", ["linear"], ["zoom"], 9,
          ["match", ["get", "class"], "river", 2.2, 0.6], 14, ["match", ["get", "class"], "river", 4, 1.4]] } }, "basemap-coastline");
      applyAtlasMode(map, modeRef.current);
    };
    map.on("moveend", addFineWater);
    map.once("load", () => performance.mark("atlas:map-load"));
    map.once("idle", () => performance.mark("atlas:map-idle"));
    // The map counts as drawn when the basemap of the current zoom has its tiles (land and sea are
    // visible); elevation and finer water come later and must not hold up the "loading" note.
    const drawn = () => {
      const need = map.getZoom() >= REGIONAL_MINZOOM ? BASEMAP_SOURCE_ID : WORLD_SOURCE_ID;
      if (modeRef.current === "historical" ? !map.isSourceLoaded(need) : !map.areTilesLoaded()) return;
      map.off("sourcedata", drawn); map.off("idle", drawn);
      onDrawnRef.current();
    };
    map.on("sourcedata", drawn); map.on("idle", drawn);
    const placesLoaded = (e: maplibregl.MapSourceDataEvent) => {
      if (e.sourceId === "places" && e.isSourceLoaded && map.querySourceFeatures("places").length) {
        performance.mark("atlas:places-tiles"); map.off("sourcedata", placesLoaded);
      }
    };
    map.on("sourcedata", placesLoaded);
    const worldLoaded = (e: maplibregl.MapSourceDataEvent) => {
      if (e.sourceId === WORLD_SOURCE_ID && e.isSourceLoaded) { performance.mark("atlas:world-tiles"); map.off("sourcedata", worldLoaded); }
    };
    map.on("sourcedata", worldLoaded);
    map.once("style.load", () => {
      performance.mark("atlas:style-load");
      map.addSource("regions", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
      const regionLayout = (size: number) => ({
        "text-field": ["get", "name"], "text-font": ["Noto Sans Regular"], "text-size": size, "text-transform": "uppercase",
        "text-letter-spacing": 0.18, "text-max-width": 8, "symbol-sort-key": ["-", 0, ["get", "size"]],
      }) as never;
      map.addLayer({ id: "atlas-regions-major", type: "symbol", source: "regions", minzoom: 3, maxzoom: 6.5, filter: [">=", ["get", "size"], 5],
        layout: regionLayout(12), paint: { "text-color": "#8b7a57", "text-halo-color": "#f4eedd", "text-halo-width": 1.2 } });
      map.addLayer({ id: "atlas-regions-minor", type: "symbol", source: "regions", minzoom: 6.5, maxzoom: 10, filter: [">=", ["get", "size"], 0.8],
        layout: regionLayout(11), paint: { "text-color": "#8b7a57", "text-halo-color": "#f4eedd", "text-halo-width": 1.2 } });

      map.addSource("attributed", { type: "geojson", data: attributedFeatures([]) });
      map.addLayer({ id: "atlas-attributed", type: "circle", source: "attributed", layout: { visibility: "none" },
        paint: { "circle-color": "rgba(134,80,122,0.08)", "circle-stroke-color": ATTRIBUTED_COLOR, "circle-stroke-width": 1.5, "circle-stroke-opacity": 0.8,
          "circle-radius": ["interpolate", ["linear"], ["ln", ["+", 1, ["get", "attributed"]]], 0, 6, 10, 24] } });

      map.addSource("places", { type: "geojson", data: placeFeatures([]), cluster: true, clusterRadius: 40, clusterMaxZoom: 6,
        clusterProperties: Object.fromEntries([...kit.families, ...(kit.ownTotal ? ["_total"] : [])].map(f => [`n_${f}`, ["+", ["get", `n_${f}`]]])) });
      // Text needs fonts from the network; keeping it on its own source means the rings and
      // dots never wait for them (a tile with any text waits for its glyphs).
      map.addSource("places-text", { type: "geojson", data: placeFeatures([]), cluster: true, clusterRadius: 40, clusterMaxZoom: 6,
        clusterProperties: Object.fromEntries([...kit.families, ...(kit.ownTotal ? ["_total"] : [])].map(f => [`n_${f}`, ["+", ["get", `n_${f}`]]])) });
      // Clusters: a ring whose segments show the family mix, drawn on the GPU from images made on demand.
      map.addLayer({ id: "atlas-clusters", type: "symbol", source: "places", filter: ["has", "point_count"],
        layout: { "icon-image": kit.ringImage, "icon-allow-overlap": true, "icon-ignore-placement": true } });
      // The count is its own layer: rings draw at once, the numbers when the font arrives.
      map.addLayer({ id: "atlas-cluster-counts", type: "symbol", source: "places-text", filter: ["has", "point_count"],
        layout: { "text-field": kit.ringLabel, "text-font": ["Noto Sans Regular"], "text-size": 11, "text-allow-overlap": true, "text-ignore-placement": true },
        paint: { "text-color": "#3d4a46" } });
      map.addLayer({ id: "atlas-places", type: "circle", source: "places", filter: ["!", ["has", "point_count"]],
        paint: {
          "circle-color": ["case", ["get", "precise"], kit.color, "#fff9e9"],
          "circle-stroke-color": ["case", ["get", "precise"], "#fff", kit.color],
          "circle-stroke-width": ["case", ["get", "precise"], 1.5, 2.5],
          "circle-radius": ["interpolate", ["linear"], ["ln", ["+", 1, ["get", "total"]]], 0, 4.5, 4, 7, 10, 13],
        } });
      map.addLayer({ id: "atlas-place-labels", type: "symbol", source: "places-text", filter: ["!", ["has", "point_count"]], minzoom: 5,
        // A label that would collide below its dot is tried above and beside it before it is left out,
        // so dense areas (the Fayum) name more of their places; busier places are named first.
        layout: { "text-field": (kit.ownTotal ? ["concat", ["get", "name"], " · ", ["number-format", ["get", "total"], { locale: "en-US" }]] : ["get", "name"]) as ExpressionSpecification, "text-font": ["Noto Sans Regular"], "text-size": ["interpolate", ["linear"], ["zoom"], 5, 11.5, 9, 12.5],
          "text-variable-anchor": ["top", "bottom", "left", "right"], "text-radial-offset": ["interpolate", ["linear"], ["ln", ["+", 1, ["get", "total"]]], 0, 0.75, 10, 1.35],
          "text-justify": "auto", "text-optional": true, "symbol-sort-key": ["-", 0, ["get", "total"]], "text-max-width": 8, "text-padding": 3 },
        paint: { "text-color": "#22312d", "text-halo-color": "#fbf8ee", "text-halo-width": 1.6 } });

      map.addSource("records", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
      map.addLayer({ id: "atlas-records", type: "circle", source: "records", minzoom: 10,
        paint: { "circle-radius": ["interpolate", ["linear"], ["zoom"], 10, 3, 15, 6], "circle-color": kit.color,
          "circle-stroke-color": "#fff", "circle-stroke-width": 1 } });

      // Coin hoards or coins at their find places: small marks of their own, under the page's marks.
      map.addSource("coinfinds", { type: "geojson", data: findFeatures([]) });
      map.addLayer({ id: "atlas-coinfinds", type: "circle", source: "coinfinds", layout: { visibility: "none" },
        paint: { "circle-radius": ["interpolate", ["linear"], ["zoom"], 3, 3, 8, 5, 12, 7],
          "circle-color": ["case", ["get", "approx"], "#fbf8ee", FAMILY_COLORS.hoards],
          "circle-stroke-color": ["case", ["get", "approx"], FAMILY_COLORS.hoards, "#fff"], "circle-stroke-width": ["case", ["get", "approx"], 1.5, 1] } });
      map.addSource("lines", { type: "geojson", data: lineFeatures([]) });
      map.addLayer({ id: "atlas-lines-dotted", type: "line", source: "lines", filter: ["==", ["get", "dotted"], true], layout: { "line-cap": "round" },
        paint: { "line-color": kit.lineColor, "line-opacity": 0.7, "line-width": 1.6, "line-dasharray": [0.8, 2.6] } });
      map.addLayer({ id: "atlas-lines", type: "line", source: "lines", filter: ["==", ["get", "dotted"], false], layout: { "line-cap": "round" },
        paint: { "line-color": kit.lineColor, "line-opacity": 0.5,
          "line-width": ["interpolate", ["linear"], ["ln", ["+", 1, ["get", "weight"]]], 0, 1, 3, 2.5, 7, 6] } });
      const arrowSize = 28, arrow = document.createElement("canvas");
      arrow.width = arrow.height = arrowSize;
      const arrowDraw = arrow.getContext("2d");
      if (arrowDraw) {
        arrowDraw.beginPath(); arrowDraw.moveTo(5, 5); arrowDraw.lineTo(24, 14); arrowDraw.lineTo(5, 23); arrowDraw.lineTo(10, 14); arrowDraw.closePath();
        arrowDraw.fillStyle = kit.lineColor; arrowDraw.fill(); arrowDraw.lineWidth = 2; arrowDraw.strokeStyle = "#fff"; arrowDraw.stroke();
        map.addImage("line-arrow", arrowDraw.getImageData(0, 0, arrowSize, arrowSize), { pixelRatio: 2 });
      }
      map.addSource("line-arrows", { type: "geojson", data: arrowFeatures([]) });
      map.addLayer({ id: "atlas-lines-arrow", type: "symbol", source: "line-arrows",
        layout: { "icon-image": "line-arrow", "icon-size": 1.5, "icon-rotate": ["get", "turn"], "icon-rotation-alignment": "map", "icon-allow-overlap": true, "icon-ignore-placement": true } });
      map.addSource("texts", { type: "geojson", data: points([]) });
      map.addLayer({ id: "atlas-texts", type: "circle", source: "texts",
        paint: { "circle-radius": ["interpolate", ["linear"], ["ln", ["+", 1, ["get", "weight"]]], 0, 6, 3, 11, 6, 18],
          "circle-color": ["match", ["get", "tone"], "objects", FAMILY_COLORS.objects, "coins", FAMILY_COLORS.hoards, FAMILY_COLORS.texts],
          "circle-opacity": 0.85, "circle-stroke-color": "#fff", "circle-stroke-width": 2 } });
      // The open place: a dark ring on a white one, readable on land, sea, hillshade and satellite,
      // and its name, which is always drawn.
      map.addSource("selected", { type: "geojson", data: points([]) });
      map.addLayer({ id: "atlas-selected-halo", type: "circle", source: "selected",
        paint: { "circle-radius": 16, "circle-color": "rgba(0,0,0,0)", "circle-stroke-color": "#ffffff", "circle-stroke-width": 6, "circle-stroke-opacity": 0.9 } });
      map.addLayer({ id: "atlas-selected", type: "circle", source: "selected",
        paint: { "circle-radius": 16, "circle-color": "rgba(0,0,0,0)", "circle-stroke-color": "#1d2b27", "circle-stroke-width": 2.5 } });
      map.addLayer({ id: "atlas-selected-label", type: "symbol", source: "selected",
        layout: { "text-field": ["get", "label"], "text-font": ["Noto Sans Bold"], "text-size": 13.5, "text-offset": [0, 1.7], "text-anchor": "top", "text-max-width": 10,
          "text-allow-overlap": true, "text-ignore-placement": false },
        paint: { "text-color": "#14201c", "text-halo-color": "#ffffff", "text-halo-width": 2 } });
      map.addSource("highlight", { type: "geojson", data: points([]) });
      map.addLayer({ id: "atlas-highlight", type: "circle", source: "highlight",
        // A step of a work's path is an ink mark with its step numbers inside, so it reads as no kind of record.
        paint: { "circle-radius": ["match", ["get", "tone"], "culture", 12, "step", ["case", [">=", ["length", ["get", "no"]], 3], 15, 11], 9],
          // A place linked by culture or style only is a hollow plum ring, as on the culture layer: not a find place.
          "circle-color": ["match", ["get", "tone"], "culture", "rgba(134,80,122,0.12)", "mint", "#22312d", "step", "#15161a", markerColors.highlight],
          "circle-stroke-color": ["match", ["get", "tone"], "culture", ATTRIBUTED_COLOR, "mint", "#fff", "step", "#fff", "#3b2a06"],
          "circle-stroke-width": ["match", ["get", "tone"], "culture", 2, 2.5] } });
      map.addLayer({ id: "atlas-highlight-no", type: "symbol", source: "highlight", filter: ["!=", ["get", "no"], ""],
        layout: { "text-field": ["get", "no"], "text-font": ["Noto Sans Bold"], "text-size": 11.5, "text-allow-overlap": true, "text-ignore-placement": true },
        paint: { "text-color": "#ffffff" } });
      map.addLayer({ id: "atlas-highlight-label", type: "symbol", source: "highlight", filter: ["!=", ["get", "name"], ""],
        layout: { "text-field": ["get", "name"], "text-font": ["Noto Sans Bold"], "text-size": 13, "text-variable-anchor": ["top", "bottom", "left", "right"], "text-radial-offset": 0.9, "text-justify": "auto", "text-max-width": 9 },
        paint: { "text-color": "#14201c", "text-halo-color": "#ffffff", "text-halo-width": 2 } });
      setReady(true);
    });

    map.on("styleimagemissing", event => {
      if (event.id === "city-dot" && !map.hasImage("city-dot")) {
        const size = 10, canvas = document.createElement("canvas");
        canvas.width = canvas.height = size * 2;
        const ctx = canvas.getContext("2d");
        if (ctx) {
          ctx.beginPath(); ctx.arc(size, size, size - 3, 0, Math.PI * 2); ctx.fillStyle = "#fbf8ee"; ctx.fill();
          ctx.lineWidth = 3; ctx.strokeStyle = "#4a3b2a"; ctx.stroke();
          map.addImage("city-dot", ctx.getImageData(0, 0, size * 2, size * 2), { pixelRatio: 2 });
        }
        return;
      }
      if (!event.id.startsWith("ring-") || map.hasImage(event.id)) return;
      const ratio = Math.min(2, window.devicePixelRatio || 1);
      const image = kit.drawRing(event.id, ratio);
      if (image) map.addImage(event.id, image, { pixelRatio: ratio });
    });
    map.on("click", "atlas-clusters", async event => {
      const feature = event.features?.[0];
      if (!feature) return;
      const source = map.getSource("places") as GeoJSONSource;
      const zoom = await source.getClusterExpansionZoom(Number(feature.properties?.cluster_id));
      map.easeTo({ center: (feature.geometry as Point).coordinates as [number, number], zoom: Math.min(zoom + 0.3, 12), duration: 450 });
    });

    // Single records with their own coordinates, at close zoom.
    let pointsAbort: AbortController | null = null, pointsTimer: ReturnType<typeof setTimeout> | undefined;
    const refreshRecords = () => {
      if (!singleRecordsRef.current) return;
      clearTimeout(pointsTimer);
      pointsAbort?.abort();
      if (map.getZoom() < 10) { (map.getSource("records") as GeoJSONSource | undefined)?.setData({ type: "FeatureCollection", features: [] }); return; }
      pointsTimer = setTimeout(() => {
        const b = map.getBounds();
        pointsAbort = new AbortController();
        api.points([b.getWest(), b.getSouth(), b.getEast(), b.getNorth()], filterRef.current, pointsAbort.signal).then(page => {
          (map.getSource("records") as GeoJSONSource | undefined)?.setData({ type: "FeatureCollection", features: page.rows.map(([id, fam, lat, lon, title]) => ({
            type: "Feature", geometry: { type: "Point", coordinates: [lon, lat] }, properties: { id, fam, title } })) });
        }).catch(() => { /* points are an extra; places stay */ });
      }, 250);
    };
    map.on("moveend", refreshRecords);
    (map as unknown as { _refreshRecords: () => void })._refreshRecords = refreshRecords;

    map.on("error", event => {
      const source = (event as unknown as { sourceId?: string }).sourceId;
      console.error(`Verso map${source ? ` source "${source}"` : ""}: ${(event as { error?: Error }).error?.message || "error"}`);
    });

    const show = (event: maplibregl.MapLayerMouseEvent, text: (p: Record<string, unknown>) => string) => {
      map.getCanvas().style.cursor = "pointer";
      const f = event.features?.[0];
      if (f) popup.setLngLat((f.geometry as Point).coordinates as [number, number]).setText(text(f.properties || {})).addTo(map);
    };
    const hide = () => { map.getCanvas().style.cursor = ""; popup.remove(); };
    // A label belongs to what is under the pointer now: a click that moves the map leaves it describing something else.
    map.on("movestart", () => popup.remove());
    // One click opens one thing. Marks lie on top of place dots (a mint on its city, a hoard drawn at
    // its find place), so the topmost layer under the pointer wins: the page's own marks, then coin
    // finds, single records, places, and places linked by culture.
    const CLICKABLE = ["atlas-highlight", "atlas-texts", "atlas-coinfinds", "atlas-records", "atlas-places", "atlas-attributed"];
    map.on("click", event => {
      const hits = map.queryRenderedFeatures(event.point, { layers: CLICKABLE.filter(id => map.getLayer(id)) });
      for (const layer of CLICKABLE) {
        const id = hits.find(f => f.layer.id === layer)?.properties?.id;
        if (typeof id !== "string" || !id) continue;
        const place = layer === "atlas-places" || layer === "atlas-attributed" || id.startsWith("pleiades:");
        if (place) onSelectRef.current(id); else onRecordRef.current(id);
        return;
      }
    });
    map.on("mouseenter", "atlas-places", e => show(e, p => `${p.name} · ${Number(p.total).toLocaleString()} ${kit.noun[Number(p.total) === 1 ? 0 : 1]}`));
    map.on("mouseleave", "atlas-places", hide);
    map.on("mouseenter", "atlas-records", e => show(e, p => String(p.title)));
    map.on("mouseleave", "atlas-records", hide);
    map.on("mouseenter", "atlas-attributed", e => show(e, p => `${p.name} · ${Number(p.attributed).toLocaleString()} objects placed by culture or style`));
    map.on("mouseleave", "atlas-attributed", hide);
    map.on("mouseenter", "atlas-clusters", e => show(e, p => {
      const mix = kit.families.filter(f => Number(p[`n_${f}`])).map(f => `${Number(p[`n_${f}`]).toLocaleString()} ${kit.short[f].toLowerCase()}`).join(", ");
      return `${Number(p.point_count)} places · ${mix}`;
    }));
    map.on("mouseleave", "atlas-clusters", hide);
    map.on("mouseenter", "atlas-texts", e => show(e, p => `${p.label} · ${Number(p.weight).toLocaleString()} ${p.unit}`));
    map.on("mouseleave", "atlas-texts", hide);
    map.on("mouseenter", "atlas-highlight", e => show(e, p => String(p.label)));
    map.on("mouseleave", "atlas-highlight", hide);
    map.on("mouseenter", "atlas-coinfinds", e => show(e, p => `${p.title}${p.dates ? ` · ${p.dates}` : ""}${p.approx ? " · drawn at its find place" : ""}`));
    map.on("mouseleave", "atlas-coinfinds", hide);

    // Resize on the next frame only, so dragging the sidebar never queues work.
    let frame = 0;
    const report = () => {
      onViewRef.current?.({ bounds: visibleBounds(map, paddingRef.current), zoom: map.getZoom(), pitch: map.getPitch() });
      const c = map.getCenter();
      onCameraRef.current({ zoom: map.getZoom(), lat: c.lat, lng: c.lng, bearing: map.getBearing(), pitch: map.getPitch() });
    };
    map.on("moveend", report);
    map.once("load", report);
    report();
    const observer = new ResizeObserver(() => { cancelAnimationFrame(frame); frame = requestAnimationFrame(() => map.resize()); });
    observer.observe(element.current);
    return () => {
      observer.disconnect(); cancelAnimationFrame(frame); clearTimeout(pointsTimer); pointsAbort?.abort(); popup.remove();
      map.remove(); mapRef.current = null; setReady(false);
    };
    // The map is created once; later prop changes are applied by the effects below.
  }, []);

  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map || !onMapRef.current) return;
    return onMapRef.current(map) || undefined;
  }, [ready]);

  // What is in view changes when an overlay changes size (the phone's sheet moved), not only when the map moves.
  const padKey = `${padding.top},${padding.bottom},${padding.left},${padding.right}`;
  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    onViewRef.current?.({ bounds: visibleBounds(map, paddingRef.current), zoom: map.getZoom(), pitch: map.getPitch() });
  }, [ready, padKey]);

  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    const features = placeFeatures(places, kit);
    (map.getSource("places") as GeoJSONSource).setData(features);
    (map.getSource("places-text") as GeoJSONSource).setData(features);
    if (places.length) performance.mark("atlas:places-data");
    (map.getSource("attributed") as GeoJSONSource).setData(attributedFeatures(places));
  }, [ready, places]);

  useEffect(() => {
    const map = mapRef.current;
    if (ready && map) (map as unknown as { _refreshRecords: () => void })._refreshRecords();
  }, [ready, query({ ...filter })]);

  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    map.setLayoutProperty("atlas-attributed", "visibility", culture ? "visible" : "none");
  }, [ready, culture]);

  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map || !regionLabels) return;
    const controller = new AbortController();
    api.labels(controller.signal).then(page => {
      (map.getSource("regions") as GeoJSONSource).setData({ type: "FeatureCollection", features: page.rows.map(([name, lat, lon, size]) => ({
        type: "Feature", geometry: { type: "Point", coordinates: [lon, lat] }, properties: { name, size } })) });
    }).catch(() => { /* labels are optional */ });
    return () => controller.abort();
  }, [ready, regionLabels]);

  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    for (const id of ["atlas-regions-major", "atlas-regions-minor"]) map.setLayoutProperty(id, "visibility", regionLabels ? "visible" : "none");
  }, [ready, regionLabels]);

  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    // Dim the evidence while new counts load, and behind a record's or a text's own places.
    const weighted = highlights.some(h => h.weight !== undefined);
    const level = updating ? 0.45 : dim || weighted ? 0.28 : 1;
    map.setPaintProperty("atlas-places", "circle-opacity", level);
    map.setPaintProperty("atlas-places", "circle-stroke-opacity", level);
    map.setPaintProperty("atlas-place-labels", "text-opacity", level < 1 ? 0.5 : 1);
    map.setPaintProperty("atlas-clusters", "icon-opacity", level);
    map.setPaintProperty("atlas-cluster-counts", "text-opacity", level);
    for (const layer of ["atlas-places", "atlas-place-labels", "atlas-clusters", "atlas-cluster-counts"]) map.setLayoutProperty(layer, "visibility", dim && hideRest ? "none" : "visible");
  }, [ready, updating, highlights, dim, hideRest]);

  const highlightKey = highlights.map(h => `${h.lon},${h.lat},${h.weight ?? ""},${h.tone ?? ""},${h.id ?? ""},${h.unit ?? ""},${h.no ?? ""},${h.label}`).join("|");
  const lineKey = (lines || []).map(l => `${l.from},${l.to},${l.weight},${l.dotted},${l.arrow}`).join("|");
  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    (map.getSource("lines") as GeoJSONSource).setData(lineFeatures(lines || []));
    (map.getSource("line-arrows") as GeoJSONSource).setData(arrowFeatures(lines || []));
  }, [ready, lineKey]);

  // Coin finds under the current filter, when their layer is on.
  const coinKey = coinLayer ? `${coinLayer}|${query({ ...filter, fam: "" })}` : "";
  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    map.setLayoutProperty("atlas-coinfinds", "visibility", coinLayer ? "visible" : "none");
    const source = map.getSource("coinfinds") as GeoJSONSource | undefined;
    source?.setData(findFeatures([]));   // never the points of another filter or type while the new ones load, or after a failure
    if (!coinLayer) return;
    const controller = new AbortController();
    api.findPoints(coinLayer, filterRef.current, controller.signal)
      .then(page => source?.setData(findFeatures(page.rows)))
      .catch(error => { if ((error as Error).name !== "AbortError") console.error(`Atlas map coin finds: ${(error as Error).message}`); });
    return () => controller.abort();
  }, [ready, coinKey]);
  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    (map.getSource("selected") as GeoJSONSource).setData(points(focus ? [focus] : []));
    // The open place is named by its own label; its ordinary one would say the same twice.
    map.setFilter("atlas-place-labels", focus ? ["all", ["!", ["has", "point_count"]], ["!=", ["get", "id"], focus.id]] : ["!", ["has", "point_count"]]);
    // Counted marks (find places with their numbers) and plain marks (the record itself, a mint) are drawn apart.
    (map.getSource("highlight") as GeoJSONSource).setData(points(highlights.filter(h => h.weight === undefined)));
    (map.getSource("texts") as GeoJSONSource).setData(points(highlights.filter(h => h.weight !== undefined)));
  }, [ready, focus?.id, highlightKey]);

  // Frame the open place or the marked points, once per request (`fitKey`). The data may arrive
  // after the request (a record's places load with the record), so this waits for it.
  // Every request is honoured once: returning to an earlier key (Ask's marks cleared, say) frames nothing.
  const fitted = useRef(new Set<number>(initialCamera && fitKey !== null ? [fitKey] : []));
  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map || fitKey === null || fitted.current.has(fitKey)) return;
    const pad = paddingRef.current;
    if (highlights.length > 1) {
      fitted.current.add(fitKey);
      const bounds = new maplibregl.LngLatBounds();
      highlights.forEach(h => bounds.extend([h.lon, h.lat]));
      // Margins that leave no room (a phone with the sheet up) would make the fit fail: keep at least a third of each side.
      const box = map.getContainer(), spare = (a: number, b: number, size: number) => fitRoom ? (a + b > size * fitRoom ? (size * fitRoom) / (a + b) : 1) : a + b > size * 0.66 ? (size * 0.33) / (a + b) : 1;
      const v = spare(pad.top + 70, pad.bottom + 50, box.clientHeight), h = spare(pad.left + 60, pad.right + 70, box.clientWidth);
      camera(() => map.fitBounds(bounds, { padding: { top: (pad.top + 70) * v, bottom: (pad.bottom + 50) * v, left: (pad.left + 60) * h, right: (pad.right + 70) * h }, maxZoom: 9, duration: 700 }), true);
    } else if (highlights.length === 1 || focus) {
      fitted.current.add(fitKey);
      const at = highlights.length === 1 ? highlights[0] : focus!;
      const zoom = highlights.length === 1 ? 9.5 : FOCUS_ZOOM[focus?.precision || "precise"] ?? 10;
      camera(() => map.easeTo({ center: [at.lon, at.lat], zoom: Math.max(map.getZoom(), zoom), duration: 800,
        offset: [(pad.left - pad.right) / 2, (pad.top - pad.bottom) / 2] }), true);
    }
  }, [ready, fitKey, focus?.id, focus?.precision, highlightKey]);

  // Back and Forward return to the camera kept in that page's address.
  const restored = useRef(restore?.n ?? 0);
  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map || !restore || restored.current === restore.n) return;
    restored.current = restore.n;
    const c = restore.camera;
    camera(() => map.easeTo({ center: [c.lng, c.lat], zoom: c.zoom, bearing: c.bearing, pitch: c.pitch, duration: 400 }), true);
  }, [ready, restore?.n]);

  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    applyAtlasMode(map, mode);
    // Real elevation whenever the Terrain layer is on: the mesh and the hillshade together.
    const apply = () => setTerrain(map, relief, mode);
    // Elevation tiles come from another host and are decoded on arrival: on the first paint they
    // wait until the places and the basemap are drawn, so they never compete with them.
    let waiting = false;
    const start = () => { waiting = false; settled.current = true; apply(); };
    if (settled.current || !relief) apply();
    else { waiting = true; map.once("idle", start); }
    return () => { if (waiting) map.off("idle", start); };
  }, [ready, mode, relief]);

  useEffect(() => {
    if (!ready) return;
    if (!roads) onRoadStateRef.current("off");
  }, [ready, roads, roadsAttempt]);

  return <div ref={element} id="at-map" className="at-map" />;
}

export default AtlasMap;
