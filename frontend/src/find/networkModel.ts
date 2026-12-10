/**
 * Route state and deterministic SVG flow layout for Verso's Wartime Movement Network
 * (/provenance/network), backed by GET /api/atlas/provenance/network.
 */
import type { NetworkEdge, NetworkNode } from "../provenanceWorks";

export const NETWORK_PATH = "/provenance/network";
export const isNetworkPath = (pathname: string) => pathname.replace(/\/+$/, "") === NETWORK_PATH;

export type PeriodPreset = "" | "1933-1945" | "1945-1955";

export interface NetworkState {
  period: PeriodPreset;
  kind: string;
  hub: string;
  minWeight: number;
}

export const EMPTY_NETWORK: NetworkState = { period: "", kind: "", hub: "", minWeight: 1 };

export function parseNetwork(search: string): NetworkState {
  const p = new URLSearchParams(search);
  const rawPeriod = p.get("period") || "";
  const period: PeriodPreset = rawPeriod === "1933-1945" || rawPeriod === "1945-1955" ? rawPeriod : "";
  const minW = Math.max(1, Number(p.get("min") || "1") || 1);
  return {
    period,
    kind: p.get("kind") || "",
    hub: p.get("hub") || "",
    minWeight: minW,
  };
}

export function networkUrl(s: NetworkState): string {
  const p = new URLSearchParams();
  if (s.period) p.set("period", s.period);
  if (s.kind) p.set("kind", s.kind);
  if (s.hub) p.set("hub", s.hub);
  if (s.minWeight > 1) p.set("min", String(s.minWeight));
  const q = p.toString();
  return q ? `${NETWORK_PATH}?${q}` : NETWORK_PATH;
}

export function periodBounds(period: PeriodPreset): { y0?: number; y1?: number } {
  if (period === "1933-1945") return { y0: 1933, y1: 1945 };
  if (period === "1945-1955") return { y0: 1945, y1: 1955 };
  return {};
}

export interface PlacedNode extends NetworkNode {
  col: number;
  x: number;
  y: number;
}

export interface PlacedEdge extends NetworkEdge {
  sourceName: string;
  targetName: string;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  strokeWidth: number;
}

export interface NetworkDiagram {
  width: number;
  height: number;
  columns: { label: string; x: number }[];
  nodes: PlacedNode[];
  edges: PlacedEdge[];
}

const COLUMN_DEFS = [
  { label: "Towns & origins", x: 130 },
  { label: "Depots & sites", x: 385 },
  { label: "Collecting points", x: 640 },
  { label: "Museums & holders", x: 895 },
];

function columnOf(kind: string): number {
  if (kind === "depot" || kind === "site") return 1;
  if (kind === "collecting") return 2;
  if (kind === "museum") return 3;
  return 0;
}

/** Arrange top active nodes and edges into four clean, non-overlapping vertical columns. */
export function layoutCorridors(
  nodes: NetworkNode[],
  edges: NetworkEdge[],
  opts: { hub?: string; minWeight?: number; maxNodesPerCol?: number } = {},
): NetworkDiagram {
  const minW = Math.max(1, opts.minWeight ?? 1);
  const hub = opts.hub || "";
  const filteredEdges = edges.filter(
    e => e.weight >= minW && (!hub || e.source === hub || e.target === hub),
  );

  const activeIds = new Set<string>();
  for (const e of filteredEdges) {
    activeIds.add(e.source);
    activeIds.add(e.target);
  }
  const candidateNodes = filteredEdges.length > 0
    ? nodes.filter(n => activeIds.has(n.id))
    : nodes.slice(0, 16);

  const maxPerCol = opts.maxNodesPerCol ?? 7;
  const buckets: NetworkNode[][] = [[], [], [], []];
  for (const n of candidateNodes) {
    const c = columnOf(n.kind);
    if (buckets[c].length < maxPerCol) buckets[c].push(n);
  }

  const maxRows = Math.max(1, ...buckets.map(b => b.length));
  const rowGap = 54;
  const topPad = 56;
  const height = Math.max(240, topPad + maxRows * rowGap + 24);
  const width = 1040;

  const placed: PlacedNode[] = [];
  const byId = new Map<string, PlacedNode>();
  buckets.forEach((colNodes, col) => {
    const startY = topPad + ((maxRows - colNodes.length) * rowGap) / 2;
    colNodes.forEach((n, i) => {
      const pn: PlacedNode = { ...n, col, x: COLUMN_DEFS[col].x, y: Math.round(startY + i * rowGap) };
      placed.push(pn);
      byId.set(n.id, pn);
    });
  });

  const maxW = Math.max(1, ...filteredEdges.map(e => e.weight));
  const placedEdges: PlacedEdge[] = [];
  for (const e of filteredEdges) {
    const a = byId.get(e.source);
    const b = byId.get(e.target);
    if (!a || !b) continue;
    placedEdges.push({
      ...e,
      sourceName: a.name,
      targetName: b.name,
      x1: a.x,
      y1: a.y,
      x2: b.x,
      y2: b.y,
      strokeWidth: Number((1.4 + (e.weight / maxW) * 5.2).toFixed(2)),
    });
  }

  return { width, height, columns: COLUMN_DEFS, nodes: placed, edges: placedEdges };
}
