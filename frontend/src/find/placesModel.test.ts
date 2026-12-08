import { describe, expect, it } from "vitest";
import type { FilterPlace, ProvConfig, SourceInfo } from "../provenanceWorks";
import { countryCounts, EMPTY_PLACES, layoutOf, licenceLine, linkedWorks, listPlaces, pageOf, parsePlaces, placeId, placesUrl, placeUrl, providerLine, totals, typeCounts, typeTabs } from "./placesModel";

const place = (id: string, kind: string, works: number, country = "AT"): FilterPlace => ({ id, name: id, kind, country, lat: 0, lon: 0, works, sources: {} } as FilterPlace);
const source = (over: Partial<SourceInfo> = {}): SourceInfo => ({ kind: "card", label: "National Archives card", records: 10, works: 4, works_placed: 0, first: null, last: null, institutions: [], rights: [], link: null, ...over });

describe("the addresses of Art provenance", () => {
  it("names each page", () => {
    expect(pageOf("/provenance")).toBe("start");
    expect(pageOf("/provenance/")).toBe("start");
    expect(pageOf("/provenance/find")).toBe("find");
    expect(pageOf("/provenance/places")).toBe("places");
    expect(pageOf("/provenance/review")).toBe("review");
    expect(pageOf("/provenance/place/alt-aussee")).toBe("place");
    expect(pageOf("/provenance/sources")).toBe("sources");
    expect(pageOf("/provenance/map")).toBe("map");
    expect(pageOf("/provenance/work/card:1")).toBe("map");
  });
  it("reads a place's id back from its address", () => {
    expect(placeId(placeUrl("Q64 / Berlin"))).toBe("Q64 / Berlin");
    expect(placeId("/provenance/places")).toBe("");
  });
  it("opens the new pages on a fresh load, and the map only for the map's own addresses", () => {
    expect(layoutOf("/provenance", null)).toBe("new");
    expect(layoutOf("/provenance/places", null)).toBe("new");
    expect(layoutOf("/provenance/map", null)).toBe("map");
    expect(layoutOf("/provenance/work/card:1", null)).toBe("map");
  });
  it("keeps the reader in the map on Back to an address both layouts show, and always leaves it for Find", () => {
    expect(layoutOf("/provenance/places", "map")).toBe("map");
    expect(layoutOf("/provenance/place/x", "new")).toBe("new");
    expect(layoutOf("/provenance/find", "map")).toBe("new");
    expect(layoutOf("/provenance/review", "map")).toBe("new");
    expect(layoutOf("/provenance/works", "new")).toBe("map");
  });
  it("returns to the map for an address the map wrote, on a reload or from a copied link, but never for Find", () => {
    expect(layoutOf("/provenance/places", null, true)).toBe("map");
    expect(layoutOf("/provenance", "new", true)).toBe("map");
    expect(layoutOf("/provenance/find", null, true)).toBe("new");
  });
});

describe("the list of places", () => {
  const all = [place("Alt Aussee", "depot", 900), place("Munich", "collecting", 2000, "DE"), place("Bern", "town", 3, "CH"), place("Aachen", "town", 3, "DE")];
  it("counts the types present, most first", () => {
    expect(typeCounts(all).map(t => [t.kind, t.count])).toEqual([["town", 2], ["depot", 1], ["collecting", 1]]);
  });
  it("orders by works, then by name, and can order by name", () => {
    expect(listPlaces(all, { q: "", type: "", country: "", sort: "works", desc: true }).map(p => p.id)).toEqual(["Munich", "Alt Aussee", "Aachen", "Bern"]);
    expect(listPlaces(all, { q: "", type: "", country: "", sort: "name", desc: false }).map(p => p.id)).toEqual(["Aachen", "Alt Aussee", "Bern", "Munich"]);
  });
  it("keeps one type and the names that hold the words typed, without changing the list it was given", () => {
    expect(listPlaces(all, { q: "", type: "town", country: "", sort: "works", desc: true }).map(p => p.id)).toEqual(["Aachen", "Bern"]);
    expect(listPlaces(all, { q: "auss", type: "", country: "", sort: "works", desc: true }).map(p => p.id)).toEqual(["Alt Aussee"]);
    expect(all[0].id).toBe("Alt Aussee");
  });
});

