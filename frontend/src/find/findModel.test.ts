import { describe, expect, it } from "vitest";
import type { FilterAnswer, FilterWork } from "../provenanceWorks";
import { changed, countDetail, countLine, EMPTY_FIND, exactLine, filtersOn, filtersSet, findQuery, findUrl, headline, isFindPath, kindTabs, marked, nameOf, parseFind, recordsOf, refWord, sortOf, whyOf } from "./findModel";

const work = (over: Partial<FilterWork> = {}): FilterWork => ({ id: "card:1", title: "A landscape", artist: null, catalogue_name: null, picture: null, first: null, last: null, held_now: false, place: null, place_id: null, source: ["National Archives card"], records: ["card:1"], ...over });
const answer = (over: Partial<FilterAnswer> = {}): FilterAnswer => ({ now: 2026, first_year: 1526, located: 0, no_place: 0, no_year: 0, overtaken: 0, works_only: 39, loose_records: 166, records_by_kind: { sale_lot: 157, museum_open: 8, wikidata: 1 },
  places: [], place_count: 0, selected: null, facets: { how: {}, source: { card: 16, notice: 18, sale_lot: 157, ledger: 0 }, kind: {} }, holders: [], works: { total: 205, offset: 0, limit: 100, items: [] }, ...over });

describe("the address of Find", () => {
  it("is one path under Art provenance", () => {
    expect(isFindPath("/provenance/find")).toBe(true);
    expect(isFindPath("/provenance/find/")).toBe(true);
    expect(isFindPath("/provenance/findings")).toBe(false);
    expect(isFindPath("/provenance/works")).toBe(false);
  });
  it("writes every filter and reads it back the same", () => {
    const s = { ...EMPTY_FIND, q: "3031", src: "card", held: "louvre", kind: "depot", from: "1940", to: "1959", differs: "number-artist", pic: "1", sort: "artist" as const, desc: true, page: 3 };
    expect(parseFind(findUrl(s).split("?")[1])).toEqual(s);
  });
  it("leaves a plain address for no question", () => {
    expect(findUrl(EMPTY_FIND)).toBe("/provenance/find");
  });
  it("lets a named place replace a kind of place", () => {
    expect(parseFind("kind=depot&at=aussee")).toMatchObject({ kind: "", at: "aussee" });
    expect(findUrl({ ...EMPTY_FIND, kind: "depot", at: "aussee" })).toBe("/provenance/find?at=aussee");
  });
  it("drops what it cannot read: a year that is not four digits, an unknown column, an unknown difference", () => {
    expect(parseFind("from=19&to=20000&sort=price&differs=nonsense&page=0")).toEqual(EMPTY_FIND);
  });
  it("starts at the first page when the question changes, and keeps the question when the page moves", () => {
    const s = { ...EMPTY_FIND, q: "3031", page: 4 };
    expect(changed(s, { held: "louvre" }).page).toBe(1);
    expect(changed(s, { page: 5 })).toMatchObject({ q: "3031", page: 5 });
  });
});

describe("what Find asks the service", () => {
  it("sends the same query shape as the other lists of works", () => {
    expect(findQuery({ ...EMPTY_FIND, q: "Wendland", held: "louvre", kind: "depot", from: "1940", to: "1959" }))
      .toEqual({ q: "Wendland", from: "1940", to: "1959", how: "", src: "", kind: "depot", place: "", held: "louvre", differ: "", differs: "", pic: "" });
  });
  it("asks for a difference of any kind, or of one kind", () => {
    expect(findQuery({ ...EMPTY_FIND, differs: "any" })).toMatchObject({ differ: "1", differs: "" });
    expect(findQuery({ ...EMPTY_FIND, differs: "number-size" })).toMatchObject({ differ: "", differs: "number-size" });
  });
  it("orders a search by the service's own rank and a plain list by title, unless the reader chose a column", () => {
    expect(sortOf({ ...EMPTY_FIND, q: "3031" })).toBe("rank");
    expect(sortOf(EMPTY_FIND)).toBe("title");
    expect(sortOf({ ...EMPTY_FIND, q: "3031", sort: "place" })).toBe("place");
  });
  it("knows a filter from a search", () => {
    expect(filtersOn({ ...EMPTY_FIND, q: "3031" })).toBe(false);
    expect(filtersOn({ ...EMPTY_FIND, held: "louvre" })).toBe(true);
    expect(filtersOn({ ...EMPTY_FIND, pic: "1" })).toBe(true);
    expect(filtersSet({ ...EMPTY_FIND, q: "3031", src: "card" })).toBe(0);
    expect(filtersSet({ ...EMPTY_FIND, held: "louvre", from: "1933", to: "1945", pic: "1" })).toBe(3);
    expect(findQuery({ ...EMPTY_FIND, pic: "1" }).pic).toBe("1");
  });
});

