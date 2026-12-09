import { describe, expect, it } from "vitest";
import type { FileRecord, WorkAnswer, WorkStop } from "../provenanceWorks";
import { citeText, compareIds, dedupePlaceLines, fileId, fileUrl, identLabel, parseProvenanceTimeline, placeLines, sections, splitNotes } from "./recordModel";

const stop = (over: Partial<WorkStop> & { words?: string; date?: string | null; written?: string }): WorkStop => ({ n: 1, place: { id: "aussee", name: "Alt Aussee", lat: 0, lon: 0, kind: "depot", country: "AT" }, also: [], now: false, paper: null,
  rows: [{ record_id: "card:1", layer: "depot", status: "placed", place_id: "aussee", written: over.written ?? "Aussee", words: over.words ?? "Depot: Aussee", field: "Depot", how: "field", lang: null, date_words: over.date === undefined ? "By 8.7.45" : over.date, date_how: null }], ...over });
const record = (id: string, label: string): FileRecord => ({ id, kind: "card", kind_label: "National Archives card", label, title: "t", artist: null, catalogued: null, ref: null, url: null, url_label: null, why: [], facts: [], blocks: [], history: null, notes: [], images: [], image_note: null, reading: [],
  cite: { title: "t", artist: null, source: null, identifier: "x", uri: null, text_of: null }, fields: [] });
const file = (over: { records?: FileRecord[]; others?: string[]; numbers?: number; stops?: WorkStop[] } = {}): WorkAnswer => ({ id: "card:1", stops: over.stops ?? [],
  file: { titles: [], identification: [], machine_reading: "", records: over.records ?? [record("card:1", "Munich accession card")],
    numbers: { stated: Array.from({ length: over.numbers ?? 0 }, (_, i) => ({ kind: "munich", label: "Munich number", norm: String(i), value: String(i), stated: [] })),
      others: { total: (over.others ?? []).length, items: (over.others ?? []).map(id => ({ id })) } } } } as unknown as WorkAnswer);

describe("the address of a record's file", () => {
  it("keeps a record's id readable and reads it back", () => {
    expect(fileUrl("card:167397448")).toBe("/provenance/file/card:167397448");
    expect(fileId("/provenance/file/card:167397448")).toBe("card:167397448");
    expect(fileId(fileUrl("sale_lot:D-2005:0743[a]"))).toBe("sale_lot:D-2005:0743[a]");
    expect(fileId(fileUrl("museum:rijks:20027972"))).toBe("museum:rijks:20027972");
  });
  it("is no other address", () => {
    expect(fileId("/provenance/find")).toBe("");
    expect(fileId("/provenance/file")).toBe("");
    expect(fileId("/provenance/files/x")).toBe("");
  });
});

describe("a museum's ownership line", () => {
  it("sets the museum's own note apart from the step, and keeps the step's words and punctuation", () => {
    expect(splitNotes("war recuperation, SNK, 15 April 1946 (inv. no. NK 2317);{See Munich Central Collecting Point, no. 3031.}"))
      .toEqual({ step: "war recuperation, SNK, 15 April 1946 (inv. no. NK 2317);", notes: ["See Munich Central Collecting Point, no. 3031."] });
  });
  it("leaves a step with no note as it is, the museum's own mark for an unknown step too", () => {
    expect(splitNotes("…;")).toEqual({ step: "…;", notes: [] });
    expect(splitNotes("transferred to the museum, 1960")).toEqual({ step: "transferred to the museum, 1960", notes: [] });
  });
  it("drops the marks around a title in a note and keeps its words", () => {
    expect(splitNotes("x;{A. Venema, _Kunsthandel in Nederland 1940-1945_, Amsterdam 1986, p. 587.}").notes).toEqual(["A. Venema, Kunsthandel in Nederland 1940-1945, Amsterdam 1986, p. 587."]);
  });
});

describe("a citation to copy", () => {
  it("gives the title, the holder's reference, the holder and the address, each once", () => {
    expect(citeText({ title: "Roman Landscape", artist: null, source: "National Archives (United States), microfilm publication M1946, roll 171, Munich accession cards", identifier: "Card 3031/Aussee 2146, National Archives identifier 167397448", uri: "https://catalog.archives.gov/id/167397448", text_of: null }))
      .toBe("Roman Landscape. Card 3031/Aussee 2146, National Archives identifier 167397448. National Archives (United States), microfilm publication M1946, roll 171, Munich accession cards. https://catalog.archives.gov/id/167397448");
  });
  it("names the artist first where the record names one, and ends with a full stop where there is no address", () => {
    expect(citeText({ title: "Roman Landscape with Ruins", artist: "Pieter Anthonisz van Groenewegen", source: "Rijksmuseum", identifier: "accession number SK-A-3965", uri: null, text_of: null }))
      .toBe("Pieter Anthonisz van Groenewegen, Roman Landscape with Ruins. accession number SK-A-3965. Rijksmuseum.");
  });
});

