import { describe, expect, it } from "vitest";

import { historicalStyle, TERRAIN_TILE_URL } from "./historicalStyle";
import { basemapLayerIds } from "./basemap";

describe("historical basemap", () => {
  it("draws water and coast from the local archive, with relief off until asked for", () => {
    const style = historicalStyle();
    expect(style.terrain).toBeUndefined();
    const source = style.sources["hillshade-dem"];
    expect(source.type).toBe("raster-dem");
    expect("tiles" in source && source.tiles).toEqual([TERRAIN_TILE_URL]);
    const basemap = style.sources.basemap;
    expect(basemap.type).toBe("vector");
    expect("tiles" in basemap && basemap.tiles?.[0]).toMatch(/^pmtiles:\/\/\/tiles\/basemap-[0-9a-f]{16}\.pmtiles\//);
    const ids = style.layers.map(l => l.id);
    expect(ids).toEqual(["papyrus", "relief", ...basemapLayerIds]);
    expect(Object.keys(style.sources)).not.toContain("geography"); // no external request before zoom 7.5
    expect(style.layers.find(l => l.id === "relief")?.layout?.visibility).toBe("none");
    // A globe, with a separate elevation source for 3D terrain (set at runtime by the Terrain layer).
    expect(style.projection).toEqual({ type: "globe" });  // a sphere at every zoom
    expect(style.sources["terrain-dem"]).toMatchObject({ type: "raster-dem", encoding: "terrarium", tiles: [TERRAIN_TILE_URL] });
    expect(style.sky?.["atmosphere-blend"]).toBeDefined();

  });
});
