/** Modern borders and country names, under everything Atlas draws, for a map of the twentieth century. */
import type { Map as MapLibreMap } from "maplibre-gl";

const GEO = "https://tiles.openfreemap.org/planet";
const LAYERS = ["ow-borders", "ow-countries"];

export function addGeography(map: MapLibreMap, visible: boolean) {
  if (!map.getSource("ow-geo")) map.addSource("ow-geo", { type: "vector", url: GEO });
  const before = "atlas-regions-major";
  map.addLayer({ id: "ow-borders", type: "line", source: "ow-geo", "source-layer": "boundary", filter: ["all", ["==", ["get", "admin_level"], 2], ["!=", ["get", "maritime"], 1]],
    paint: { "line-color": "#c7bea9", "line-width": 0.9 } }, before);
  map.addLayer({ id: "ow-countries", type: "symbol", source: "ow-geo", "source-layer": "place", filter: ["==", ["get", "class"], "country"], maxzoom: 7.5,
    layout: { "text-field": ["coalesce", ["get", "name:en"], ["get", "name"]], "text-font": ["Noto Sans Regular"], "text-size": 11, "text-transform": "uppercase", "text-letter-spacing": 0.15, "text-max-width": 8 },
    paint: { "text-color": "#a69f8e" } }, before);
  setGeography(map, visible);
}

export function setGeography(map: MapLibreMap, visible: boolean) {
  for (const id of LAYERS) if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", visible ? "visible" : "none");
}
