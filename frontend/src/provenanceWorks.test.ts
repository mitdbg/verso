// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { csvHref, DIFFERS_LABELS, HOW_WORDS, groupHeadings, holderOption, listCount, lotNumber, nearPlaces, ruleYears, differsChoice, differsKeys, fitGoal, kindNoun, markedPlaces, recordsLine, recordUrl, sourceOptions, sourceWord, withFind, workUrl, works, type WorksQuery } from "./provenanceWorks";
import { parseProvRoute, provGo, provUrl, EMPTY_PROV } from "./provenanceRoute";
import { listNoun, searchLine } from "./ProvenanceViews";

const NONE: WorksQuery = { q: "", from: "", to: "", how: "", src: "", kind: "", place: "", held: "", differ: "" };
const filterParams = (url: string) => {
  const p = new URLSearchParams(url.split("?")[1]);
  for (const k of ["sort", "desc", "offset", "limit", "table"]) p.delete(k);
  p.sort();
  return p.toString();
};

afterEach(() => vi.unstubAllGlobals());

describe("one count for a list of works", () => {
  it("asks for the count above the filters with the list's own box, as the list, its pager and its CSV do", async () => {
    const asked: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string) => { asked.push(url); return new Response(JSON.stringify({ works: { total: 51, items: [] } }), { status: 200 }); }));
    const page: WorksQuery = { ...NONE, differ: "1" };
    // The count above the filters: the page's query narrowed by the box (ProvenanceAtlas's map query).
    await works.filter(withFind(page, "Goudstikker"), { sort: "title", desc: false, offset: 0, limit: 1 });
    // The list's page of rows (WorkList): the same query, with its own sort and page.
    await works.filter(withFind(page, "Goudstikker"), { sort: "rank", desc: false, offset: 25, limit: 25 });
    expect(asked).toHaveLength(2);
    expect(filterParams(asked[0])).toBe(filterParams(asked[1]));
    expect(new URLSearchParams(asked[0].split("?")[1]).get("q")).toBe("Goudstikker");
    expect(filterParams(csvHref(withFind(page, "Goudstikker"), "works", "title", false))).toBe(filterParams(asked[0]));
  });

  it("adds the box's words to a search's own words, and leaves a query without them as it is", () => {
    const search: WorksQuery = { ...NONE, q: "1234", kind: "depot" };
    expect(withFind(search, "Linz").q).toBe("1234 Linz");
    expect(withFind(search, "")).toBe(search);
  });
});

describe("what a list's map frames and draws", () => {
  it("frames nothing for the unfiltered whole, and a new goal for each change of filters, search or box", () => {
    expect(fitGoal(NONE)).toBe("");
    const depot = fitGoal({ ...NONE, q: "1234", kind: "depot" });
    expect(depot).not.toBe("");
    expect(fitGoal({ ...NONE, q: "1234" })).not.toBe(depot);
    expect(fitGoal(withFind({ ...NONE, q: "1234", kind: "depot" }, "Linz"))).not.toBe(depot);
    expect(fitGoal({ ...NONE, q: "1234", kind: "depot" })).toBe(depot);
  });

  it("draws only the named place when one is chosen", () => {
    const places = [{ id: "p:munich", works: 9 }, { id: "p:linz", works: 3 }, { id: "p:alt", works: 1 }];
    expect(markedPlaces(places, "p:linz")).toEqual([{ id: "p:linz", works: 3 }]);
    expect(markedPlaces(places, "")).toBe(places);
    expect(markedPlaces(null, "p:linz")).toBeNull();
  });
});

