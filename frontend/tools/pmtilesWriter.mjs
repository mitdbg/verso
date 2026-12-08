// Minimal, deterministic PMTiles v3 writer shared by the tile build scripts and tests.
// Spec: https://github.com/protomaps/PMTiles/blob/main/spec/v3/spec.md
import { createHash } from "node:crypto";
import { gzipSync } from "node:zlib";

export const HEADER_BYTES = 127;
export const ROOT_LIMIT = 16384;
export const COMPRESSION = { unknown: 0, none: 1, gzip: 2, brotli: 3, zstd: 4 };
export const TILE_TYPE = { unknown: 0, mvt: 1, png: 2, jpeg: 3, webp: 4, avif: 5 };

/** gzip with a fixed header (mtime 0, OS byte 3) so output bytes are reproducible. */
export function gzip(bytes) {
  const out = gzipSync(bytes, { level: 9 });
  out[4] = 0; out[5] = 0; out[6] = 0; out[7] = 0; out[9] = 3;
  return out;
}

function rotate(n, xy, rx, ry) {
  if (ry === 0) {
    if (rx === 1) { xy[0] = n - 1 - xy[0]; xy[1] = n - 1 - xy[1]; }
    const t = xy[0]; xy[0] = xy[1]; xy[1] = t;
  }
}

/** Hilbert tile id: tiles of all lower zooms first, then the Hilbert index within zoom z. */
export function zxyToTileId(z, x, y) {
  if (z > 26) throw new Error("zoom above 26 is not supported");
  const n = 2 ** z;
  if (x < 0 || y < 0 || x >= n || y >= n) throw new Error(`tile ${z}/${x}/${y} is outside the zoom`);
  let acc = 0;
  for (let i = 0; i < z; i++) acc += 4 ** i;
  const xy = [x, y];
  let d = 0;
  for (let s = n / 2; s >= 1; s /= 2) {
    const rx = (xy[0] & s) > 0 ? 1 : 0;
    const ry = (xy[1] & s) > 0 ? 1 : 0;
    d += s * s * ((3 * rx) ^ ry);
    rotate(n, xy, rx, ry);
  }
  return acc + d;
}

function writeVarint(out, value) {
  if (!Number.isSafeInteger(value) || value < 0) throw new Error(`bad varint ${value}`);
  while (value >= 0x80) { out.push((value % 0x80) | 0x80); value = Math.floor(value / 0x80); }
  out.push(value);
}

/** Serialize directory entries ({tileId, offset, length, runLength}) sorted by tileId. */
export function serializeDirectory(entries) {
  const out = [];
  writeVarint(out, entries.length);
  let last = 0;
  for (const entry of entries) { writeVarint(out, entry.tileId - last); last = entry.tileId; }
  for (const entry of entries) writeVarint(out, entry.runLength);
  for (const entry of entries) writeVarint(out, entry.length);
  entries.forEach((entry, i) => {
    const previous = entries[i - 1];
    if (i > 0 && entry.offset === previous.offset + previous.length) writeVarint(out, 0);
    else writeVarint(out, entry.offset + 1);
  });
  return Uint8Array.from(out);
}

function buildDirectories(entries) {
  const root = gzip(serializeDirectory(entries));
  if (root.length <= ROOT_LIMIT - HEADER_BYTES) return { root, leaves: new Uint8Array(0), leafCount: 0 };
  for (let leafSize = 4096; ; leafSize *= 2) {
    const rootEntries = [];
    const leafParts = [];
    let leafOffset = 0;
    for (let i = 0; i < entries.length; i += leafSize) {
      const leaf = gzip(serializeDirectory(entries.slice(i, i + leafSize)));
      rootEntries.push({ tileId: entries[i].tileId, offset: leafOffset, length: leaf.length, runLength: 0 });
      leafParts.push(leaf);
      leafOffset += leaf.length;
    }
    const nextRoot = gzip(serializeDirectory(rootEntries));
    if (nextRoot.length <= ROOT_LIMIT - HEADER_BYTES) return { root: nextRoot, leaves: concat(leafParts), leafCount: leafParts.length };
  }
}

/** Test hook: force leaf directories with a fixed leaf size. */
function buildForcedLeaves(entries, leafSize) {
  const rootEntries = [];
  const leafParts = [];
  let leafOffset = 0;
  for (let i = 0; i < entries.length; i += leafSize) {
    const leaf = gzip(serializeDirectory(entries.slice(i, i + leafSize)));
    rootEntries.push({ tileId: entries[i].tileId, offset: leafOffset, length: leaf.length, runLength: 0 });
    leafParts.push(leaf);
    leafOffset += leaf.length;
  }
  return { root: gzip(serializeDirectory(rootEntries)), leaves: concat(leafParts), leafCount: leafParts.length };
}

