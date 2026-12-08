import { afterEach, describe, expect, it, vi } from "vitest";
import { applyAtlasMode, atlasStyle, installResolutionPolicy, profileFadeDuration, profileImageConcurrency, retryAtlasRasterSource } from "./mapRendering";

afterEach(() => vi.useRealTimers());
describe("retained map rendering", () => {
  it("enables zero symbol fade only with both exact diagnostic flags", () => {
    expect(profileFadeDuration("?profile=1&fadeExperiment=1")).toBe(0);
    for (const query of ["", "?profile=1", "?fadeExperiment=1", "?profile=0&fadeExperiment=1", "?profile=1&fadeExperiment=0", "?profile=true&fadeExperiment=1", "?profile=1&fadeExperiment=true"]) {
      expect(profileFadeDuration(query)).toBe(300);
    }
  });
  it("reduces image concurrency only with both exact diagnostic flags", () => {
    expect(profileImageConcurrency("?profile=1&imageConcurrencyExperiment=1")).toBe(8);
    for (const query of ["", "?profile=1", "?imageConcurrencyExperiment=1", "?profile=0&imageConcurrencyExperiment=1", "?profile=1&imageConcurrencyExperiment=0"])
      expect(profileImageConcurrency(query)).toBe(16);
  });
  it("keeps one source set across all visual modes", () => {
    for (const mode of ["historical", "satellite", "topographic"] as const) {
      const style = atlasStyle(mode);
      expect(Object.keys(style.sources)).toEqual(["world", "basemap", "hillshade-dem", "terrain-dem", "sat", "topo"]); // OpenFreeMap is added only past zoom 7.5
      expect(style.terrain).toBeUndefined();
      const calls = new Map();
      applyAtlasMode({ getLayer: id => ({ id }) as never, setLayoutProperty: (id, name, value) => { calls.set(id, [name,value]); return {} as never; } }, mode);
      expect(calls.get(mode === "historical" ? "water" : mode === "satellite" ? "sat" : "topo")).toEqual(["visibility","visible"]);
      expect(style.layers.filter(layer => layer.layout?.visibility === "visible").map(layer => layer.id)).toEqual(mode === "historical" ? ["papyrus", "world-water", "world-coastline", "world-rivers", "basemap-water", "basemap-coastline", "basemap-rivers"] : [mode === "satellite" ? "sat" : "topo"]);
    }
  });
  it("recreates only a failed satellite raster source on Retry, retaining evidence and road layers", () => {
    const sources = new Set(["sat", "terrain", "rw-collection-places", "roman-roads"]);
    const layers = new Set(["sat", "rw-place-clusters", "roman-road-selected"]);
    const removeLayer = vi.fn((id: string) => { layers.delete(id); });
    const removeSource = vi.fn((id: string) => { sources.delete(id); });
    const addSource = vi.fn((id: string) => { sources.add(id); });
    const addLayer = vi.fn((layer: { id: string }) => { layers.add(layer.id); });
    retryAtlasRasterSource({ getLayer: (id: string) => layers.has(id) ? ({ id }) as never : undefined,
      removeLayer, getSource: (id: string) => sources.has(id) ? ({}) as never : undefined,
      removeSource, addSource, addLayer, setLayoutProperty: vi.fn() } as never, "satellite");
    expect(removeLayer).toHaveBeenCalledExactlyOnceWith("sat");
    expect(removeSource).toHaveBeenCalledExactlyOnceWith("sat");
    expect(addSource).toHaveBeenCalledExactlyOnceWith("sat", expect.objectContaining({ type: "raster" }));
    expect(addLayer).toHaveBeenCalledWith(expect.objectContaining({ id: "sat" }), "roman-road-selected");
    expect(sources).toEqual(new Set(["sat", "terrain", "rw-collection-places", "roman-roads"]));
    expect(layers).toEqual(new Set(["sat", "rw-place-clusters", "roman-road-selected"]));
  });
  it("keeps resolution stable in motion and repairs terrain once per settled canvas change", () => {
    vi.useFakeTimers();
    const events = new Map<string, Set<() => void>>(); let ratio = 1.5, physical = 2, ready = true;
    const canvas = { clientWidth: 800, clientHeight: 600, width: 1200, height: 900 };
    const terrain = { source: "terrain", exaggeration: 1 };
    let activeTerrain: typeof terrain | null = terrain;
    const emit = (name: string) => events.get(name)?.forEach(callback => callback());
    const setter = vi.fn((next: number) => { ratio = next; canvas.width = canvas.clientWidth * ratio; canvas.height = canvas.clientHeight * ratio; emit("movestart"); emit("resize"); emit("moveend"); });
    const terrainSetter = vi.fn((next: typeof terrain | null) => { activeTerrain = next; emit("idle"); });
    const map = { on: (name: string, callback: () => void) => { if (!events.has(name)) events.set(name,new Set()); events.get(name)!.add(callback); }, off: (name: string, callback: () => void) => events.get(name)?.delete(callback), getPixelRatio: () => ratio, setPixelRatio: setter, getCanvas: () => canvas, getTerrain: () => activeTerrain, setTerrain: terrainSetter, getSource: () => ({}) };
    const dispose = installResolutionPolicy(map as never, () => physical, () => ready);
    for (const event of ["idle", "movestart", "moveend", "resize"]) emit(event);
    vi.advanceTimersByTime(200);
    expect(setter).not.toHaveBeenCalled(); expect(terrainSetter).not.toHaveBeenCalled();
    // A mobile → desktop burst refreshes exactly once after the final size.
    canvas.clientWidth = 390; canvas.width = 585; emit("resize");
    vi.advanceTimersByTime(100);
    canvas.clientWidth = 920; canvas.width = 1380; emit("resize");
    vi.advanceTimersByTime(180);
    expect(terrainSetter.mock.calls).toEqual([[null], [terrain]]);
    emit("idle"); emit("resize"); emit("moveend"); vi.advanceTimersByTime(200);
    expect(terrainSetter).toHaveBeenCalledTimes(2);
    physical = 1; emit("resize"); vi.advanceTimersByTime(180);
    expect(ratio).toBe(1); expect(terrainSetter).toHaveBeenCalledTimes(4);
    physical = 2; emit("resize"); vi.advanceTimersByTime(180);
    expect(ratio).toBe(1.5); expect(terrainSetter).toHaveBeenCalledTimes(6);
    // A retry or replaced style invalidates pending work without touching sources.
    canvas.clientWidth = 700; emit("resize"); ready = false;
    vi.advanceTimersByTime(180); expect(terrainSetter).toHaveBeenCalledTimes(6);
    ready = true; emit("style.load");
    canvas.clientWidth = 710; emit("resize"); emit("style.load");
    vi.advanceTimersByTime(180); expect(terrainSetter).toHaveBeenCalledTimes(6);
    // An explicitly disabled mesh stays disabled across resizing.
    activeTerrain = null; canvas.clientHeight = 500; canvas.height = 750;
    emit("resize"); vi.advanceTimersByTime(180); expect(terrainSetter).toHaveBeenCalledTimes(6);
    canvas.clientWidth = 600; emit("resize"); dispose(); vi.advanceTimersByTime(500);
    expect(terrainSetter).toHaveBeenCalledTimes(6);
    expect([...events.values()].every(callbacks => !callbacks.size)).toBe(true);
  });
});