describe("where two records differ", () => {
  it("travels to the service as one kind, an old link's any difference, or nothing", async () => {
    const asked: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string) => { asked.push(url); return new Response(JSON.stringify({ works: { total: 0, items: [] } }), { status: 200 }); }));
    await works.filter({ ...NONE, differs: "number-size" }, { sort: "title", desc: false, offset: 0, limit: 1 });
    await works.filter({ ...NONE, differ: "1" }, { sort: "title", desc: false, offset: 0, limit: 1 });
    const kind = new URLSearchParams(asked[0].split("?")[1]), any = new URLSearchParams(asked[1].split("?")[1]);
    expect([kind.get("differs"), kind.get("differ")]).toEqual(["number-size", null]);
    expect([any.get("differs"), any.get("differ")]).toEqual([null, "true"]);
    expect(new URLSearchParams(csvHref({ ...NONE, differs: "number-size" }, "works", "title", false).split("?")[1]).get("differs")).toBe("number-size");
    expect(fitGoal({ ...NONE, differs: "number-size" })).not.toBe(fitGoal({ ...NONE, differs: "number-artist" }));
  });

  it("keeps the chosen kind in the address, and a change of kind returns the list to its first page", () => {
    const url = provUrl({ ...EMPTY_PROV, view: "works", differs: "number-size" });
    expect(url).toBe("/provenance/works?differs=number-size");
    const back = parseProvRoute("/provenance/works", url.split("?")[1]);
    expect([back.view, back.differs, back.differ]).toEqual(["works", "number-size", ""]);
    expect(parseProvRoute("/provenance/works", "differs=<b>").differs).toBe("");
    expect(provGo({ ...back, page: "3" }, differsKeys("number-artist"))).toMatchObject({ differs: "number-artist", differ: "", page: "" });
  });

  it("maps each choice to its pair of route keys, and back", () => {
    expect(differsKeys("")).toEqual({ differ: "", differs: "" });
    expect(differsKeys("any")).toEqual({ differ: "1", differs: "" });
    expect(differsKeys("number-size")).toEqual({ differ: "", differs: "number-size" });
    for (const choice of ["", "any", ...Object.keys(DIFFERS_LABELS)]) expect(differsChoice(differsKeys(choice))).toBe(choice);
    expect(differsChoice({ differ: "1", differs: "number-size" })).toBe("number-size");      // a kind chosen is that kind
  });

  it("names six kinds in plain words, never a check's key", () => {
    expect(Object.keys(DIFFERS_LABELS).sort()).toEqual(["ledger-dates", "ledger-price", "mnr-number-agrees", "number-artist", "number-object-kind", "number-size"]);
    for (const label of Object.values(DIFFERS_LABELS)) expect(label).toMatch(/^On the [a-zA-Z' ]+$/);
  });
});

describe("the search page says its count once", () => {
  it("in one sentence with the places", () => {
    expect(searchLine({ works_only: 44, place_count: 22, no_place: 3 })).toBe("44 works match. The works are at 22 places; 3 of them have no place.");
    expect(searchLine({ works_only: 1, place_count: 1, no_place: 0 })).toBe("1 work matches. The work is at 1 place.");
  });
  it("splits the pager's number by kind, in parts that add up to it", () => {
    const sources = [{ kind: "sale_lot", label: "Auction lot, 1930 to 1945", work: false }];
    // q=Wendland: 39 works and 158 lots, 197 rows in the pager and the file.
    expect(searchLine({ works_only: 39, place_count: 12, no_place: 158, loose_records: 158, records_by_kind: { sale_lot: 158 } }, sources)).toBe("39 works and 158 auction lots match. The works are at 12 places.");
    expect(searchLine({ works_only: 0, place_count: 0, no_place: 2, loose_records: 2, records_by_kind: { sale_lot: 2 } }, sources)).toBe("2 auction lots match. None of them is a work.");
    expect(listCount(173644, ["3 records not joined to a work"])).toBe("173,644 works and 3 records not joined to a work");
    expect(listCount(173644, [])).toBe("173,644 works");
  });
});