export function concat(parts) {
  const total = parts.reduce((sum, part) => sum + part.length, 0);
  const out = new Uint8Array(total);
  let offset = 0;
  for (const part of parts) { out.set(part, offset); offset += part.length; }
  return out;
}

/**
 * Write a PMTiles v3 archive.
 * tiles: iterable of { z, x, y, data } where data is the UNCOMPRESSED tile (gzip applied here).
 * options: { minzoom, maxzoom, bounds:[w,s,e,n], center:[lon,lat,zoom], metadata:{}, tileType, leafSize? }
 * Returns { bytes, stats }.
 */
export function writePmtiles(tiles, options) {
  const tileType = options.tileType ?? TILE_TYPE.mvt;
  const records = [];
  for (const tile of tiles) records.push({ tileId: zxyToTileId(tile.z, tile.x, tile.y), z: tile.z, data: tile.data });
  records.sort((a, b) => a.tileId - b.tileId);
  for (let i = 1; i < records.length; i++)
    if (records[i].tileId === records[i - 1].tileId) throw new Error(`duplicate tile id ${records[i].tileId}`);

  const entries = [];
  const dataParts = [];
  const byHash = new Map();
  let dataOffset = 0;
  let contents = 0;
  for (const record of records) {
    const compressed = gzip(record.data);
    const hash = createHash("sha256").update(compressed).digest("hex");
    let location = byHash.get(hash);
    if (!location) {
      location = { offset: dataOffset, length: compressed.length };
      byHash.set(hash, location);
      dataParts.push(compressed);
      dataOffset += compressed.length;
      contents++;
    }
    const last = entries[entries.length - 1];
    if (last && last.offset === location.offset && last.tileId + last.runLength === record.tileId) last.runLength++;
    else entries.push({ tileId: record.tileId, offset: location.offset, length: location.length, runLength: 1 });
  }

  const { root, leaves, leafCount } = options.leafSize ? buildForcedLeaves(entries, options.leafSize) : buildDirectories(entries);
  const metadata = gzip(new TextEncoder().encode(JSON.stringify(options.metadata ?? {})));
  const tileData = concat(dataParts);

  const rootOffset = HEADER_BYTES;
  const metadataOffset = rootOffset + root.length;
  const leavesOffset = metadataOffset + metadata.length;
  const dataStart = leavesOffset + leaves.length;

  const header = new Uint8Array(HEADER_BYTES);
  const view = new DataView(header.buffer);
  header.set(new TextEncoder().encode("PMTiles"), 0);
  header[7] = 3;
  const u64 = (at, value) => view.setBigUint64(at, BigInt(value), true);
  u64(8, rootOffset); u64(16, root.length);
  u64(24, metadataOffset); u64(32, metadata.length);
  u64(40, leavesOffset); u64(48, leaves.length);
  u64(56, dataStart); u64(64, tileData.length);
  u64(72, records.length); u64(80, entries.length); u64(88, contents);
  header[96] = 1; // clustered: tile data is written in tile-id order
  header[97] = COMPRESSION.gzip;
  header[98] = COMPRESSION.gzip;
  header[99] = tileType;
  header[100] = options.minzoom;
  header[101] = options.maxzoom;
  const [w, s, e, n] = options.bounds;
  const e7 = (value) => Math.round(value * 1e7);
  view.setInt32(102, e7(w), true); view.setInt32(106, e7(s), true);
  view.setInt32(110, e7(e), true); view.setInt32(114, e7(n), true);
  const [clon, clat, cz] = options.center ?? [(w + e) / 2, (s + n) / 2, options.minzoom];
  header[118] = cz;
  view.setInt32(119, e7(clon), true); view.setInt32(123, e7(clat), true);

  const bytes = concat([header, root, metadata, leaves, tileData]);
  const perZoom = {};
  let largest = { bytes: 0, z: -1 };
  for (const record of records) perZoom[record.z] = (perZoom[record.z] ?? 0) + 1;
  for (const entry of entries) if (entry.length > largest.bytes) largest = { bytes: entry.length, tileId: entry.tileId };
  return {
    bytes,
    stats: { addressedTiles: records.length, tileEntries: entries.length, tileContents: contents, leafDirectories: leafCount, rootBytes: root.length, leafBytes: leaves.length, tileDataBytes: tileData.length, tilesPerZoom: perZoom, largestTileGzipBytes: largest.bytes },
  };
}