describe("the Places address", () => {
  it("opens with the most works first and writes nothing for that", () => {
    expect(parsePlaces("")).toEqual(EMPTY_PLACES);
    expect(placesUrl(EMPTY_PLACES)).toBe("/provenance/places");
  });
  it("holds the search, the type, the country, the order and the page, and reads them back", () => {
    const s = { q: "par", type: "town", country: "FR", sort: "name" as const, desc: false, page: 2 };
    expect(placesUrl(s)).toBe("/provenance/places?q=par&type=town&country=FR&sort=name&page=2");
    expect(parsePlaces(placesUrl(s).split("?")[1])).toEqual(s);
    const up = { ...EMPTY_PLACES, desc: false };
    expect(parsePlaces(placesUrl(up).split("?")[1])).toEqual(up);
    expect(parsePlaces(placesUrl({ ...s, desc: true }).split("?")[1]).desc).toBe(true);
  });
  it("ignores an order or a page it does not know", () => {
    expect(parsePlaces("sort=nonsense&page=-3&country=france")).toEqual(EMPTY_PLACES);
  });
});

describe("the list of places, narrowed", () => {
  const all = [place("Alt Aussee", "depot", 900, "AT"), place("Munich", "collecting", 2000, "DE"), place("Bern", "town", 3, "CH"), place("Aachen", "town", 3, "DE")];
  it("keeps one country, and turns an order round", () => {
    expect(listPlaces(all, { q: "", type: "", country: "DE", sort: "works", desc: true }).map(p => p.id)).toEqual(["Munich", "Aachen"]);
    expect(listPlaces(all, { q: "", type: "", country: "", sort: "works", desc: false }).map(p => p.id)).toEqual(["Aachen", "Bern", "Alt Aussee", "Munich"]);
    expect(listPlaces(all, { q: "", type: "", country: "", sort: "name", desc: true }).map(p => p.id)).toEqual(["Munich", "Bern", "Alt Aussee", "Aachen"]);
  });
  it("keeps the tabs in the whole list's order, with what each would list now", () => {
    const narrowed = all.filter(p => p.id !== "Bern" && p.id !== "Aachen");
    expect(typeTabs(all, narrowed, "").map(t => [t.kind, t.count])).toEqual([["depot", 1], ["collecting", 1]]);
    expect(typeTabs(all, narrowed, "town").map(t => [t.kind, t.count])).toEqual([["town", 0], ["depot", 1], ["collecting", 1]]);
  });
  it("counts the countries present, most places first", () => {
    expect(countryCounts(all).map(c => [c.id, c.count])).toEqual([["DE", 2], ["AT", 1], ["CH", 1]]);
  });
});

describe("a source's row", () => {
  it("names one provider, two, or how many and the largest", () => {
    expect(providerLine(source())).toBe("");
    expect(providerLine(source({ institutions: [{ name: "NARA", records: 9 }] }))).toBe("NARA");
    expect(providerLine(source({ institutions: [{ name: "A", records: 9 }, { name: "B", records: 4 }, { name: "C", records: 1 }] }))).toBe("3 providers, most from A, B");
  });
  it("gives the licence most records carry, and says when there are more", () => {
    expect(licenceLine(source())).toBe("");
    expect(licenceLine(source({ rights: [{ name: "Public domain.", records: 9 }] }))).toBe("Public domain");
    expect(licenceLine(source({ rights: [{ name: "CC BY", records: 1 }, { name: "CC0", records: 9 }] }))).toBe("CC0 (+1 more)");
  });
  it("gives no linked works for a source whose records never form a work", () => {
    expect(linkedWorks(source())).toBe(4);
    expect(linkedWorks(source({ work: false }))).toBeNull();
    expect(linkedWorks(source({ works: 0 }))).toBeNull();
  });
  it("adds up the holding and leaves out a source with no records", () => {
    const cfg = { exported_at: "2026-10-30T12:00:00Z", works: 7, sources: [source(), source({ kind: "x", records: 0 }), source({ kind: "lot", records: 5 })] } as ProvConfig;
    expect(totals(cfg)).toEqual({ records: 15, sources: 2, works: 7, date: "30 October 2026" });
    expect(totals({ ...cfg, exported_at: "" }).date).toBe("");
  });
});