describe("kinds of record the site was not written for", () => {
  const sources = [
    { kind: "card", label: "National Archives card", work: true }, { kind: "sale", label: "Auction sale, 1930 to 1945", work: false },
    { kind: "sale_lot", label: "Auction lot, 1930 to 1945", work: false }, { kind: "ruling", label: "Restitution panel ruling", work: false },
  ];
  it("builds the source select from the config's sources, a kind no code names included, and from the six known kinds before the config loads", () => {
    expect(sourceOptions(sources)).toEqual([["card", "National Archives card"], ["sale", "Auction sale, 1930 to 1945"], ["sale_lot", "Auction lot, 1930 to 1945"], ["ruling", "Restitution panel ruling"]]);
    expect(sourceOptions(null).map(([k]) => k)).toEqual(["card", "museum", "notice", "wikidata", "ledger", "photo"]);
    expect(sourceWord("ruling", sources)).toBe("Restitution panel ruling");
  });
  it("says the records on no work by kind, and keeps the old words for a card no other record joins", () => {
    expect(recordsLine({ card: 3, sale: 1, sale_lot: 295166, ruling: 2 }, 295172, sources)).toEqual(["1 auction sale", "295,166 auction lots", "2 restitution panel rulings", "3 records not joined to a work"]);
    expect(recordsLine(undefined, 1, sources)).toEqual(["1 record not joined to a work"]);
    expect(kindNoun("ERR card")).toBe("ERR card");
    expect(listNoun({ src: "sale_lot", sale: "" }, sources)).toEqual(["auction lot", "auction lots"]);
    expect(listNoun({ src: "", sale: "sale:D-51" }, sources)).toEqual(["auction lot", "auction lots"]);
    expect(listNoun({ src: "card,sale", sale: "" }, sources)).toEqual(["work", "works"]);
  });
  it("encodes a record id with brackets and colons in every address that names it", async () => {
    const id = "sale_lot:D-2005:0743[a]";
    expect(recordUrl(id)).toBe("/provenance/record/sale_lot%3AD-2005%3A0743%5Ba%5D");
    expect(workUrl(id)).toBe("/provenance/work/sale_lot%3AD-2005%3A0743%5Ba%5D");
    const page = provUrl({ ...EMPTY_PROV, view: "record", id });
    expect(page).toBe("/provenance/record/sale_lot:D-2005:0743%5Ba%5D");
    expect(parseProvRoute(page, "").id).toBe(id);
    const asked: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string) => { asked.push(url); return new Response("{}", { status: 200 }); }));
    await works.record(id);
    await works.work(id);
    expect(asked.map(u => u.split("?")[0])).toEqual(["/api/atlas/provenance/records/sale_lot%3AD-2005%3A0743%5Ba%5D", "/api/atlas/provenance/works/work/sale_lot%3AD-2005%3A0743%5Ba%5D"]);
  });
  it("keeps the lots of one sale in the address and asks the service for them", () => {
    const url = provUrl({ ...EMPTY_PROV, view: "works", sale: "sale:D-51" });
    expect(parseProvRoute("/provenance/works", url.split("?")[1]).sale).toBe("sale:D-51");
    expect(new URLSearchParams(csvHref({ ...NONE, sale: "sale:D-51" }, "works", "title", false).split("?")[1]).get("sale")).toBe("sale:D-51");
  });
});

describe("a search for a number puts exact statements first, under their own heading", () => {
  it("opens each part of the page with its heading and count", () => {
    const items = [{ id: "a", exact: true }, { id: "b", exact: true }, { id: "c", exact: false }, { id: "d", exact: false }];
    expect(groupHeadings(items, 2, 11).map(i => i.heading)).toEqual(["States this number exactly (2)", undefined, "Contains these digits or words (9)", undefined]);
    // A page that starts inside the second part opens with its heading again; a search with no exact statement has none.
    expect(groupHeadings([{ id: "e", exact: false }], 2, 11)[0].heading).toBe("Contains these digits or words (9)");
    expect(groupHeadings(items, 0, 4).every(i => !("heading" in i))).toBe(true);
  });
});

