// Small PMTiles v3 reader for MapLibre's addProtocol. Reads the header and
// directories with HTTP Range requests and returns decompressed tiles.
// Spec: https://github.com/protomaps/PMTiles/blob/main/spec/v3/spec.md

export interface RangeSource {
  /** Return exactly `length` bytes starting at `offset` (fewer only at end of file). */
  getBytes(offset: number, length: number, signal?: AbortSignal): Promise<Uint8Array>;
}

export interface PmtilesHeader {
  rootOffset: number; rootLength: number;
  metadataOffset: number; metadataLength: number;
  leafOffset: number; leafLength: number;
  dataOffset: number; dataLength: number;
  internalCompression: number; tileCompression: number; tileType: number;
  minZoom: number; maxZoom: number;
  bounds: [number, number, number, number];
}

export interface DirectoryEntry { tileId: number; offset: number; length: number; runLength: number }

const HEADER_BYTES = 127;
const INITIAL_FETCH = 16384;
const MAX_DEPTH = 3;

function rotate(n: number, xy: [number, number], rx: number, ry: number) {
  if (ry === 0) {
    if (rx === 1) { xy[0] = n - 1 - xy[0]; xy[1] = n - 1 - xy[1]; }
    const t = xy[0]; xy[0] = xy[1]; xy[1] = t;
  }
}

/** Hilbert tile id used by PMTiles v3. */
export function zxyToTileId(z: number, x: number, y: number): number {
  if (!Number.isInteger(z) || z < 0 || z > 26) throw new Error(`Invalid tile zoom ${z}`);
  const n = 2 ** z;
  if (!Number.isInteger(x) || !Number.isInteger(y) || x < 0 || y < 0 || x >= n || y >= n)
    throw new Error(`Invalid tile ${z}/${x}/${y}`);
  let acc = 0;
  for (let i = 0; i < z; i++) acc += 4 ** i;
  const xy: [number, number] = [x, y];
  let d = 0;
  for (let s = n / 2; s >= 1; s /= 2) {
    const rx = (xy[0] & s) > 0 ? 1 : 0;
    const ry = (xy[1] & s) > 0 ? 1 : 0;
    d += s * s * ((3 * rx) ^ ry);
    rotate(n, xy, rx, ry);
  }
  return acc + d;
}

function u64(view: DataView, at: number): number {
  const value = view.getBigUint64(at, true);
  if (value > BigInt(Number.MAX_SAFE_INTEGER)) throw new Error("PMTiles offset exceeds safe integer range");
  return Number(value);
}

export function parseHeader(bytes: Uint8Array): PmtilesHeader {
  if (bytes.length < HEADER_BYTES) throw new Error("PMTiles header is truncated");
  if (new TextDecoder().decode(bytes.subarray(0, 7)) !== "PMTiles") throw new Error("Not a PMTiles archive");
  if (bytes[7] !== 3) throw new Error(`Unsupported PMTiles version ${bytes[7]}`);
  const view = new DataView(bytes.buffer, bytes.byteOffset, HEADER_BYTES);
  const e7 = (at: number) => view.getInt32(at, true) / 1e7;
  return {
    rootOffset: u64(view, 8), rootLength: u64(view, 16),
    metadataOffset: u64(view, 24), metadataLength: u64(view, 32),
    leafOffset: u64(view, 40), leafLength: u64(view, 48),
    dataOffset: u64(view, 56), dataLength: u64(view, 64),
    internalCompression: bytes[97], tileCompression: bytes[98], tileType: bytes[99],
    minZoom: bytes[100], maxZoom: bytes[101],
    bounds: [e7(102), e7(106), e7(110), e7(114)],
  };
}

