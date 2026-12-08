import { describe, expect, it } from "vitest";
import { FAMILY_COLORS } from "./palette";
import type { FamilyId } from "./api";

/** sRGB hex to linear RGB. */
const linear = (hex: string) => [1, 3, 5].map(i => { const c = parseInt(hex.slice(i, i + 2), 16) / 255; return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; });
const luminance = ([r, g, b]: number[]) => 0.2126 * r + 0.7152 * g + 0.0722 * b;
const contrast = (a: string, b: string) => { const [x, y] = [luminance(linear(a)), luminance(linear(b))].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };
/** Colour-vision simulation (Machado, Oliveira and Fernandes 2009, severity 1), on linear RGB. */
const VISION: Record<string, number[][]> = {
  full: [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
  protan: [[0.152286, 1.052583, -0.204868], [0.114503, 0.786281, 0.099216], [-0.003882, -0.048116, 1.051998]],
  deutan: [[0.367322, 0.860646, -0.227968], [0.280085, 0.672501, 0.047413], [-0.01182, 0.04294, 0.968881]],
  tritan: [[1.255528, -0.076749, -0.178779], [-0.078411, 0.930809, 0.147602], [0.004733, 0.691367, 0.3039]],
};
const seen = (m: number[][], v: number[]) => m.map(r => Math.min(1, Math.max(0, r[0] * v[0] + r[1] * v[1] + r[2] * v[2])));
/** OKLab, scaled by 100. */
const oklab = ([r, g, b]: number[]) => {
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b), m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b),
    s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return [0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s, 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s].map(x => x * 100);
};

/** The types the map draws side by side (rings, dots, the key, the timeline). */
const MAP_TYPES: FamilyId[] = ["papyri", "inscriptions", "objects", "finds", "specimens", "samples", "texts", "hoards"];

describe("record-type colours", () => {
  it("stay apart for every kind of colour vision", () => {
    for (const [vision, matrix] of Object.entries(VISION)) {
      const floor = vision === "full" ? 15 : 8;
      for (let i = 0; i < MAP_TYPES.length; i++) for (let j = i + 1; j < MAP_TYPES.length; j++) {
        const a = oklab(seen(matrix, linear(FAMILY_COLORS[MAP_TYPES[i]]))), b = oklab(seen(matrix, linear(FAMILY_COLORS[MAP_TYPES[j]])));
        const d = Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
        expect(d, `${MAP_TYPES[i]} and ${MAP_TYPES[j]} under ${vision} vision`).toBeGreaterThanOrEqual(floor);
      }
    }
  });

  it("stand out from the panel's paper and the map's land", () => {
    for (const f of [...MAP_TYPES, "coins" as FamilyId]) {
      expect(contrast(FAMILY_COLORS[f], "#fbfaf5"), f).toBeGreaterThanOrEqual(3);
      expect(contrast(FAMILY_COLORS[f], "#efe7d2"), f).toBeGreaterThanOrEqual(2.6);
    }
  });
});