describe("the count above the table", () => {
  it("says the works and the other records, which add up to the pager", () => {
    expect(countLine(answer())).toBe("39 works · 166 other records");
    expect(39 + 166).toBe(answer().works.total);
    expect(countLine(answer({ works_only: 1, loose_records: 0 }))).toBe("1 work");
    expect(countLine(answer({ works_only: 0, loose_records: 1 }))).toBe("0 works · 1 other record");
  });
  it("can say the other records by kind, in full", () => {
    expect(countDetail(answer(), [{ kind: "sale_lot", label: "Auction lot, 1930 to 1945", work: false, records: 0, works: 0, works_placed: 0, first: null, last: null, institutions: [], rights: [], link: null }]))
      .toContain("157 auction lots");
  });
  it("says how many entries state a searched number exactly, and how many only contain it", () => {
    expect(exactLine(answer({ exact: 3, works: { total: 46, offset: 0, limit: 100, items: [] } }))).toBe("3 exact · 43 in text");
    expect(exactLine(answer({ exact: 1, works: { total: 1, offset: 0, limit: 100, items: [] } }))).toBe("1 exact");
    expect(exactLine(answer())).toBe("");
  });
  it("offers a tab for each kind of record the entries have, most first, and none for a kind with no entry", () => {
    expect(kindTabs(answer(), undefined).map(t => [t.kind, t.count])).toEqual([["sale_lot", 157], ["notice", 18], ["card", 16]]);
    expect(kindTabs(null, undefined)).toEqual([]);
  });
  it("keeps the tabs in the holding's order whatever is searched, and keeps the tab in use", () => {
    const src = (kind: string, records: number) => ({ kind, label: kind, records, works: 0, works_placed: 0, first: null, last: null, institutions: [], rights: [], link: null });
    const sources = [src("notice", 1224), src("card", 102496), src("sale_lot", 264864), src("ledger", 494)];
    expect(kindTabs(answer(), sources).map(t => t.kind)).toEqual(["sale_lot", "card", "notice"]);
    expect(kindTabs(answer({ facets: { how: {}, source: { card: 2, notice: 900 }, kind: {} } }), sources).map(t => t.kind)).toEqual(["card", "notice"]);
    expect(kindTabs(answer(), sources, "ledger").map(t => [t.kind, t.count])).toEqual([["sale_lot", 157], ["card", 16], ["notice", 18], ["ledger", 0]]);
  });
});

describe("a row's words", () => {
  it("gives a search's match in the record's own words, with the matched words marked", () => {
    const why = whyOf(work({ matched: { record: "card:1", where: "Machine reading of the card", kind_label: "National Archives card", snippet: "no. \u00023031\u0003." } }));
    expect(why).toEqual({ label: "Transcription", words: "no. \u00023031\u0003.", note: "" });
    // A work read from several records says which record holds the words.
    expect(whyOf(work({ records: ["card:1", "notice:2"], matched: { record: "notice:2", where: "Historique", kind_label: "French notice", snippet: "x" } }))?.label).toBe("French notice · Historique");
    expect(marked(why!.words)).toEqual([{ text: "no. ", hit: false }, { text: "3031", hit: true }, { text: ".", hit: false }]);
  });
  it("marks nothing in words with no match, and survives a mark that never closes", () => {
    expect(marked("Depot: Aussee")).toEqual([{ text: "Depot: Aussee", hit: false }]);
    expect(marked("a \u0002b")).toEqual([{ text: "a ", hit: false }, { text: "b", hit: true }]);
  });
  it("gives a place filter's reason as the place, the record's words and its date as written", () => {
    expect(whyOf(work({ placed: { place_id: "aussee", place: "Alt Aussee", record: "card:1", field: "Depot", layer: "depot", words: "Depot: Aussee", date_words: "By 8.7.45", undated: false } })))
      .toEqual({ label: "Alt Aussee", words: "Depot: Aussee", note: "By 8.7.45" });
  });
  it("says so when the record that places a work gives no date", () => {
    expect(whyOf(work({ placed: { place_id: "aussee", place: "Alt Aussee", record: "n:1", field: "Historique", layer: "depot", words: "mis à l'abri à Alt Aussee", date_words: null, undated: true } }))?.note).toBe("Undated");
  });
  it("gives a checked difference in the finding's own sentence", () => {
    expect(whyOf(work({ differs: [{ check: "number-artist", text: "Wikidata names Groenewegen." }], differs_more: 2 }))).toEqual({ label: "Discrepancy", words: "Wikidata names Groenewegen.", note: "+2 more" });
  });
  it("names a number’s kind shortly, and never asks the service to rank a list with no search", () => {
    expect(refWord("Munich number")).toBe("Munich");
    expect(refWord("Depot number")).toBe("Depot");
    expect(parseFind("sort=rank").sort).toBe("");
    expect(parseFind("q=3031&sort=rank").sort).toBe("rank");
  });
  it("gives no reason where no filter asks for one", () => {
    expect(whyOf(work())).toBeNull();
  });
  it("never calls the archive's catalogue name the artist", () => {
    expect(nameOf(work({ artist: "Jan Both" }))).toEqual({ name: "Jan Both", note: "" });
    expect(nameOf(work({ catalogue_name: "Breenberg, Bartolomaus" }))).toEqual({ name: "Breenberg, Bartolomaus", note: "catalogue name" });
    expect(nameOf(work())).toEqual({ name: "", note: "" });
  });
  it("names the kinds of record read together for a work, and the one kind of a record that belongs to no work", () => {
    expect(recordsOf(work({ source: ["National Archives card", "French notice"] }))).toBe("National Archives card · French notice");
    expect(recordsOf(work({ work: false, kind_label: "Auction lot, 1930 to 1945", source: [] }))).toBe("Auction lot, 1930 to 1945");
  });
});