async function decompress(bytes: Uint8Array, compression: number): Promise<Uint8Array> {
  if (compression === 1 || compression === 0) return bytes;
  if (compression !== 2) throw new Error(`Unsupported PMTiles compression ${compression}`);
  const stream = new Blob([bytes as BlobPart]).stream().pipeThrough(new DecompressionStream("gzip"));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

function readVarint(bytes: Uint8Array, cursor: { pos: number }): number {
  let value = 0;
  let scale = 1;
  for (let i = 0; i < 10; i++) {
    if (cursor.pos >= bytes.length) throw new Error("PMTiles directory is truncated");
    const byte = bytes[cursor.pos++];
    value += (byte & 0x7f) * scale;
    if (byte < 0x80) return value;
    scale *= 128;
  }
  throw new Error("PMTiles varint is too long");
}

export function parseDirectory(bytes: Uint8Array): DirectoryEntry[] {
  const cursor = { pos: 0 };
  const count = readVarint(bytes, cursor);
  const entries: DirectoryEntry[] = [];
  let last = 0;
  for (let i = 0; i < count; i++) { last += readVarint(bytes, cursor); entries.push({ tileId: last, offset: 0, length: 0, runLength: 1 }); }
  for (const entry of entries) entry.runLength = readVarint(bytes, cursor);
  for (const entry of entries) entry.length = readVarint(bytes, cursor);
  entries.forEach((entry, i) => {
    const value = readVarint(bytes, cursor);
    if (value === 0 && i > 0) entry.offset = entries[i - 1].offset + entries[i - 1].length;
    else entry.offset = value - 1;
  });
  return entries;
}

/** Entry whose range covers tileId: an exact tile, a run, or a leaf pointer (runLength 0). */
export function findEntry(entries: DirectoryEntry[], tileId: number): DirectoryEntry | null {
  let lo = 0;
  let hi = entries.length - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    const cmp = tileId - entries[mid].tileId;
    if (cmp > 0) lo = mid + 1;
    else if (cmp < 0) hi = mid - 1;
    else return entries[mid];
  }
  if (hi >= 0) {
    const entry = entries[hi];
    if (entry.runLength === 0) return entry;
    if (tileId - entry.tileId < entry.runLength) return entry;
  }
  return null;
}

export function bufferSource(archive: ArrayBuffer | Uint8Array): RangeSource {
  const bytes = archive instanceof Uint8Array ? archive : new Uint8Array(archive);
  return { getBytes: async (offset, length) => bytes.subarray(offset, offset + length) };
}

/** Per-archive cache of header, root directory and leaf directories. */
export class PmtilesArchive {
  private headerTask: Promise<{ header: PmtilesHeader; root: DirectoryEntry[] }> | null = null;
  private leaves = new Map<number, Promise<DirectoryEntry[]>>();
  private source: RangeSource;
  constructor(source: RangeSource) { this.source = source; }

  private head() {
    if (!this.headerTask) {
      this.headerTask = (async () => {
        const first = await this.source.getBytes(0, INITIAL_FETCH);
        const header = parseHeader(first);
        const rootBytes = header.rootOffset + header.rootLength <= first.length
          ? first.subarray(header.rootOffset, header.rootOffset + header.rootLength)
          : await this.source.getBytes(header.rootOffset, header.rootLength);
        const root = parseDirectory(await decompress(rootBytes, header.internalCompression));
        return { header, root };
      })();
      // A failed read must not poison later attempts.
      this.headerTask.catch(() => { this.headerTask = null; });
    }
    return this.headerTask;
  }

  header() { return this.head().then(value => value.header); }

  private leaf(header: PmtilesHeader, entry: DirectoryEntry) {
    const key = entry.offset;
    let task = this.leaves.get(key);
    if (!task) {
      task = this.source.getBytes(header.leafOffset + entry.offset, entry.length)
        .then(bytes => decompress(bytes, header.internalCompression)).then(parseDirectory);
      this.leaves.set(key, task);
      task.catch(() => this.leaves.delete(key));
    }
    return task;
  }

