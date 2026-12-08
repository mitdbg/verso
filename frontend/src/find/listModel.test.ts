import { describe, expect, it } from "vitest";
import { countOf, liveWorthy, pageOf, sortClick } from "./listModel";

describe("the line under a list's title", () => {
  it("names the whole list, a part of it, and the words searched, the same way on every page", () => {
    expect(countOf(436, 436, "place", "places")).toBe("436 places");
    expect(countOf(25, 436, "place", "places")).toBe("25 of 436 places");
    expect(countOf(3, 746, "finding", "findings", "rembrandt")).toBe("3 of 746 findings for “rembrandt”");
    expect(countOf(1, 1, "finding", "findings")).toBe("1 finding");
    expect(countOf(0, 1200, "place", "places", "zz")).toBe("0 of 1,200 places for “zz”");
  });
});

describe("typing in the search box", () => {
  it("is sent without Enter unless it is a single letter", () => {
    expect(liveWorthy("")).toBe(true);
    expect(liveWorthy("r")).toBe(false);
    expect(liveWorthy("re")).toBe(true);
    expect(liveWorthy("1758")).toBe(true);
  });
});

describe("a click on a column heading", () => {
  it("turns the column in use round and starts another the expected way", () => {
    expect(sortClick({ sort: "name", desc: false }, "name")).toEqual({ sort: "name", desc: true });
    expect(sortClick({ sort: "name", desc: true }, "name")).toEqual({ sort: "name", desc: false });
    expect(sortClick({ sort: "name", desc: true }, "type")).toEqual({ sort: "type", desc: false });
    expect(sortClick({ sort: "name", desc: false }, "works", ["works"])).toEqual({ sort: "works", desc: true });
  });
});

describe("one page of a list held in the browser", () => {
  const rows = Array.from({ length: 250 }, (_, i) => i);
  it("gives the rows and the range the foot names", () => {
    expect(pageOf(rows, 1, 100)).toMatchObject({ from: 1, to: 100, page: 1 });
    expect(pageOf(rows, 3, 100)).toMatchObject({ from: 201, to: 250, page: 3 });
    expect(pageOf(rows, 3, 100).rows).toHaveLength(50);
  });
  it("falls back to the last page for a page past the end, and to nothing for an empty list", () => {
    expect(pageOf(rows, 9, 100)).toMatchObject({ from: 201, to: 250, page: 3 });
    expect(pageOf([], 2, 100)).toMatchObject({ from: 0, to: 0, page: 1, rows: [] });
  });
});
