import { describe, expect, it } from "vitest";
import type { FilterPlace } from "../provenanceWorks";
import { fitOf, marksOf, share } from "./mapModel";
import { EMPTY_FIND, findUrl, parseFind } from "./findModel";

const place = (id: string, lat: number, lon: number, works: number): FilterPlace => ({ id, name: id, kind: "town", country: "DE", lat, lon, works, sources: {} } as FilterPlace);

describe("the map view of Find", () => {
  it("is part of Find's address and nothing else changes", () => {
    expect(findUrl({ ...EMPTY_FIND, q: "dou", view: "map" })).toBe("/provenance/find?q=dou&view=map");
    expect(parseFind("?q=dou&view=map").view).toBe("map");
    expect(parseFind("?q=dou&view=else").view).toBe("");
    expect(findUrl(parseFind("?q=dou"))).toBe("/provenance/find?q=dou");
  });
  it("marks the places that have a position and a work, most works first", () => {
    const marks = marksOf([place("a", 48, 11, 5), place("none", 0, 0, 9), place("empty", 50, 8, 0), place("b", 52, 4, 70)], p => p.kind);
    expect(marks.map(m => [m.n, m.id, m.works, m.note])).toEqual([[0, "b", 70, "town"], [1, "a", 5, "town"]]);
  });
  it("fits where most of the works are, so one far place does not shrink the rest", () => {
    const near = [place("m", 48.1, 11.6, 600), place("p", 48.9, 2.3, 300), place("a", 52.4, 4.9, 90)];
    const marks = marksOf([...near, place("far", 40.7, -74, 5)], () => "");
    const fit = fitOf(marks);
    expect(fit).not.toBeNull();
    const [[west], [east]] = fit as [[number, number], [number, number]];
    expect(west).toBeGreaterThan(-10);
    expect(east).toBeGreaterThan(11.6);
    expect(fitOf([])).toBeNull();
    const one = fitOf(marksOf([place("m", 48.1, 11.6, 3)], () => "")) as [[number, number], [number, number]];
    expect(one[1][0] - one[0][0]).toBeGreaterThan(0.5);
  });
  it("gives each place a bar by its share of the largest", () => {
    expect(share(50, 100)).toBe(0.5);
    expect(share(1, 100000)).toBe(0.02);
    expect(share(5, 0)).toBe(0);
  });
});

describe("the view and the other filters", () => {
  it("keeps the view when the question changes, and starts at the first page", async () => {
    const { changed } = await import("./findModel");
    const next = changed({ ...EMPTY_FIND, view: "map", page: 3 }, { at: "aussee" });
    expect([next.view, next.at, next.page]).toEqual(["map", "aussee", 1]);
    expect(findUrl(next)).toBe("/provenance/find?at=aussee&view=map");
  });
});
