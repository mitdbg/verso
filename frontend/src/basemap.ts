import type { FillLayerSpecification, LineLayerSpecification, VectorSourceSpecification } from "maplibre-gl";
import manifestJson from "./basemapManifest.json";
import worldManifestJson from "./worldBasemapManifest.json";

/** Local Mediterranean water basemap written by tools/build_basemap_tiles.mjs. */
export interface BasemapManifest {
  version: 1;
  asset: string;
  sha256: string;
  bytes: number;
  attribution: string;
  license: string;
  licenseUrl: string;
  sourceVersion: string;
  sourceLayers: string[];
  minzoom: number;
  maxzoom: number;
  bounds: [number, number, number, number];
  tiles: number;
}

function validate(value: BasemapManifest, prefix = "basemap"): BasemapManifest {
  if (value.version !== 1 || !/^[0-9a-f]{64}$/.test(value.sha256) || value.asset !== `/tiles/${prefix}-${value.sha256.slice(0, 16)}.pmtiles`)
    throw new Error("Invalid basemap manifest: asset and digest do not match");
  if (JSON.stringify(value.sourceLayers) !== JSON.stringify(["water", "coastline", "rivers"]))
    throw new Error("Invalid basemap manifest: unexpected source layers");
  return value;
}

export const basemapManifest = validate(manifestJson as unknown as BasemapManifest);
/** The whole globe at zooms 0-4 (Natural Earth via OpenMapTiles), fetched whole on the first paint. */
export const worldManifest = validate(worldManifestJson as unknown as BasemapManifest, "world");
export const BASEMAP_SOURCE_ID = "basemap";
export const WORLD_SOURCE_ID = "world";
/** Zoom from which the regional archive (Mediterranean, Black Sea, Near East) adds detail. */
export const REGIONAL_MINZOOM = 5;
/** Zoom from which the detailed OpenFreeMap water layer should take over. */
export const BASEMAP_HANDOFF_ZOOM = 8;
/** Darker than the sea so a river still reads over hillshade. */
export const RIVER_COLOR = "#5b93a3";
export const basemapLayerIds = ["world-water", "world-coastline", "world-rivers", "basemap-water", "basemap-coastline", "basemap-rivers"];

/** Vector source over the world archive. */
export function worldSource(): VectorSourceSpecification {
  return {
    type: "vector", tiles: [`pmtiles://${worldManifest.asset}/{z}/{x}/{y}`],
    minzoom: 0, maxzoom: worldManifest.maxzoom, attribution: worldManifest.attribution,
  };
}

/**
 * World water everywhere (overzoomed past zoom 4, the same colour as the regional
 * fill so the two never show a seam); world coast and rivers only below the
 * regional archive's first zoom, so the coast is never drawn twice.
 */
export function worldLayers(source = WORLD_SOURCE_ID): (FillLayerSpecification | LineLayerSpecification)[] {
  return [
    // Stops at 6.5: overzoomed further, its generalised coast would cover small islands (Santorini).
    { id: "world-water", type: "fill", source, "source-layer": "water", maxzoom: 6.5,
      paint: { "fill-color": "#9dbec4", "fill-antialias": false } },
    { id: "world-coastline", type: "line", source, "source-layer": "coastline", minzoom: 2.5, maxzoom: REGIONAL_MINZOOM,
      layout: { "line-join": "round", "line-cap": "round" },
      paint: { "line-color": "#6f9aa3", "line-width": 0.6, "line-opacity": 0.8 } },
    { id: "world-rivers", type: "line", source, "source-layer": "rivers", minzoom: 1.5, maxzoom: REGIONAL_MINZOOM,
      layout: { "line-join": "round", "line-cap": "round" },
      paint: { "line-color": RIVER_COLOR, "line-width": ["interpolate", ["linear"], ["zoom"], 1.5, 0.6, 5, 1.4] } },
  ];
}

/** Vector source over the basemap PMTiles archive (needs the "pmtiles" protocol registered). */
export function basemapSource(): VectorSourceSpecification {
  return {
    type: "vector",
    tiles: [`pmtiles://${basemapManifest.asset}/{z}/{x}/{y}`],
    // Below this the world archive draws the map; no requests to this one.
    minzoom: REGIONAL_MINZOOM,
    maxzoom: basemapManifest.maxzoom,
    bounds: basemapManifest.bounds,
    attribution: basemapManifest.attribution,
  };
}

/**
 * Water fill, coastline and river layers. Insert them where the OpenFreeMap "water"
 * layer sits today and give that layer `minzoom: BASEMAP_HANDOFF_ZOOM` for fine detail;
 * these layers stop at maxzoom 9 so the two overlap for one zoom level.
 */
export function basemapLayers(source = BASEMAP_SOURCE_ID): (FillLayerSpecification | LineLayerSpecification)[] {
  return [
    {
      id: "basemap-water", type: "fill", source, "source-layer": "water", minzoom: REGIONAL_MINZOOM,  // overzoomed under the finer OpenFreeMap water, so the sea never goes blank while it loads
      paint: { "fill-color": "#9dbec4", "fill-antialias": false },
    },
    {
      // Lines are the costly part of the basemap; below zoom 5 the water fill alone draws the coast.
      id: "basemap-coastline", type: "line", source, "source-layer": "coastline", minzoom: 5, maxzoom: BASEMAP_HANDOFF_ZOOM + 1,
      layout: { "line-join": "round", "line-cap": "round" },
      paint: { "line-color": "#6f9aa3", "line-width": ["interpolate", ["linear"], ["zoom"], 3, 0.6, 6, 0.9, 9, 1.2], "line-opacity": 0.85 },
    },
    {
      id: "basemap-rivers", type: "line", source, "source-layer": "rivers", minzoom: REGIONAL_MINZOOM, maxzoom: BASEMAP_HANDOFF_ZOOM + 1,
      layout: { "line-join": "round", "line-cap": "round" },
      paint: { "line-color": RIVER_COLOR, "line-width": ["interpolate", ["linear"], ["zoom"], 5, 1.4, 7, 1.8, 9, 2.2] },
    },
  ];
}
