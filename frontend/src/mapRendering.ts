import type { Map as AtlasMap, StyleSpecification } from "maplibre-gl";
import type { AtlasMode } from "./mapMode";
import { historicalStyle, TERRAIN_EXAGGERATION, TERRAIN_SOURCE_ID } from "./historicalStyle";
import { basemapLayerIds } from "./basemap";

// Keep the approved overview orientation after wheel/pan completion.
// The explicit compass action remains responsible for resetting north.
export const ATLAS_BEARING_SNAP = 0;

/** More travel per scroll input; native anchoring, easing and bounds stay intact.
 * The default rate also covers small wheel ticks and ctrl-wheel browser pinch.
 */
export function configureAtlasScrollZoom(scrollZoom: Pick<AtlasMap["scrollZoom"], "setWheelZoomRate" | "setZoomRate">) {
  scrollZoom.setWheelZoomRate(1 / 300);
  scrollZoom.setZoomRate(1 / 80);
}

// Diagnostic only: normal routes retain MapLibre's 300 ms symbol fade.
export function profileFadeDuration(search: string): 0 | 300 {
  const query = new URLSearchParams(search);
  return query.get("profile") === "1" && query.get("fadeExperiment") === "1" ? 0 : 300;
}

export function profileImageConcurrency(search: string): 8 | 16 {
  const query = new URLSearchParams(search);
  return query.get("profile") === "1" && query.get("imageConcurrencyExperiment") === "1" ? 8 : 16;
}

const layers = { historical: ["papyrus", ...basemapLayerIds, "water", "rivers-fine"], satellite: ["sat"], topographic: ["topo"] };

/**
 * Terrain: real elevation as 3D relief (all basemaps) plus hillshade from the
 * same elevation tiles over the historical basemap.
 */
export function setTerrain(map: Pick<AtlasMap, "getLayer" | "setLayoutProperty" | "setTerrain" | "getSource" | "getTerrain">, on: boolean, mode: AtlasMode) {
  if (map.getLayer("relief")) map.setLayoutProperty("relief", "visibility", on && mode === "historical" ? "visible" : "none");
  if (!map.getSource(TERRAIN_SOURCE_ID)) return;
  if (on === !!map.getTerrain()) return;
  map.setTerrain(on ? { source: TERRAIN_SOURCE_ID, exaggeration: TERRAIN_EXAGGERATION } : null);
}
export function atlasStyle(mode: AtlasMode): StyleSpecification {
  const style = historicalStyle();
  style.sources.sat = { type: "raster", tiles: ["https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless_3857/default/g/{z}/{y}/{x}.jpg"], tileSize: 256, maxzoom: 14 };
  style.sources.topo = { type: "raster", tiles: ["https://tile.opentopomap.org/{z}/{x}/{y}.png"], tileSize: 256, maxzoom: 17 };
  style.layers.push({ id: "sat", type: "raster", source: "sat" }, { id: "topo", type: "raster", source: "topo" });
  for (const [key, ids] of Object.entries(layers)) for (const layer of style.layers) {
    if (ids.includes(layer.id)) layer.layout = { ...layer.layout, visibility: key === mode ? "visible" : "none" };
  }
  return style;
}
export function applyAtlasMode(map: Pick<AtlasMap, "getLayer" | "setLayoutProperty">, mode: AtlasMode) {
  for (const [key, ids] of Object.entries(layers)) for (const id of ids) {
    if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", key === mode ? "visible" : "none");
  }
}

/** Recreate only a failed raster source; keep the map and custom evidence layers. */
export function retryAtlasRasterSource(map: Pick<AtlasMap, "getLayer" | "removeLayer" | "getSource" | "removeSource" | "addSource" | "addLayer" | "setLayoutProperty">, mode: AtlasMode) {
  if (mode === "historical") return;
  const id = mode === "satellite" ? "sat" : "topo";
  if (map.getLayer(id)) map.removeLayer(id);
  if (map.getSource(id)) map.removeSource(id);
  const source = atlasStyle(mode).sources[id];
  if (!source || source.type !== "raster") throw new Error("Selected raster source is unavailable.");
  map.addSource(id, source);
  const before = map.getLayer("roman-road-selected") ? "roman-road-selected" : map.getLayer("rw-place-clusters") ? "rw-place-clusters" : undefined;
  map.addLayer({ id, type: "raster", source: id }, before);
  applyAtlasMode(map, mode);
}

// Terrain depth/framebuffer state can become stale after canvas resizing. Keep
// resolution stable during camera motion, and rebuild only the terrain renderer
// after an actual settled size/device change. Sources and their data stay intact.
export function installResolutionPolicy(map: Pick<AtlasMap, "on" | "off" | "getPixelRatio" | "setPixelRatio" | "getCanvas" | "getTerrain" | "setTerrain" | "getSource">, physicalRatio: () => number, ready: () => boolean = () => true) {
  let applying = false, closed = false, timer: ReturnType<typeof setTimeout> | undefined;
  const dimensions = () => {
    const canvas = map.getCanvas();
    return [canvas.clientWidth, canvas.clientHeight, canvas.width, canvas.height, physicalRatio()].join(":");
  };
  let settledDimensions = dimensions();
  const settle = () => {
    if (closed || applying || !ready()) return;
    applying = true;
    try {
      const ratio = Math.min(physicalRatio(), 1.5);
      if (map.getPixelRatio() !== ratio) map.setPixelRatio(ratio);
      const next = dimensions();
      if (next === settledDimensions) return;
      settledDimensions = next;
      const terrain = map.getTerrain();
      if (terrain && map.getSource(terrain.source)) {
        // Public API clears stale terrain framebuffers without replacing styles,
        // places, roads or DEM sources. Terrain tiles may be revalidated.
        map.setTerrain(null);
        map.setTerrain(terrain);
      }
    } finally { applying = false; }
  };
  const schedule = () => {
    if (closed || applying) return;
    clearTimeout(timer); timer = setTimeout(settle, 180);
  };
  const reset = () => { clearTimeout(timer); settledDimensions = dimensions(); };
  map.on("resize", schedule); map.on("style.load", reset);
  return () => { closed = true; clearTimeout(timer); map.off("resize", schedule); map.off("style.load", reset); };
}
