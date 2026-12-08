import type { StyleSpecification } from "maplibre-gl";
import { basemapLayers, basemapSource, BASEMAP_SOURCE_ID, worldLayers, worldSource, WORLD_SOURCE_ID } from "./basemap";

// The production frontend is served as a static bundle, so a development-only
// Vite proxy cannot satisfy a relative /terrain path. Use the same governed
// Terrarium dataset directly in development and production.
export const TERRAIN_TILE_URL = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png";
export const TERRAIN_ATTRIBUTION = "Elevation: Terrain Tiles on AWS Open Data (Mapzen; SRTM, GMTED2010, ETOPO1 and others)";
export const GLYPHS_URL = "https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf";
/**
 * Glyph ranges Atlas serves itself (public/fonts, Noto Sans under the SIL Open Font Licence, as
 * OpenFreeMap serves them): the Latin range of the two fonts the map uses, which holds every digit
 * of a ring's count and most place names. The font host answered in 5 to 9 s from the operator's
 * network, and the rings and labels waited for it. Other ranges still come from OpenFreeMap.
 */
export const LOCAL_GLYPHS = ["Noto Sans Regular/0-255", "Noto Sans Bold/0-255"];
/** The address to read a glyph range from: Atlas's own copy when it has one, else the font host's. */
export function glyphUrl(url: string, origin = globalThis.location?.origin ?? ""): string {
  const m = /^https:\/\/tiles\.openfreemap\.org\/fonts\/([^/]+)\/(\d+-\d+)\.pbf$/.exec(url);
  if (!m) return url;
  const stack = decodeURIComponent(m[1]);
  return LOCAL_GLYPHS.includes(`${stack}/${m[2]}`) ? `${origin}/fonts/${encodeURIComponent(stack)}/${m[2]}.pbf` : url;
}

/** Vertical exaggeration of 3D terrain: enough to read Parnassus or Santorini's caldera, not a caricature. */
export const TERRAIN_EXAGGERATION = 1.5;
export const TERRAIN_SOURCE_ID = "terrain-dem";
/** Space around the globe, in Atlas's ink; the atmosphere is a pale wash of the land colour. */
export const SPACE_COLOR = "#1f2b28";

/**
 * Physical geometry only, on a globe: land colour, water and coastline from Atlas's own
 * basemap archive up to zoom 8 (no external request, so the Mediterranean is
 * never blank), OpenFreeMap water for finer detail beyond (added by the map
 * when first zoomed past 7.5, so the first paint makes no request for it), and
 * terrain (3D relief plus hillshade from the same elevation tiles) when the
 * Terrain layer is on. The world archive covers the whole globe at low zoom.
 * Source contract for the fine water: hyperknot/openfreemap-styles positron.
 */
export function historicalStyle(): StyleSpecification {
  return {
    version: 8,
    glyphs: GLYPHS_URL,
    // A sphere at every zoom a reader can tell the difference at. MapLibre's globe hands over to
    // Web Mercator between zoom 10 and 12, where the two are the same picture.
    projection: { type: "globe" },
    sky: {
      "sky-color": "#c9d6d3", "horizon-color": "#efe7d2", "fog-color": "#efe7d2",
      "sky-horizon-blend": 0.6, "horizon-fog-blend": 0.6, "fog-ground-blend": 0.9,
      // A thin atmosphere around the globe that fades out as the view comes down to a region.
      "atmosphere-blend": ["interpolate", ["linear"], ["zoom"], 0, 0.55, 5, 0.3, 8, 0],
    },
    sources: {
      [WORLD_SOURCE_ID]: worldSource(),
      [BASEMAP_SOURCE_ID]: basemapSource(),
      "hillshade-dem": {
        type: "raster-dem", tiles: [TERRAIN_TILE_URL],
        tileSize: 256, encoding: "terrarium", maxzoom: 12,
        attribution: TERRAIN_ATTRIBUTION,
      },
      // A second source over the same tiles for 3D terrain (MapLibre advises not sharing one
      // raster-dem source between terrain and hillshade); the browser cache serves both.
      [TERRAIN_SOURCE_ID]: {
        type: "raster-dem", tiles: [TERRAIN_TILE_URL],
        tileSize: 256, encoding: "terrarium", maxzoom: 12,
      },
    },
    layers: [
      { id: "papyrus", type: "background", paint: { "background-color": "#efe7d2" } },
      {
        id: "relief",
        type: "hillshade",
        source: "hillshade-dem",
        layout: { visibility: "none" },
        paint: {
          "hillshade-shadow-color": "#806544",
          "hillshade-highlight-color": "#fff7df",
          "hillshade-accent-color": "#b29970",
          "hillshade-exaggeration": ["interpolate", ["linear"], ["zoom"], 2, 0.8, 7, 0.6, 10, 0.45],
          "hillshade-illumination-direction": 315,
        },
      },
      ...worldLayers(),
      ...basemapLayers(),
    ],
  };
}