describe("what a file opens in Compare", () => {
  it("opens its own records first, then the others that state its numbers, each once", () => {
    expect(compareIds(file({ records: [record("notice:1", "French notice"), record("card:1", "Munich accession card")], others: ["wikidata:Q1", "card:1"] }))).toEqual(["card:1", "notice:1", "wikidata:Q1"]);
  });
  it("opens at most six", () => {
    expect(compareIds(file({ others: ["a", "b", "c", "d", "e", "f", "g"] }))).toHaveLength(6);
  });
});

describe("the places a file's records name", () => {
  it("gives each place with the record's own words and its date as written", () => {
    expect(placeLines([stop({})])).toEqual([{ n: 1, id: "aussee", name: "Alt Aussee", kind: "depot", words: "Depot: Aussee", field: "Depot", date: "By 8.7.45", record: "card:1", paper: "" }]);
  });
  it("gives no date where the record's words hold none, and never makes one up", () => {
    expect(placeLines([stop({ date: null })])[0].date).toBe("");
  });
  it("names a place the map does not know by the record's own word for it", () => {
    expect(placeLines([stop({ place: null, written: "Führermuseum" })])[0]).toMatchObject({ id: null, name: "Führermuseum" });
  });
  it("leaves out a step that no record's words stand behind", () => {
    expect(placeLines([{ ...stop({}), rows: [] }])).toEqual([]);
  });
  it("leaves out a step that names no place, and numbers the places that are left in order", () => {
    const none = { ...stop({ place: null }) }; none.rows[0].written = null;
    expect(placeLines([none, stop({ n: 7 }), none, stop({ n: 9 })]).map(p => [p.n, p.name])).toEqual([[1, "Alt Aussee"], [2, "Alt Aussee"]]);
  });
});

describe("the names of what identifies an object", () => {
  it("uses a catalogue's words, and keeps the service's own name for anything new", () => {
    expect(identLabel({ key: "material", label: "Kind or material" })).toBe("Object type / medium");
    expect(identLabel({ key: "catalogue", label: "Name in the catalogue" })).toBe("Catalogue name");
    expect(identLabel({ key: "weight", label: "Weight" })).toBe("Weight");
  });
});

describe("the links at the top of a file", () => {
  it("lists only the parts the file has, with how many", () => {
    expect(sections(file({ numbers: 2, others: ["a"], stops: [stop({})] })).map(s => [s.id, s.count])).toEqual([["numbers", 2], ["others", 1], ["record-0", undefined], ["places", 1], ["cite", undefined]]);
    expect(sections(file({ numbers: 1, others: ["a"], stops: [stop({})] })).map(s => s.label)).toEqual(["Identifiers", "Related", "Munich accession card", "Locations", "Citation"]);
    expect(sections(file()).map(s => s.id)).toEqual(["record-0", "cite"]);
  });
});

describe("structured museum provenance timeline", () => {
  it("splits top-level semicolons while preserving semicolons inside brackets and extracts citations", () => {
    const steps = parseProvenanceTimeline([
      "Gustave Claudon (lent to Paris 1875); sold to Goupil & Cie, Paris, July 3, 1899 [Goupil stockbook 26031; Getty Research Institute]; sold to Alexander Young, London, 1906.",
    ]);
    expect(steps).toHaveLength(3);
    expect(steps[0]).toMatchObject({ n: 1, yearLabel: "1875", wartime: false });
    expect(steps[1]).toMatchObject({ n: 2, yearLabel: "1899", notes: ["Goupil stockbook 26031; Getty Research Institute"] });
    expect(steps[2]).toMatchObject({ n: 3, yearLabel: "1906" });
  });

  it("flags 1933–1945 activity and marks undocumented intervals crossing 1933–1945", () => {
    const steps = parseProvenanceTimeline([
      "Private collection, Berlin, 1924; acquired by Museum, 1952.",
    ]);
    expect(steps).toHaveLength(2);
    expect(steps[1].gapBefore).toEqual({ from: 1924, to: 1952 });

    const war = parseProvenanceTimeline(["Sold via Karl Haberstock, Berlin, 1941."]);
    expect(war[0].wartime).toBe(true);
  });

  it("deduplicates repeated place stops with identical place, date, and wording", () => {
    const raw = placeLines([stop({ date: "1899", words: "Goupil, Paris" }), stop({ date: "1899", words: "Goupil, Paris" }), stop({ date: "1906", words: "London" })]);
    const clean = dedupePlaceLines(raw);
    expect(clean).toHaveLength(2);
    expect(clean.map(c => c.n)).toEqual([1, 2]);
  });
});
