import { describe, expect, it, vi } from "vitest";
// @ts-expect-error The build-time writer is plain ESM without type declarations.
import { writePmtiles, zxyToTileId as writerTileId } from "../tools/pmtilesWriter.mjs";
import { blockKey, blockSource, cacheStorageBlocks, parseHeader, pmtilesProtocol, readTile, wholeSource, zxyToTileId, type BlockStore, type RangeSource } from "./pmtiles";

type Tile = { z: number; x: number; y: number; data: Uint8Array };
const payload = (z: number, x: number, y: number) => new TextEncoder().encode(`tile ${z}/${x}/${y}`);
const write = (tiles: Tile[], extra: Record<string, unknown> = {}): Uint8Array =>
  writePmtiles(tiles, { minzoom: 0, maxzoom: 6, bounds: [-12, 20, 46, 50], metadata: {}, ...extra }).bytes;

function pyramid(maxZoom: number): Tile[] {
  const tiles: Tile[] = [];
  for (let z = 0; z <= maxZoom; z++)
    for (let x = 0; x < 2 ** z; x++) for (let y = 0; y < 2 ** z; y++) tiles.push({ z, x, y, data: payload(z, x, y) });
  return tiles;
}

describe("PMTiles v3 reader", () => {
  it("uses the published Hilbert tile ids and agrees with the writer", () => {
    expect([zxyToTileId(0, 0, 0), zxyToTileId(1, 0, 0), zxyToTileId(1, 0, 1), zxyToTileId(1, 1, 1), zxyToTileId(1, 1, 0)]).toEqual([0, 1, 2, 3, 4]);
    expect(zxyToTileId(2, 0, 0)).toBe(5);
    for (const [z, x, y] of [[3, 5, 2], [7, 100, 3], [12, 2047, 1371], [20, 524287, 1]])
      expect(zxyToTileId(z, x, y)).toBe(writerTileId(z, x, y));
    expect(() => zxyToTileId(2, 4, 0)).toThrow();
  });

  it("round-trips tiles from a root directory, deduplicates content and reports missing tiles", async () => {
    const shared = new TextEncoder().encode("same");
    const archive = write([
      { z: 0, x: 0, y: 0, data: payload(0, 0, 0) },
      { z: 3, x: 5, y: 2, data: payload(3, 5, 2) },
      { z: 5, x: 17, y: 11, data: shared },
      { z: 5, x: 18, y: 11, data: shared },
    ]);
    const header = parseHeader(archive);
    expect(header).toMatchObject({ minZoom: 0, maxZoom: 6, leafLength: 0, tileCompression: 2, tileType: 1 });
    expect(header.bounds).toEqual([-12, 20, 46, 50]);
    expect(new TextDecoder().decode((await readTile(archive.slice().buffer, 3, 5, 2))!)).toBe("tile 3/5/2");
    expect(new TextDecoder().decode((await readTile(archive, 5, 18, 11))!)).toBe("same");
    expect(await readTile(archive, 3, 5, 3)).toBeNull();
    expect(await readTile(archive, 9, 0, 0)).toBeNull();
  });

  it("follows leaf directories and collapses runs of identical tiles", async () => {
    const tiles = pyramid(5);
    const ocean = new TextEncoder().encode("ocean");
    for (const tile of tiles) if (tile.z === 5 && tile.x < 16) tile.data = ocean;
    const result = writePmtiles(tiles, { minzoom: 0, maxzoom: 5, bounds: [-180, -85, 180, 85], metadata: {}, leafSize: 50 });
    expect(result.stats.leafDirectories).toBeGreaterThan(5);
    expect(result.stats.tileEntries).toBeLessThan(tiles.length);
    const reads: number[][] = [];
    const source: RangeSource = { getBytes: async (offset, length) => { reads.push([offset, length]); return result.bytes.subarray(offset, offset + length); } };
    expect(parseHeader(result.bytes).leafLength).toBeGreaterThan(0);
    for (const [z, x, y] of [[0, 0, 0], [4, 9, 3], [5, 31, 31], [5, 20, 0]])
      expect(new TextDecoder().decode((await readTile(source, z, x, y))!)).toBe(`tile ${z}/${x}/${y}`);
    for (const [x, y] of [[0, 0], [15, 31], [7, 12]])
      expect(new TextDecoder().decode((await readTile(source, 5, x, y))!)).toBe("ocean");
    expect(reads.length).toBeGreaterThan(0);
  });

  it("serves MapLibre tile requests over HTTP ranges with cached directories", async () => {
    const tiles = pyramid(4);
    const archive = writePmtiles(tiles, { minzoom: 0, maxzoom: 4, bounds: [-180, -85, 180, 85], metadata: {}, leafSize: 20 }).bytes;
    const ranges: string[] = [];
    const fetchImpl = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
      const range = (init?.headers as Record<string, string>).Range;
      ranges.push(range);
      const [start, end] = range.replace("bytes=", "").split("-").map(Number);
      return new Response(archive.slice(start, end + 1), { status: 206 });
    });
    const protocol = pmtilesProtocol(fetchImpl as unknown as typeof fetch);
    const get = (z: number, x: number, y: number) => protocol({ url: `pmtiles:///tiles/test.pmtiles/${z}/${x}/${y}` }, new AbortController());
    expect(new TextDecoder().decode((await get(4, 3, 9)).data)).toBe("tile 4/3/9");
    const afterFirst = ranges.length;
    expect(new TextDecoder().decode((await get(4, 3, 10)).data)).toBe("tile 4/3/10");
    expect(ranges.length - afterFirst).toBeLessThanOrEqual(2);
    expect(fetchImpl.mock.calls.every(call => call[0] === "/tiles/test.pmtiles")).toBe(true);
    expect((await get(6, 0, 0)).data.byteLength).toBe(0);
    await expect(protocol({ url: "pmtiles:///tiles/test.pmtiles/x/1/2" }, new AbortController())).rejects.toThrow(/Unsupported/);
  });

  it("slices a full response when the server ignores Range", async () => {
    const archive = write([{ z: 2, x: 1, y: 1, data: payload(2, 1, 1) }]);
    const fetchImpl = vi.fn(async () => new Response(archive.slice(), { status: 200 }));
    const protocol = pmtilesProtocol(fetchImpl as unknown as typeof fetch);
    expect(new TextDecoder().decode((await protocol({ url: "pmtiles:///a.pmtiles/2/1/1" }, new AbortController())).data)).toBe("tile 2/1/1");
    expect(fetchImpl).toHaveBeenCalledTimes(1);
  });

  it("keeps a slow read that goes on delivering, fails one that stops, and asks for at most four blocks at a time", async () => {
    const tiles = pyramid(4);
    const archive = writePmtiles(tiles, { minzoom: 0, maxzoom: 4, bounds: [-180, -85, 180, 85], metadata: {}, leafSize: 20 }).bytes;
    const spans: number[] = [];
    /** A reply that arrives in pieces, `gap` ms apart; with `stopAfter` it stops delivering and never ends. */
    const slow = (gap: number, stopAfter = Infinity) => vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
      const [start, end] = (init?.headers as Record<string, string>).Range.replace("bytes=", "").split("-").map(Number);
      spans.push(end - start + 1);
      const bytes = archive.slice(start, end + 1);
      let at = 0, sent = 0;
      const body = new ReadableStream<Uint8Array>({
        async pull(controller) {
          if (sent >= stopAfter) return new Promise<void>(() => {});
          await new Promise(resolve => setTimeout(resolve, gap));
          if (at >= bytes.length) { controller.close(); return; }
          controller.enqueue(bytes.slice(at, at + 64)); at += 64; sent += 1;
        },
      });
      return new Response(body, { status: 206, headers: { "Content-Range": `bytes ${start}-${Math.min(end, archive.length - 1)}/${archive.length}` } });
    });
    // Each read takes several times the limit in total, but a piece arrives every 15 ms: not a failure.
    const patient = blockSource("/a.pmtiles", slow(15) as unknown as typeof fetch, null, 256, { networkMs: 60 });
    const wanted: [number, number, number][] = [[4, 3, 9], [4, 4, 10], [4, 12, 3], [3, 1, 4], [2, 0, 2], [4, 15, 15], [4, 0, 0], [4, 8, 8]];
    const got = await Promise.all(wanted.map(([z, x, y]) => readTile(patient, z, x, y)));
    expect(got.map(t => new TextDecoder().decode(t!))).toEqual(wanted.map(([z, x, y]) => `tile ${z}/${x}/${y}`));
    expect(Math.max(...spans)).toBeLessThanOrEqual(4 * 256);
    const errors = vi.spyOn(console, "error").mockImplementation(() => {});
    try {
      const stalled = blockSource("/a.pmtiles", slow(5, 1) as unknown as typeof fetch, null, 256, { networkMs: 40 });
      await expect(readTile(stalled, 2, 1, 1)).rejects.toThrow(/no data for 40 ms/);
    } finally { errors.mockRestore(); }
  });

  it("gathers reads into few block requests and serves a repeat visit from the block store", async () => {
    const tiles = pyramid(4);
    const archive = writePmtiles(tiles, { minzoom: 0, maxzoom: 4, bounds: [-180, -85, 180, 85], metadata: {}, leafSize: 20 }).bytes;
    const fetchImpl = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
      const [start, end] = (init?.headers as Record<string, string>).Range.replace("bytes=", "").split("-").map(Number);
      return new Response(archive.slice(start, end + 1), { status: 206, headers: { "Content-Range": `bytes ${start}-${Math.min(end, archive.length - 1)}/${archive.length}` } });
    });
    const kept = new Map<string, Uint8Array>();
    const store: BlockStore = { get: async k => kept.get(k) ?? null, put: async (k, b) => { kept.set(k, b); } };
    const source = blockSource("/a.pmtiles", fetchImpl as unknown as typeof fetch, store, 256);
    const wanted: [number, number, number][] = [[4, 3, 9], [4, 3, 10], [4, 4, 9], [4, 4, 10], [3, 1, 4], [2, 0, 2]];
    const got = await Promise.all(wanted.map(([z, x, y]) => readTile(source, z, x, y)));
    expect(got.map(t => new TextDecoder().decode(t!))).toEqual(wanted.map(([z, x, y]) => `tile ${z}/${x}/${y}`));
    const blocksTouched = kept.size;
    expect(fetchImpl.mock.calls.length).toBeLessThan(blocksTouched);  // neighbouring blocks share a request
    fetchImpl.mockClear();
    const again = blockSource("/a.pmtiles", fetchImpl as unknown as typeof fetch, store, 256);
    expect(new TextDecoder().decode((await readTile(again, 4, 3, 9))!)).toBe("tile 4/3/9");
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it("reads a whole archive once, from a fetch already under way", async () => {
    const archive = write([{ z: 2, x: 1, y: 1, data: payload(2, 1, 1) }, { z: 3, x: 2, y: 2, data: payload(3, 2, 2) }]);
    const fetchImpl = vi.fn(async () => new Response(archive.slice(), { status: 200 }));
    const source = wholeSource("/b.pmtiles", fetchImpl as unknown as typeof fetch, Promise.resolve(archive.slice().buffer));
    expect(new TextDecoder().decode((await readTile(source, 2, 1, 1))!)).toBe("tile 2/1/1");
    expect(new TextDecoder().decode((await readTile(source, 3, 2, 2))!)).toBe("tile 3/2/2");
    expect(fetchImpl).not.toHaveBeenCalled();
    const fallback = wholeSource("/b.pmtiles", fetchImpl as unknown as typeof fetch, Promise.resolve(null));
    expect(new TextDecoder().decode((await readTile(fallback, 2, 1, 1))!)).toBe("tile 2/1/1");
    expect(fetchImpl).toHaveBeenCalledTimes(1);
  });

  it("keys blocks so a store that ignores URL fragments cannot mix them up", async () => {
    // Cache Storage matches without the fragment; v1 keyed blocks by fragment and every block collided.
    expect(new Set([0, 1, 2].map(i => new URL(blockKey("/a.pmtiles", i, 256), "http://x").search)).size).toBe(3);
    const entries = new Map<string, Response>();
    const strip = (k: string) => k.split("#")[0];
    vi.stubGlobal("caches", { delete: async () => true, open: async () => ({
      match: async (k: string) => entries.get(strip(k))?.clone(), put: async (k: string, r: Response) => { entries.set(strip(k), r); } }) });
    try {
      const store = cacheStorageBlocks("test")!;
      await store.put(blockKey("/a.pmtiles", 0, 256), new Uint8Array([1]));
      await store.put(blockKey("/a.pmtiles", 5, 256), new Uint8Array([5]));
      expect(Array.from((await store.get(blockKey("/a.pmtiles", 0, 256)))!)).toEqual([1]);
      expect(Array.from((await store.get(blockKey("/a.pmtiles", 5, 256)))!)).toEqual([5]);
      // An entry that does not name this block (another build's, or a collision) is not used.
      entries.set(strip(blockKey("/a.pmtiles", 9, 256)), new Response(new Uint8Array([7]), { headers: { "X-Atlas-Block": "something else" } }));
      expect(await store.get(blockKey("/a.pmtiles", 9, 256))).toBeNull();
    } finally { vi.unstubAllGlobals(); }
  });

  it("never waits on a stuck block store, and fails loudly when the network hangs", async () => {
    const archive = write([{ z: 2, x: 1, y: 1, data: payload(2, 1, 1) }]);
    const fetchImpl = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
      const [start, end] = (init?.headers as Record<string, string>).Range.replace("bytes=", "").split("-").map(Number);
      return new Response(archive.slice(start, end + 1), { status: 206, headers: { "Content-Range": `bytes ${start}-${end}/${archive.length}` } });
    });
    const stuck: BlockStore = { get: () => new Promise(() => {}), put: async () => {} };
    const source = blockSource("/a.pmtiles", fetchImpl as unknown as typeof fetch, stuck, 256, { cacheMs: 20 });
    expect(new TextDecoder().decode((await readTile(source, 2, 1, 1))!)).toBe("tile 2/1/1");
    const errors = vi.spyOn(console, "error").mockImplementation(() => {});
    try {
      const hung = blockSource("/a.pmtiles", (() => new Promise(() => {})) as unknown as typeof fetch, null, 256, { networkMs: 20 });
      await expect(readTile(hung, 2, 1, 1)).rejects.toThrow(/timed out/);
      expect(errors).toHaveBeenCalledWith(expect.stringMatching(/Atlas map tiles: .*timed out/));
    } finally { errors.mockRestore(); }
  });

  it("falls back to range reads, with an error logged, when the whole archive hangs or is not an archive", async () => {
    const archive = write([{ z: 2, x: 1, y: 1, data: payload(2, 1, 1) }]);
    const errors = vi.spyOn(console, "error").mockImplementation(() => {});
    try {
      const fetchImpl = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
        const range = (init?.headers as Record<string, string> | undefined)?.Range;
        if (!range) return new Promise<Response>(() => {});  // the whole-file request never answers
        const [start, end] = range.replace("bytes=", "").split("-").map(Number);
        return new Response(archive.slice(start, end + 1), { status: 206 });
      });
      const source = wholeSource("/w.pmtiles", fetchImpl as unknown as typeof fetch, null, { wholeMs: 20 });
      expect(new TextDecoder().decode((await readTile(source, 2, 1, 1))!)).toBe("tile 2/1/1");
      expect(errors).toHaveBeenCalledWith(expect.stringMatching(/Atlas basemap: .*timed out.*ranges instead/));
      const garbage = wholeSource("/w.pmtiles", fetchImpl as unknown as typeof fetch, Promise.resolve(new Uint8Array(500).buffer), { wholeMs: 20 });
      expect(new TextDecoder().decode((await readTile(garbage, 2, 1, 1))!)).toBe("tile 2/1/1");
      expect(errors).toHaveBeenCalledWith(expect.stringMatching(/not a PMTiles archive/));
    } finally { errors.mockRestore(); }
  });
});