describe("the held now box names a holder, and a town as a town", () => {
  it("offers the name, then the count", () => {
    expect(holderOption({ name: "National Gallery of Art, Washington", works: 2221 })).toBe("National Gallery of Art, Washington · 2,221");
    expect(holderOption({ name: "Blois", works: 7, town: true })).toBe("Blois (town named as the holder’s place) · 7");
  });
});

describe("an auction lot's number", () => {
  it("is read from its id, never invented", () => {
    expect(lotNumber("sale_lot:D-404:0288")).toBe("288");
    expect(lotNumber("sale_lot:D-51:0002[a]")).toBe("2[a]");
    expect(lotNumber("sale_lot:D-51:0000")).toBe("0");
    expect(lotNumber("card:167413807")).toBeNull();
  });
});

describe("a place's Came from and Went to lists", () => {
  it("show five, and all of them once opened", () => {
    const rows = ["own", "a", "b", "c", "d", "e", "f", "g"].map(id => ({ id }));
    expect(nearPlaces(rows, "own", false)).toEqual({ shown: rows.slice(1, 6), all: 7 });
    expect(nearPlaces(rows, "own", true)).toEqual({ shown: rows.slice(1), all: 0 });
    expect(nearPlaces(rows.slice(0, 4), "own", false)).toEqual({ shown: rows.slice(1, 4), all: 0 });
  });
});

describe("a year filter says when the year rule, not the record, puts a row in the years", () => {
  it("quotes the record's date and gives the rule's years", () => {
    expect(ruleYears({ record: "card:167413807", place: "Schloss Kogl", date_words: "By 9.7.45", rule: "by", rule_from: 1939 }))
      .toBe("The card dates only its arrival at the collecting point (9.7.45). It is counted at Schloss Kogl in these years by rule: at some time from 1939 until then.");
    expect(ruleYears({ record: "card:1", place: "Munich Central Collecting Point", date_words: null, rule: "place", rule_from: 1945, rule_to: 1951 }))
      .toBe("No date on this card. Counted in these years because Munich Central Collecting Point worked 1945 to 1951.");
    expect(ruleYears({ record: "notice:MNR00001", place: "Paris", date_words: "1942", rule: null })).toBeNull();
  });
});

describe("a kind of record in the plural", () => {
  it("puts the ending on the word before a bracket", async () => {
    const { kindPlural, kindCount } = await import("./provenanceWorks");
    expect(kindPlural("dealer stock book entry (Goupil)")).toBe("dealer stock book entries (Goupil)");
    expect(kindPlural("museum record (open data)")).toBe("museum records (open data)");
    expect(kindPlural("ERR card")).toBe("ERR cards");
    expect(kindPlural("auction sales")).toBe("auction sales");
    expect(kindCount(148, "Dealer stock book entry (Goupil)")).toBe("148 dealer stock book entries (Goupil)");
    expect(kindCount(1, "Wikidata registry number")).toBe("1 Wikidata registry number");
  });
});

describe("the records no work joins", () => {
  it("are one filter in the address, the service's query, the map's goal and the list's noun", () => {
    const url = provUrl({ ...EMPTY_PROV, view: "works", loose: "1" });
    expect(url).toBe("/provenance/works?loose=1");
    expect(parseProvRoute("/provenance/works", "loose=1").loose).toBe("1");
    expect(parseProvRoute("/provenance/works", "loose=yes").loose).toBe("");
    expect(new URLSearchParams(csvHref({ ...NONE, loose: "1" }, "works", "title", false).split("?")[1]).get("loose")).toBe("true");
    expect(fitGoal({ ...NONE, loose: "1" })).not.toBe(fitGoal(NONE));
    expect(listNoun({ src: "", sale: "", loose: "1" })).toEqual(["record", "records"]);
  });
});

describe("a dated step the years leave out", () => {
  it("says only what the tool did, never why", () => {
    expect(HOW_WORDS.overtaken).toBe("Dated here, counted at another place or at none in those years");
    expect(HOW_WORDS.overtaken).not.toMatch(/within one year|next place|came and left/);
  });
});
