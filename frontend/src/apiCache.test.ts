// @vitest-environment jsdom
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { forgetAll, isRemembered, remember, setTag, tagged } from "./apiCache";
import { api } from "./api";


beforeEach(() => { forgetAll(); });
afterEach(() => { vi.unstubAllGlobals(); });

test("callers for one path share one request, and later callers get the kept answer", async () => {
  let calls = 0;
  let release: (value: string) => void = () => {};
  const load = () => { calls += 1; return new Promise<string>(resolve => { release = resolve; }); };
  const a = remember("/x", load), b = remember("/x", load);
  release("answer");
  expect(await a).toBe("answer");
  expect(await b).toBe("answer");
  expect(await remember("/x", load)).toBe("answer");
  expect(calls).toBe(1);
});

test("an abort releases the caller but the request completes and is kept", async () => {
  let release: (value: string) => void = () => {};
  const load = vi.fn(() => new Promise<string>(resolve => { release = resolve; }));
  const controller = new AbortController();
  const waiting = remember("/slow", load, controller.signal);
  controller.abort();
  await expect(waiting).rejects.toMatchObject({ name: "AbortError" });
  release("late");
  expect(await remember("/slow", load)).toBe("late");
  expect(load).toHaveBeenCalledTimes(1);
});

test("an error is not kept: the next caller asks again", async () => {
  const load = vi.fn().mockRejectedValueOnce(new Error("down")).mockResolvedValueOnce("back");
  await expect(remember("/flaky", load)).rejects.toThrow("down");
  expect(isRemembered("/flaky")).toBe(false);
  expect(await remember("/flaky", load)).toBe("back");
});

test("the bootstrap's cache tag is sent back, and a new tag drops what the old deployment said", async () => {
  expect(tagged("/api/atlas/records/a")).toBe("/api/atlas/records/a");     // no tag yet: nothing is marked to keep
  setTag("tag-one");
  expect(tagged("/api/atlas/records/a")).toBe("/api/atlas/records/a?g=tag-one");
  expect(tagged("/api/atlas/map?period=p")).toBe("/api/atlas/map?period=p&g=tag-one");
  expect(tagged("/api/atlas/places/x/summary?")).toBe("/api/atlas/places/x/summary?g=tag-one");
  await remember("/kept", async () => 1);
  setTag(undefined);                   // a bootstrap without a tag changes nothing
  setTag("tag-one");
  expect(isRemembered("/kept")).toBe(true);
  setTag("tag-two");
  expect(isRemembered("/kept")).toBe(false);
  expect(tagged("/a")).toBe("/a?g=tag-two");
});

test("no tag is kept between page loads", () => {
  // A stored tag would address answers the browser holds as immutable from an older graph version.
  expect(Object.keys(localStorage)).not.toContain("atlas.cacheTag");
});

test("the API client fetches a record once however often the page is opened", async () => {
  const asked: string[] = [];
  const fetchMock = vi.fn(async (url: string) => {
    asked.push(url);
    return new Response(JSON.stringify({ generation: "g", record: { id: "r1" } }), { status: 200, headers: { "Atlas-Cache-Tag": "tag-two" } });
  });
  vi.stubGlobal("fetch", fetchMock);
  const first = await api.record("r1");
  const again = await api.record("r1");
  expect(again).toBe(first);
  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(asked[0]).toContain("/api/atlas/records/r1");
});
