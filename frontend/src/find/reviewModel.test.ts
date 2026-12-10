import { describe, expect, it } from "vitest";
import type { CheckInfo, Finding } from "../api";
import { checkName, checkTabs, tabsFor, decidedLine, EMPTY_REVIEW, isReviewPath, openYears, parseReview, recordIdOf, recordsOf, reviewUrl } from "./reviewModel";

const check = (key: string, slug: string, finding: number): CheckInfo => ({ key, slug, name: slug, question: "", compares: [], caution: "", coverage: false, counts: { finding, pass: 0, could_not_check: 0, out_of_scope: 0 }, asked: 978, decided: 421, could_not_check: [], out_of_scope_reason: null });

describe("the address of Review", () => {
  it("is one path", () => {
    expect(isReviewPath("/provenance/review/")).toBe(true);
    expect(isReviewPath("/provenance/reviews")).toBe(false);
  });
  it("writes its state and reads it back the same", () => {
    const s = { check: "size", q: "Dou", page: 3, id: "size-Q105097780-2992" };
    expect(parseReview(reviewUrl(s).split("?")[1])).toEqual(s);
    expect(reviewUrl(EMPTY_REVIEW)).toBe("/provenance/review");
  });
  it("drops a check or page it cannot read", () => {
    expect(parseReview("check=Size!&page=0")).toEqual(EMPTY_REVIEW);
  });
  it("round-trips visual and candidates review queue modes", () => {
    const v = { mode: "visual" as const, check: "", q: "Winterlandschaft", page: 1, id: "vis:123" };
    expect(reviewUrl(v)).toContain("mode=visual");
    expect(parseReview(reviewUrl(v).split("?")[1])).toEqual(v);
    const c = { mode: "candidates" as const, check: "", q: "", page: 2, id: "" };
    expect(parseReview(reviewUrl(c).split("?")[1])).toEqual(c);
  });
});

describe("the checks", () => {
  const checks = [check("number-size", "size", 172), check("number-has-card", "has-card", 0), check("number-artist", "artist", 478)];
  it("gives a tab to each check that found something, most first", () => {
    expect(checkTabs({ checks }).map(t => [t.slug, t.count])).toEqual([["artist", 478], ["size", 172]]);
    expect(checkTabs(null)).toEqual([]);
  });
  it("names a finding's check, or shows its key when the names are not loaded", () => {
    expect(checkName("number-size", checks)).toBe("size");
    expect(checkName("number-size", undefined)).toBe("number-size");
  });
  it("says how much a check could compare", () => {
    expect(decidedLine(checks[0])).toBe("421 of 978 compared");
  });
});

describe("the records of a finding", () => {
  it("names the record a finding is about as the record pages do", () => {
    expect(recordIdOf("Q105097780")).toBe("wikidata:Q105097780");
    expect(recordIdOf("MNR00234")).toBe("notice:MNR00234");
    expect(recordIdOf("cleveland-135445")).toBe("museum:cleveland:135445");
    expect(recordIdOf("???")).toBe("");
  });
  it("lists the subject and each card read, once", () => {
    const side = (naids: string[]) => ({ cards: naids.map(naid => ({ naid })) }) as unknown as Finding["sides"][number];
    expect(recordsOf({ artifact: "Q1", sides: [side([]), side(["7", "7", "8"])] })).toEqual(["wikidata:Q1", "card:7", "card:8"]);
  });
  it("writes the open years of a history", () => {
    expect(openYears({ from: 1933, to: 1945, open: [[1937, 1958], [1960, 1960]] })).toBe("1937–1958, 1960");
    expect(openYears(undefined)).toBe("");
  });
});

describe("the tabs under a search", () => {
  const tabs = checkTabs({ checks: [check("artist", "artist", 478), check("size", "size", 172), check("kind", "kind", 62)] });
  it("count what each check has for the words, and leave out the checks with nothing", () => {
    expect(tabsFor(tabs, { artist: 3, kind: 1 }, "").map(t => [t.slug, t.count])).toEqual([["artist", 3], ["kind", 1]]);
  });
  it("keep the check in use, at nothing, so it can be left", () => {
    expect(tabsFor(tabs, { artist: 3 }, "size").map(t => [t.slug, t.count])).toEqual([["artist", 3], ["size", 0]]);
  });
  it("are unchanged when the service sends no counts", () => {
    expect(tabsFor(tabs, undefined, "")).toBe(tabs);
  });
});