  /** Decompressed tile bytes, or null when the archive has no such tile. */
  async getTile(z: number, x: number, y: number, signal?: AbortSignal): Promise<Uint8Array | null> {
    const { header, root } = await this.head();
    if (z < header.minZoom || z > header.maxZoom) return null;
    const tileId = zxyToTileId(z, x, y);
    let entries = root;
    for (let depth = 0; depth <= MAX_DEPTH; depth++) {
      const entry = findEntry(entries, tileId);
      if (!entry) return null;
      if (entry.runLength > 0) {
        const bytes = await this.source.getBytes(header.dataOffset + entry.offset, entry.length, signal);
        if (bytes.length !== entry.length) throw new Error("PMTiles tile read is truncated");
        return decompress(bytes, header.tileCompression);
      }
      entries = await this.leaf(header, entry);
    }
    throw new Error("PMTiles directory nesting is too deep");
  }
}

/** Pure helper for tests and tools: read one tile from an in-memory archive or a range source. */
export function readTile(archive: ArrayBuffer | Uint8Array | RangeSource, z: number, x: number, y: number): Promise<Uint8Array | null> {
  const source = archive instanceof ArrayBuffer || archive instanceof Uint8Array ? bufferSource(archive) : archive;
  return new PmtilesArchive(source).getTile(z, x, y);
}

/** A RangeSource over HTTP. Accepts a 206 range reply, or slices a full 200 reply. */
export function httpSource(url: string, fetchImpl: typeof fetch = fetch): RangeSource {
  let whole: Promise<Uint8Array> | null = null;
  return {
    async getBytes(offset, length, signal) {
      if (whole) return (await whole).subarray(offset, offset + length);
      const response = await fetchImpl(url, { headers: { Range: `bytes=${offset}-${offset + length - 1}` }, signal });
      if (response.status === 206) return new Uint8Array(await response.arrayBuffer());
      if (response.status === 200) {
        // The server ignored Range: keep the full body once instead of refetching it per tile.
        const body = response.arrayBuffer().then(buffer => new Uint8Array(buffer));
        whole = body;
        body.catch(() => { whole = null; });
        return (await body).subarray(offset, offset + length);
      }
      throw new Error(`PMTiles request failed (${response.status}) for ${url}`);
    },
  };
}

/** Block size for range reads: tiles near each other share blocks, and blocks cache well. */
export const BLOCK_BYTES = 128 * 1024;
/** Cache Storage name for blocks. v1 keyed blocks by URL fragment, which Cache Storage ignores, so every block of an archive collided. */
export const BLOCK_CACHE = "atlas-pmtiles-v2";
const STALE_CACHES = ["atlas-pmtiles-v1"];
/**
 * A cache lookup slower than this is skipped. A network read fails loudly when no
 * byte arrives for this long: a slow link that keeps delivering is not a failure
 * (a fixed 20 s limit on the whole read failed the 8 MB road archive over a
 * slow tunnel, where one request for many blocks could not finish in time).
 */
export const CACHE_TIMEOUT_MS = 1500;
export const NETWORK_TIMEOUT_MS = 20000;
/** At most this many neighbouring blocks go out as one request (512 KB), so no single read is large. */
export const MAX_RUN_BLOCKS = 4;

/** One block the page already asked for, by index: its bytes, or null when that request failed. */
export type SeedBlocks = (index: number) => Promise<Uint8Array | null> | undefined;

/** Where whole blocks are kept between visits: the browser's Cache Storage when available. */
export interface BlockStore {
  get(key: string): Promise<Uint8Array | null>;
  put(key: string, bytes: Uint8Array): Promise<void>;
}

/** The key of one block. It is in the query, not the fragment: Cache Storage drops fragments when it matches. */
export const blockKey = (url: string, index: number, blockBytes: number) =>
  `${url}${url.includes("?") ? "&" : "?"}atlas-block=${index}-${blockBytes}`;

function timeout<T>(task: Promise<T>, ms: number, what: string): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(`${what} timed out after ${ms} ms`)), ms);
    task.then(value => { clearTimeout(timer); resolve(value); }, error => { clearTimeout(timer); reject(error); });
  });
}

