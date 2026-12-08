/**
 * What the marks on the map are made of: which kinds of thing a ring divides into, their colours, and the words for a hover.
 * The Ancient world's marks are record types; Art provenance's are kinds of record. The drawing is the same.
 */
import type { ExpressionSpecification } from "maplibre-gl";
import { dominantFamily, FAMILY_SHORT, MAP_FAMILIES, type FamilyId } from "./api";
import { FAMILY_COLORS } from "./palette";

/** Ring sizes in CSS pixels, by total records (log steps). */
const RING_SIZES = [24, 28, 33, 38, 44];

export interface MarkKit {
  families: readonly string[]; colors: Record<string, string>; short: Record<string, string>; noun: [string, string];
  dominant: (counts: Record<string, number>) => string; lineColor: string;
  /** Distinct things a place holds are not the sum of its kinds when one thing has several kinds; then the marks carry their own total. */
  ownTotal: boolean; ringTotal: ExpressionSpecification; ringImage: ExpressionSpecification; ringLabel: ExpressionSpecification; color: ExpressionSpecification;
  parseRingId: (id: string) => { size: number; shares: [string, number][] } | null;
  drawRing: (id: string, ratio: number) => ImageData | null;
}

export function markKit(opts: { families: readonly string[]; colors: Record<string, string>; short: Record<string, string>; noun: [string, string]; dominant: (counts: Record<string, number>) => string; lineColor: string; ownTotal?: boolean;
  /** Every kind a single dot can be coloured by (may hold more than a ring divides into). */ colorFamilies?: readonly string[]; other?: string;
  /** A hairline around each ring, for rings of one dark colour: it keeps them apart from dark relief and from the dimmed map of the dark theme. */ casing?: string }): MarkKit {
  const { families, colors } = opts;
  const ringSum = ["+", ...families.map(f => ["get", `n_${f}`])] as unknown as ExpressionSpecification;
  const ringTotal = (opts.ownTotal ? ["get", "n__total"] : ringSum) as unknown as ExpressionSpecification;
  /** The ring image a cluster needs, named by its size step and each kind's share in twentieths ("ring-2-20-0-0-0-0-0"); images are drawn on demand, so a few dozen serve every cluster. */
  const ringImage = ["concat", "ring-", ["to-string", ["step", ringTotal, 0, 10, 1, 100, 2, 1000, 3, 10000, 4]],
    ...families.flatMap(f => ["-", ["to-string", ["round", ["*", 20, ["/", ["get", `n_${f}`], ["max", 1, ringSum]]]]]])] as unknown as ExpressionSpecification;
  /** "1.2k", "39k" for cluster centres. */
  const ringLabel = ["case", [">=", ringTotal, 10000], ["concat", ["to-string", ["round", ["/", ringTotal, 1000]]], "k"],
    [">=", ringTotal, 1000], ["concat", ["to-string", ["/", ["round", ["/", ringTotal, 100]], 10]], "k"], ["to-string", ringTotal]] as unknown as ExpressionSpecification;
  const color = ["match", ["get", "fam"], ...(opts.colorFamilies ?? families).flatMap(f => [f, colors[f]]), opts.other ?? colors.other ?? "#888"] as unknown as ExpressionSpecification;
  const parseRingId = (id: string) => {
    const m = /^ring-(\d)((?:-\d+)+)$/.exec(id);
    if (!m) return null;
    const parts = m[2].slice(1).split("-").map(Number);
    if (parts.length !== families.length) return null;
    return { size: RING_SIZES[Number(m[1])] ?? 30, shares: families.map((f, i) => [f, parts[i] / 20] as [string, number]).filter(([, v]) => v > 0) };
  };
  /** One ring: kind segments, a hairline edge and a pale centre for the count. */
  const drawRing = (id: string, ratio: number) => {
    const ring = parseRingId(id);
    if (!ring) return null;
    const px = Math.round(ring.size * ratio);
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = px;
    const ctx = canvas.getContext("2d");
    if (!ctx) return null;
    const edge = (opts.casing ? 1.5 : 0.5) * ratio;
    const r = px / 2, inner = r - edge - 3 * ratio;
    const total = ring.shares.reduce((s, [, v]) => s + v, 0) || 1;
    let angle = -Math.PI / 2;
    for (const [f, v] of ring.shares) {
      const a2 = angle + (v / total) * Math.PI * 2;
      ctx.beginPath(); ctx.arc(r, r, r - edge, angle, a2); ctx.arc(r, r, inner, a2, angle, true); ctx.closePath();
      ctx.fillStyle = colors[f]; ctx.fill();
      angle = a2;
    }
    ctx.beginPath(); ctx.arc(r, r, inner, 0, Math.PI * 2); ctx.fillStyle = "rgba(255,253,246,.82)"; ctx.fill();
    if (opts.casing) { ctx.beginPath(); ctx.arc(r, r, r - 0.75 * ratio, 0, Math.PI * 2); ctx.lineWidth = 1.5 * ratio; ctx.strokeStyle = opts.casing; ctx.stroke(); }
    return ctx.getImageData(0, 0, px, px);
  };
  return { families, colors, short: opts.short, noun: opts.noun, dominant: opts.dominant, lineColor: opts.lineColor, ownTotal: !!opts.ownTotal, ringTotal, ringImage, ringLabel, color, parseRingId, drawRing };
}

/** Record families drawn as segments of a cluster ring (texts are works, not records). */
const RING_FAMILIES = MAP_FAMILIES.filter(f => f !== "texts");
export const ANCIENT_MARKS = markKit({ families: RING_FAMILIES, colors: FAMILY_COLORS, short: FAMILY_SHORT, noun: ["record", "records"], dominant: c => dominantFamily(c as Record<FamilyId, number>), lineColor: FAMILY_COLORS.hoards, colorFamilies: MAP_FAMILIES, other: FAMILY_COLORS.other });
export const ringImageId = ANCIENT_MARKS.ringImage;
export const parseRingId = (id: string) => ANCIENT_MARKS.parseRingId(id) as { size: number; shares: [FamilyId, number][] } | null;
