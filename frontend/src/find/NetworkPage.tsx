/**
 * Wartime Movement Network (/provenance/network): visualizes directed place-to-place corridors
 * computed from consecutive documented stops (GET /api/atlas/provenance/network).
 * Undocumented gaps are never bridged into fabricated routes.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLoad } from "../useLoad";
import { countryName, fmt, works, type NetworkAnswer } from "../provenanceWorks";
import { EMPTY_FIND, findUrl } from "./findModel";
import {
  EMPTY_NETWORK,
  layoutCorridors,
  networkUrl,
  parseNetwork,
  periodBounds,
  type NetworkState,
  type PeriodPreset,
} from "./networkModel";
import { Empty, Filters, ListHead, ListSkeleton, Problem, Tabs } from "./parts";
import { placeUrl, typeOne } from "./placesModel";
import { PvHeader } from "./PvHeader";
import { fileUrl } from "./recordModel";
import { NAV_EVENT } from "./router";
import "./find.css";

const PERIOD_TABS: { key: PeriodPreset; label: string }[] = [
  { key: "1933-1945", label: "1933–1945" },
  { key: "1945-1955", label: "1945–1955" },
];

const KIND_CHOICES: { key: string; label: string }[] = [
  { key: "", label: "All records" },
  { key: "card", label: "Property cards" },
  { key: "museum", label: "Museums" },
  { key: "notice", label: "French notices" },
  { key: "err_card", label: "ERR cards" },
];

export function NetworkPage() {
  const [state, setState] = useState<NetworkState>(() => parseNetwork(location.search));
  const stateRef = useRef(state);
  useEffect(() => { document.title = "Movement network · Verso"; }, []);

  const go = useCallback((next: Partial<NetworkState>, push = true) => {
    const target: NetworkState = { ...stateRef.current, ...next };
    stateRef.current = target;
    if (push) history.pushState(null, "", networkUrl(target));
    else history.replaceState(null, "", networkUrl(target));
    setState(target);
  }, []);

  useEffect(() => {
    const sync = () => {
      stateRef.current = parseNetwork(location.search);
      setState(stateRef.current);
    };
    addEventListener("popstate", sync);
    addEventListener(NAV_EVENT, sync);
    return () => {
      removeEventListener("popstate", sync);
      removeEventListener(NAV_EVENT, sync);
    };
  }, []);

  const bounds = periodBounds(state.period);
  const net = useLoad<NetworkAnswer>(
    `prov-net-${state.period}-${state.kind}`,
    s => works.network({ y0: bounds.y0, y1: bounds.y1, kind: state.kind || undefined, limit: 80 }, s),
  );

  const nodes = useMemo(() => net.data?.nodes ?? [], [net.data]);
  const edges = useMemo(() => net.data?.edges ?? [], [net.data]);
  const nodeMap = useMemo(() => new Map(nodes.map(n => [n.id, n])), [nodes]);

  const diagram = useMemo(
    () => layoutCorridors(nodes, edges, { hub: state.hub, minWeight: state.minWeight }),
    [nodes, edges, state.hub, state.minWeight],
  );

  const visibleEdges = useMemo(
    () => edges.filter(e => e.weight >= state.minWeight && (!state.hub || e.source === state.hub || e.target === state.hub)),
    [edges, state.hub, state.minWeight],
  );

  const selectedHub = state.hub ? nodeMap.get(state.hub) : undefined;
  const activeCount = (state.kind ? 1 : 0) + (state.hub ? 1 : 0) + (state.minWeight > 1 ? 1 : 0);

  return (
    <div className="pv">
      <PvHeader current="network" />
      <main className="pv-main pv-page" id="pv-main">
        <ListHead
          title="Wartime movement network"
          line={
            net.error
              ? "Couldn’t load the movement network."
              : !net.data
                ? "Loading…"
                : `${fmt(net.data.summary.nodes)} places · ${fmt(visibleEdges.length)} documented corridors · ${fmt(net.data.summary.records)} records`
          }
        >
          <a className="pv-btn" href="/provenance/find?view=map">Geographic map</a>
        </ListHead>

        <Tabs
          label="Period"
          tabs={PERIOD_TABS.map(t => ({ key: t.key, label: t.label }))}
          current={state.period}
          hrefOf={k => networkUrl({ ...state, period: k as PeriodPreset })}
          onPick={k => go({ period: k as PeriodPreset })}
        />

        <Filters set={activeCount} onClearAll={() => go({ kind: "", hub: "", minWeight: 1 })}>
          <div className="pv-seg pv-seg-words" role="group" aria-label="Record kind">
            {KIND_CHOICES.map(c => (
              <button
                key={c.key || "all"}
                type="button"
                aria-pressed={state.kind === c.key}
                onClick={() => go({ kind: c.key })}
              >
                {c.label}
              </button>
            ))}
          </div>
          <label className="pv-net-min">
            <span>Min works</span>
            <input
              type="number"
              min={1}
              max={500}
              value={state.minWeight}
              onChange={e => go({ minWeight: Math.max(1, Number(e.target.value) || 1) })}
            />
          </label>
          {selectedHub && (
            <button type="button" className="pv-chip is-on" onClick={() => go({ hub: "" })}>
              Hub: {selectedHub.name} ×
            </button>
          )}
        </Filters>

        {net.error ? (
          <Problem what="the movement network" retry={net.retry} />
        ) : !net.data ? (
          <ListSkeleton />
        ) : visibleEdges.length === 0 ? (
          <Empty
            title="No documented corridors match"
            text="Try widening the year window, lowering the minimum works count, or clearing the hub filter."
            actions={[{ label: "Reset filters", onClick: () => go(EMPTY_NETWORK) }]}
          />
        ) : (
          <div className="pv-read-page">
            <div className="pv-net-card">
              <div className="pv-net-scroll">
                <svg
                  className="pv-net-svg"
                  viewBox={`0 0 ${diagram.width} ${diagram.height}`}
                  role="img"
                  aria-label="Directed movement network between towns, depots, collecting points, and museums"
                >
                  <defs>
                    <marker id="pv-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
                      <path d="M 0 1 L 10 5 L 0 9 z" fill="#1d4f7c" fillOpacity="0.55" />
                    </marker>
                  </defs>
                  {diagram.columns.map(col => (
                    <text key={col.label} x={col.x} y={24} textAnchor="middle" className="pv-net-col-head">
                      {col.label}
                    </text>
                  ))}
                  {diagram.edges.map(e => {
                    const dx = (e.x2 - e.x1) * 0.48;
                    const d = e.x1 === e.x2
                      ? `M ${e.x1} ${e.y1} C ${e.x1 + 70} ${e.y1}, ${e.x2 + 70} ${e.y2}, ${e.x2} ${e.y2}`
                      : `M ${e.x1 + 8} ${e.y1} C ${e.x1 + dx} ${e.y1}, ${e.x2 - dx} ${e.y2}, ${e.x2 - 12} ${e.y2}`;
                    return (
                      <path
                        key={`${e.source}-${e.target}`}
                        d={d}
                        fill="none"
                        stroke="#1d4f7c"
                        strokeOpacity={state.hub ? 0.65 : 0.32}
                        strokeWidth={e.strokeWidth}
                        markerEnd="url(#pv-arrow)"
                      >
                        <title>{`${e.sourceName} → ${e.targetName}: ${fmt(e.weight)} records`}</title>
                      </path>
                    );
                  })}
                  {diagram.nodes.map(n => {
                    const active = state.hub === n.id;
                    return (
                      <g
                        key={n.id}
                        className="pv-net-node"
                        onClick={() => go({ hub: active ? "" : n.id })}
                        role="button"
                        tabIndex={0}
                        onKeyDown={ev => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); go({ hub: active ? "" : n.id }); } }}
                      >
                        <circle
                          cx={n.x}
                          cy={n.y}
                          r={active ? 9 : 6.5}
                          fill={active ? "#2f6fde" : "#1d4f7c"}
                          stroke="#ffffff"
                          strokeWidth="2"
                        />
                        <text x={n.x} y={n.y + 20} textAnchor="middle" className={active ? "pv-net-label is-on" : "pv-net-label"}>
                          {n.name.length > 26 ? `${n.name.slice(0, 24)}…` : n.name} ({fmt(n.records)})
                        </text>
                        <title>{`${n.name} (${typeOne(n.kind)}) — ${fmt(n.in_weight)} inbound, ${fmt(n.out_weight)} outbound`}</title>
                      </g>
                    );
                  })}
                </svg>
              </div>
              <p className="pv-meta pv-net-note">
                Only consecutive placed stops within the same record are connected. Undocumented wartime gaps are never bridged into fabricated edges. Click any hub to isolate its inbound and outbound corridors.
              </p>
            </div>

            <div className="pv-two">
              <section aria-labelledby="net-corridors">
                <h2 id="net-corridors">Top movement corridors ({fmt(visibleEdges.length)})</h2>
                <div className="pv-scroll">
                  <table className="pv-plain pv-wide">
                    <thead>
                      <tr>
                        <th>From</th>
                        <th>To</th>
                        <th className="pv-num">Records</th>
                        <th>Sample files</th>
                      </tr>
                    </thead>
                    <tbody>
                      {visibleEdges.slice(0, 40).map(e => {
                        const src = nodeMap.get(e.source);
                        const dst = nodeMap.get(e.target);
                        return (
                          <tr key={`${e.source}-${e.target}`}>
                            <td>
                              <button type="button" className="pv-link pv-link-flush pv-net-place-btn" onClick={() => go({ hub: e.source })}>
                                {src?.name ?? e.source}
                              </button>
                            </td>
                            <td>
                              <button type="button" className="pv-link pv-link-flush pv-net-place-btn" onClick={() => go({ hub: e.target })}>
                                {dst?.name ?? e.target}
                              </button>
                            </td>
                            <td className="pv-num">{fmt(e.weight)}</td>
                            <td className="pv-net-files">
                              {e.sample_records.slice(0, 3).map(rid => (
                                <a key={rid} href={fileUrl(rid)}>{rid}</a>
                              ))}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </section>

              <section aria-labelledby="net-hubs">
                <h2 id="net-hubs">Top hubs ({fmt(nodes.length)})</h2>
                <div className="pv-scroll">
                  <table className="pv-plain pv-wide">
                    <thead>
                      <tr>
                        <th>Place</th>
                        <th>Type</th>
                        <th className="pv-num">In</th>
                        <th className="pv-num">Out</th>
                        <th className="pv-num">Works</th>
                      </tr>
                    </thead>
                    <tbody>
                      {nodes.slice(0, 30).map(n => (
                        <tr key={n.id} className={state.hub === n.id ? "is-cur" : undefined}>
                          <td className="pv-title">
                            <a href={placeUrl(n.id)}>{n.name}</a>
                            <small>{countryName(n.country)}</small>
                          </td>
                          <td>{typeOne(n.kind)}</td>
                          <td className="pv-num">{fmt(n.in_weight)}</td>
                          <td className="pv-num">{fmt(n.out_weight)}</td>
                          <td className="pv-num">
                            <a href={findUrl({ ...EMPTY_FIND, at: n.id })}>{fmt(n.records)}</a>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            </div>
          </div>
        )}
      </main>
    </div>
  );
}