/** Like `timeout`, but the clock restarts whenever the task reports progress (`touch`). */
function stalled<T>(task: (touch: () => void) => Promise<T>, ms: number, what: string): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const fail = () => reject(new Error(`${what} timed out: no data for ${ms} ms`));
    let timer = setTimeout(fail, ms);
    const touch = () => { clearTimeout(timer); timer = setTimeout(fail, ms); };
    task(touch).then(value => { clearTimeout(timer); resolve(value); }, error => { clearTimeout(timer); reject(error); });
  });
}

/** A response body as bytes, reporting each chunk as it arrives. */
async function readBody(response: Response, touch: () => void): Promise<Uint8Array> {
  const reader = response.body?.getReader?.();
  if (!reader) return new Uint8Array(await response.arrayBuffer());
  const chunks: Uint8Array[] = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    touch();
    chunks.push(value); size += value.length;
  }
  const out = new Uint8Array(size);
  let at = 0;
  for (const chunk of chunks) { out.set(chunk, at); at += chunk.length; }
  return out;
}

/** Cache Storage, which needs a secure context (https or localhost); null otherwise. */
export function cacheStorageBlocks(name: string = BLOCK_CACHE): BlockStore | null {
  const storage = (globalThis as { caches?: CacheStorage }).caches;
  if (!storage) return null;
  let opened: Promise<Cache> | null = null;
  const open = () => (opened ??= storage.open(name));
  for (const old of STALE_CACHES) void storage.delete(old).catch(() => false);
  return {
    async get(key) {
      try {
        const hit = await (await open()).match(key);
        // The block names itself; anything else under this key is not ours to trust.
        if (!hit || hit.headers.get("X-Atlas-Block") !== key) return null;
        return new Uint8Array(await hit.arrayBuffer());
      } catch { return null; }
    },
    async put(key, bytes) {
      try { await (await open()).put(key, new Response(bytes as BodyInit, { headers: { "X-Atlas-Block": key } })); } catch { /* storage full or blocked: keep working */ }
    },
  };
}

/**
 * A RangeSource that reads fixed, aligned blocks. Reads issued in the same
 * moment are gathered, missing blocks next to each other go out as one range
 * request, and every block is kept in memory and (when given) in a BlockStore,
 * so a repeat visit makes no request for what it has seen. The archive URL
 * carries its content hash, so a stored block can never be stale. A store that
 * is slow or fails is skipped; a network read that stops delivering is an error, not a wait.
 */
