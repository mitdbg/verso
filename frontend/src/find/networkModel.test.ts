import { describe, expect, it } from "vitest";
import { layoutCorridors, networkUrl, parseNetwork, periodBounds } from "./networkModel";
import type { NetworkEdge, NetworkNode } from "../provenanceWorks";

const NODES: NetworkNode[] = [
  { id: "p:paris", name: "Paris", kind: "town", country: "FR", lat: 48.85, lon: 2.35, records: 120, in_weight: 10, out_weight: 90 },
  { id: "p:aussee", name: "Alt Aussee", kind: "depot", country: "AT", lat: 47.64, lon: 13.76, records: 80, in_weight: 60, out_weight: 70 },
  { id: "p:munich", name: "Munich CCP", kind: "collecting", country: "DE", lat: 48.14, lon: 11.57, records: 150, in_weight: 110, out_weight: 95 },
  { id: "p:louvre", name: "Louvre", kind: "museum", country: "FR", lat: 48.86, lon: 2.33, records: 40, in_weight: 35, out_weight: 0 },
];

const EDGES: NetworkEdge[] = [
  { source: "p:paris", target: "p:aussee", weight: 50, sample_records: ["card:1"] },
  { source: "p:aussee", target: "p:munich", weight: 70, sample_records: ["card:1", "card:2"] },
  { source: "p:munich", target: "p:louvre", weight: 35, sample_records: ["notice:MNR1"] },
];

describe("networkModel", () => {
  it("parses and serializes URL state cleanly", () => {
    const s = parseNetwork("?period=1933-1945&kind=card&hub=p%3Amunich&min=5");
    expect(s).toEqual({ period: "1933-1945", kind: "card", hub: "p:munich", minWeight: 5 });
    expect(networkUrl(s)).toBe("/provenance/network?period=1933-1945&kind=card&hub=p%3Amunich&min=5");
    expect(periodBounds("1933-1945")).toEqual({ y0: 1933, y1: 1945 });
  });

  it("assigns nodes into four ordered columns and scales corridor stroke widths", () => {
    const d = layoutCorridors(NODES, EDGES);
    expect(d.nodes).toHaveLength(4);
    expect(d.edges).toHaveLength(3);
    const byId = new Map(d.nodes.map(n => [n.id, n]));
    expect(byId.get("p:paris")?.col).toBe(0);
    expect(byId.get("p:aussee")?.col).toBe(1);
    expect(byId.get("p:munich")?.col).toBe(2);
    expect(byId.get("p:louvre")?.col).toBe(3);
    expect(d.edges[1].strokeWidth).toBeGreaterThan(d.edges[2].strokeWidth);
  });

  it("filters corridors by selected hub and minWeight", () => {
    const d = layoutCorridors(NODES, EDGES, { hub: "p:munich", minWeight: 40 });
    expect(d.edges.map(e => `${e.source}->${e.target}`)).toEqual(["p:aussee->p:munich"]);
  });
});
