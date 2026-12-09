// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from "vitest";
import type { CompareHead, CompareRow, RecordCheck } from "../api";
import { checkedFindings, compareProblem, compareUrl, diffCellTokens, imageSrc, isComparePath, parseCompare, readSelection, shownRows, tally, tallyWords, toggled, toneOf, writeSelection, isCatalogueName } from "./compareModel";

const row = (key: string, state: CompareRow["state"]): CompareRow => ({ key, label: key, cells: [["a"], ["b"]], state, state_words: "", groups: [null, null] });
const check = (over: Partial<RecordCheck>): RecordCheck => ({ check: "number-artist", name: "Artist", outcome: "finding", reason: "not found", finding: "f1", on: null, ...over });

describe("the address of Compare", () => {
  it("is one path under Art provenance", () => {
    expect(isComparePath("/provenance/compare")).toBe(true);
    expect(isComparePath("/provenance/compare/")).toBe(true);
    expect(isComparePath("/provenance/find")).toBe(false);
  });
  it("writes the records, the view and the choice of differences, and reads them back the same", () => {
    const s = { ids: ["card:167397448", "museum:rijks:20027972", "wikidata:Q17335680"], view: "images" as const, differ: true };
    expect(compareUrl(s)).toBe("/provenance/compare?ids=card:167397448,museum:rijks:20027972,wikidata:Q17335680&view=images&differ=1");
    expect(parseCompare(compareUrl(s).split("?")[1])).toEqual(s);
  });
  it("keeps each record once and at most six of them", () => {
    expect(parseCompare("ids=a,b,a,,c").ids).toEqual(["a", "b", "c"]);
    expect(parseCompare("ids=1,2,3,4,5,6,7,8").ids).toHaveLength(6);
    expect(parseCompare("").ids).toEqual([]);
  });
});

describe("what a row's verdict is called", () => {
  it("calls the same words Agree, a near size Close, one record's word alone One record, and everything else Differ", () => {
    expect(toneOf("same")).toBe("agree");
    expect(toneOf("close")).toBe("close");
    expect(toneOf("one")).toBe("one");
    expect(["differs", "far"].map(s => toneOf(s as CompareRow["state"]))).toEqual(["differ", "differ"]);
    // Records that share part of a value neither agree nor differ.
    expect(toneOf("overlap")).toBe("close");
    expect(isCatalogueName("artist", "card:1")).toBe(true);
    expect(isCatalogueName("artist", "wikidata:Q1")).toBe(false);
    expect(isCatalogueName("title", "card:1")).toBe(false);
  });
  it("counts the rows of each kind and says only the kinds there are", () => {
    const rows = [row("munich", "same"), row("size", "close"), row("artist", "differs"), row("title", "differs"), row("date", "one")];
    expect(tally(rows)).toEqual({ agree: 1, close: 1, differ: 2, one: 1 });
    expect(tallyWords(tally(rows)).map(t => t.words)).toEqual(["1 same", "1 close", "2 differ", "1 single source"]);
    expect(tallyWords(tally([row("munich", "same")]))).toEqual([{ tone: "agree", words: "1 same" }]);
  });
  it("with differences only, keeps the rows that differ or come close and drops the rest", () => {
    const rows = [row("munich", "same"), row("size", "close"), row("artist", "differs"), row("date", "one")];
    expect(shownRows(rows, true).map(r => r.key)).toEqual(["size", "artist"]);
    expect(shownRows(rows, false)).toHaveLength(4);
  });
});

describe("a record's checked findings", () => {
  it("shows a finding of a check that says two records differ", () => {
    expect(checkedFindings({ checks: [check({})] } as Pick<CompareHead, "checks">)).toHaveLength(1);
  });
  it("leaves out a pass, a check that could not run, and any check that is not about two records differing", () => {
    const checks = [check({ outcome: "pass" }), check({ outcome: "could_not_check" }), check({ check: "war-gap", name: "Ownership history across 1933 to 1945" }), check({ check: "dealer-named", name: "Named on a list" })];
    expect(checkedFindings({ checks } as Pick<CompareHead, "checks">)).toEqual([]);
  });
});

describe("images and the records picked", () => {
  it("reads an image from the export by its file, or from the holder by its address", () => {
    expect(imageSrc({ file: "abc def.jpg", rights: "", source: "", caption: "" })).toBe("/api/atlas/provenance/images/abc%20def.jpg");
    expect(imageSrc({ url: "https://catalog.archives.gov/x.jpg", rights: "", source: "", caption: "" })).toBe("https://catalog.archives.gov/x.jpg");
  });
  it("says why a pick cannot be compared yet", () => {
    expect(compareProblem(0)).toBe("Select at least 2");
    expect(compareProblem(1)).toBe("Select at least 2");
    expect(compareProblem(2)).toBe("");
    expect(compareProblem(6)).toBe("");
    expect(compareProblem(7)).toBe("Maximum 6");
  });
  it("adds a record to the pick, and takes it out when picked again", () => {
    expect(toggled(["a"], "b")).toEqual(["a", "b"]);
    expect(toggled(["a", "b"], "a")).toEqual(["b"]);
  });
  describe("kept for the visit", () => {
    beforeEach(() => sessionStorage.clear());
    it("remembers the pick, and reads nothing from a store that holds something else", () => {
      writeSelection(["card:1", "notice:2"]);
      expect(readSelection()).toEqual(["card:1", "notice:2"]);
      sessionStorage.setItem("atlas-find-selection", "{not json");
      expect(readSelection()).toEqual([]);
      sessionStorage.setItem("atlas-find-selection", JSON.stringify({ a: 1 }));
      expect(readSelection()).toEqual([]);
    });
  });
});

describe("token-level diff highlighting", () => {
  it("highlights words that disagree across compared cells while keeping shared words plain", () => {
    const segs = diffCellTokens("Rembrandt van Rijn", [["School of Rembrandt"]]);
    expect(segs.filter(s => !s.diff).map(s => s.text.trim())).toContain("Rembrandt");
    expect(segs.filter(s => s.diff).map(s => s.text.trim()).join(" ")).toContain("van");
    expect(segs.filter(s => s.diff).map(s => s.text.trim()).join(" ")).toContain("Rijn");
  });

  it("preserves exact original text and returns plain span when no other non-empty cells exist", () => {
    const raw = "Portrait of a Lady, c. 1640";
    expect(diffCellTokens(raw, [[]])).toEqual([{ text: raw, diff: false }]);
    const segs = diffCellTokens(raw, [["Portrait of a Man, c. 1640"]]);
    expect(segs.map(s => s.text).join("")).toBe(raw);
    expect(segs.some(s => s.diff && s.text.includes("Lady"))).toBe(true);
    expect(segs.some(s => !s.diff && s.text.includes("Portrait"))).toBe(true);
  });
});