export function blockSource(url: string, fetchImpl: typeof fetch = fetch, store: BlockStore | null = null, blockBytes = BLOCK_BYTES,
  limits: { cacheMs?: number; networkMs?: number;
    /** Blocks the page asked for before the map code arrived (index.html, `__atlasSeed`); a failed one is null and read again. */
    seed?: SeedBlocks | null } = {}): RangeSource {
  const cacheMs = limits.cacheMs ?? CACHE_TIMEOUT_MS, networkMs = limits.networkMs ?? NETWORK_TIMEOUT_MS;
  const blocks = new Map<number, Promise<Uint8Array>>();
  let size = Infinity;
  let whole: Uint8Array | null = null;  // the server ignored Range and sent everything
  let queue: { index: number; resolve: (b: Uint8Array) => void; reject: (e: unknown) => void }[] = [];
  let scheduled = false;

  const flush = async () => {
    scheduled = false;
    const batch = queue.sort((x, y) => x.index - y.index);
    queue = [];
    // Contiguous indices become one request.
    const runs: (typeof batch)[] = [];
    for (const item of batch) {
      const run = runs[runs.length - 1];
      if (run && run.length < MAX_RUN_BLOCKS && item.index === run[run.length - 1].index + 1) run.push(item); else runs.push([item]);
    }
    await Promise.all(runs.map(async run => {
      const first = run[0].index, last = run[run.length - 1].index;
      const abort = new AbortController();
      try {
        const read = async (touch: () => void) => {
          // With a BlockStore to keep blocks, not through the HTTP cache: the browser lets one request at
          // a time write an entry, so range reads of one archive went out one round trip apart.
          const response = await fetchImpl(url, { headers: { Range: `bytes=${first * blockBytes}-${(last + 1) * blockBytes - 1}` }, signal: abort.signal,
            ...(store ? { cache: "no-store" as RequestCache } : {}) });
          touch();
          if (response.status === 206) {
            const total = /\/(\d+)$/.exec(response.headers.get("Content-Range") || "");
            if (total) size = Number(total[1]);
            return readBody(response, touch);
          }
          if (response.status === 200) {
            whole = await readBody(response, touch);
            size = whole.length;
            return whole.subarray(first * blockBytes, (last + 1) * blockBytes);
          }
          throw new Error(`PMTiles request failed (${response.status}) for ${url}`);
        };
        const bytes = await stalled(read, networkMs, `PMTiles range read of ${url}`);
        run.forEach((item, i) => {
          const block = bytes.slice(i * blockBytes, (i + 1) * blockBytes);
          item.resolve(block);
          // Only full blocks, or the archive's last one, are worth keeping.
          if (block.length === blockBytes || (item.index + 1) * blockBytes >= size) void store?.put(blockKey(url, item.index, blockBytes), block);
        });
      } catch (error) {
        abort.abort();
        console.error(`Atlas map tiles: ${(error as Error).message}`);
        run.forEach(item => item.reject(error));
      }
    }));
  };

  const block = (index: number): Promise<Uint8Array> => {
    let task = blocks.get(index);
    if (!task && whole) task = Promise.resolve(whole.slice(index * blockBytes, (index + 1) * blockBytes));
    if (!task) {
      task = (async () => {
        const seeded = limits.seed?.(index);
        if (seeded) {
          // An early request that stalls must not hold the map: after the network read's own limit it
          // counts as failed, and the block is read from the network like any other.
          const bytes = await timeout(seeded, networkMs, "early basemap block").catch((error: Error) => {
            console.error(`Atlas map tiles: ${error.message}; reading block ${index} of ${url} again`);
            return null;
          });
          if (bytes) {
            if (bytes.length === blockBytes) void store?.put(blockKey(url, index, blockBytes), bytes);
            return bytes;
          }
        }
        if (store) {
          // A slow or broken store must never hold the map up: skip it and read the network.
          const kept = await timeout(store.get(blockKey(url, index, blockBytes)), cacheMs, "block cache").catch(() => null);
          if (kept && kept.length <= blockBytes) return kept;  // an empty block is real: it lies past the end of the archive
        }
        return new Promise<Uint8Array>((resolve, reject) => {
          queue.push({ index, resolve, reject });
          if (!scheduled) { scheduled = true; setTimeout(flush, 4); }
        });
      })();
      blocks.set(index, task);
      task.catch(() => blocks.delete(index));
    }
    return task;
  };

  return {
    async getBytes(offset, length) {
      const end = Math.min(offset + length, size);
      const first = Math.floor(offset / blockBytes), last = Math.floor((Math.max(end, offset + 1) - 1) / blockBytes);
      const parts = await Promise.all(Array.from({ length: last - first + 1 }, (_, i) => block(first + i)));
      const out = new Uint8Array(Math.max(0, end - offset));
      let at = 0;
      parts.forEach((part, i) => {
        const base = (first + i) * blockBytes;
        const from = Math.max(0, offset - base), to = Math.min(part.length, end - base);
        if (to > from) { out.set(part.subarray(from, to), at); at += to - from; }
      });
      return at === out.length ? out : out.subarray(0, at);
    },
  };
}

/**
 * A RangeSource over one whole-file fetch (immutable and cached by the browser),
 * or a fetch already under way. If the whole file does not arrive in time or is
 * not a PMTiles archive, it logs an error and falls back to network range reads,
 * so the basemap can never hang silently.
 */