describe("a match the row already shows", () => {
  const row = (over: Partial<FilterWork>) => ({ id: "museum:x:1", title: "Titus", artist: "Rembrandt", records: ["museum:x:1"], source: [], ...over } as FilterWork);
  it("names the field and does not repeat the title or the artist of a row of one record", () => {
    expect(whyOf(row({ matched: { record: "museum:x:1", where: "Title", kind_label: "Museum", snippet: "\u0002Titus\u0003" } }))).toEqual({ label: "Title", words: "", note: "" });
    expect(whyOf(row({ matched: { record: "museum:x:1", where: "Auteur / exécutant", kind_label: "Museum", snippet: "\u0002Rembrandt\u0003" } }))?.words).toBe("");
    expect(whyOf(row({ artist: null, catalogue_name: "Rembrandt, van Rijn", matched: { record: "museum:x:1", where: "Name", kind_label: "Museum", snippet: "\u0002rembrandt\u0003" } } as Partial<FilterWork>))?.words).toBe("");
  });
  it("keeps the words when they are from another part of the record, or from one record of several", () => {
    expect(whyOf(row({ matched: { record: "museum:x:1", where: "Ownership history", kind_label: "Museum", snippet: "to \u0002Rembrandt\u0003" } }))?.words).toBe("to \u0002Rembrandt\u0003");
    expect(whyOf(row({ records: ["museum:x:1", "card:2"], matched: { record: "card:2", where: "Title", kind_label: "National Archives card", snippet: "\u0002Titus\u0003" } }))?.words).toBe("\u0002Titus\u0003");
  });
});

describe("the line under Records", () => {
  const page = (total: number) => ({ total, offset: 0, limit: 100, items: [] });
  it("counts a list of works as works and a mixed list as results, and names the words searched", () => {
    expect(headline(answer({ works_only: 660, loose_records: 0, works: page(660) }), "")).toBe("660 works");
    expect(headline(answer({ works_only: 660, loose_records: 0, works: page(660) }), "rembrandt")).toBe("660 works for “rembrandt”");
    expect(headline(answer({ works_only: 660, loose_records: 821, works: page(1481) }), "rembrandt")).toBe("1,481 results for “rembrandt” · 660 works · 821 other records");
    expect(headline(answer({ works_only: 1, loose_records: 0, works: page(1) }), "")).toBe("1 work");
  });
});

describe("clearing the words searched", () => {
  it("drops the order that only a search has", () => {
    const s = { ...EMPTY_FIND, q: "rembrandt", sort: "rank" as const };
    expect(changed(s, { q: "" })).toMatchObject({ q: "", sort: "", desc: false });
    expect(changed(s, { q: "vermeer" })).toMatchObject({ q: "vermeer", sort: "", desc: false });
    expect(changed({ ...s, sort: "artist" as const, desc: true }, { held: "louvre" })).toMatchObject({ sort: "artist", desc: true });
  });
  it("lists new words best match first, whatever order the list before them was in", () => {
    expect(changed({ ...EMPTY_FIND, desc: true }, { q: "rembrandt" })).toMatchObject({ q: "rembrandt", sort: "", desc: false });
    expect(changed({ ...EMPTY_FIND, q: "a", sort: "artist" as const, desc: true }, { q: "vermeer" })).toMatchObject({ sort: "", desc: false });
    expect(changed({ ...EMPTY_FIND, q: "rembrandt", sort: "rank" as const }, { desc: true })).toMatchObject({ sort: "rank", desc: false });
  });
});