export function wholeSource(url: string, fetchImpl: typeof fetch = fetch, early: Promise<ArrayBuffer | null> | null = null,
  limits: { wholeMs?: number } = {}): RangeSource {
  const wholeMs = limits.wholeMs ?? NETWORK_TIMEOUT_MS;
  let body: Promise<Uint8Array> | null = null;
  let fallback: RangeSource | null = null;
  const load = () => {
    if (!body) {
      const fresh = () => fetchImpl(url).then(r => { if (!r.ok) throw new Error(`PMTiles request failed (${r.status}) for ${url}`); return r.arrayBuffer(); });
      const read = (early ? early.then(b => b ?? fresh(), () => fresh()) : fresh()).then(b => {
        const bytes = new Uint8Array(b);
        if (bytes.length < HEADER_BYTES || new TextDecoder().decode(bytes.subarray(0, 7)) !== "PMTiles") throw new Error(`${url} is not a PMTiles archive (${bytes.length} bytes)`);
        return bytes;
      });
      early = null;
      body = timeout(read, wholeMs, `PMTiles download of ${url}`);
      body.catch(() => { body = null; });
    }
    return body;
  };
  return {
    async getBytes(offset, length, signal) {
      if (fallback) return fallback.getBytes(offset, length, signal);
      try { return (await load()).subarray(offset, offset + length); }
      catch (error) {
        console.error(`Atlas basemap: ${(error as Error).message}; reading ${url} in ranges instead`);
        fallback ??= blockSource(url, fetchImpl, null);
        return fallback.getBytes(offset, length, signal);
      }
    },
  };
}

const TILE_URL = /^pmtiles:\/\/(.+)\/(\d+)\/(\d+)\/(\d+)$/;

/**
 * MapLibre 5 protocol handler: `maplibregl.addProtocol("pmtiles", pmtilesProtocol())`.
 * Tile URLs look like `pmtiles:///tiles/basemap-<sha16>.pmtiles/{z}/{x}/{y}`.
 * Archives listed in `whole` are fetched in one request (using a prefetch from
 * `take` when there is one); the rest are read in cached blocks (`blockBytes` sets a size per archive). A tile that
 * cannot be read is logged and rejected, never left pending.
 */
export function pmtilesProtocol(fetchImpl: typeof fetch = (...args) => fetch(...args),
  options: { whole?: string[]; take?: (url: string) => Promise<ArrayBuffer | null> | null; cacheName?: string;
    /** Block sizes by archive path, for archives whose tiles are small (a smaller block wastes fewer bytes on a slow link). */
    blockBytes?: Record<string, number>;
    /** Blocks of an archive the page asked for early (index.html), by archive path. */
    seed?: (path: string) => SeedBlocks | null } = {}) {
  const archives = new Map<string, PmtilesArchive>();
  const store = options.cacheName === undefined ? cacheStorageBlocks() : options.cacheName ? cacheStorageBlocks(options.cacheName) : null;
  const open = (path: string) => {
    let archive = archives.get(path);
    if (!archive) {
      const source = options.whole?.includes(path)
        ? wholeSource(path, fetchImpl, options.take?.(path) ?? null)
        : blockSource(path, fetchImpl, store, options.blockBytes?.[path] ?? BLOCK_BYTES, { seed: options.seed?.(path) });
      archive = new PmtilesArchive(source);
      archives.set(path, archive);
    }
    return archive;
  };
  return async (params: { url: string }, abortController: AbortController): Promise<{ data: ArrayBuffer }> => {
    const match = TILE_URL.exec(params.url);
    if (!match) throw new Error(`Unsupported pmtiles URL ${params.url}`);
    const [, path, z, x, y] = match;
    let tile: Uint8Array | null;
    try { tile = await open(path).getTile(Number(z), Number(x), Number(y), abortController.signal); }
    catch (error) {
      if (!abortController.signal.aborted) console.error(`Atlas map tiles: ${path} ${z}/${x}/${y}: ${(error as Error).message}`);
      throw error;
    }
    if (!tile) return { data: new ArrayBuffer(0) };
    return { data: tile.byteOffset === 0 && tile.byteLength === tile.buffer.byteLength ? tile.buffer as ArrayBuffer : tile.slice().buffer as ArrayBuffer };
  };
}
