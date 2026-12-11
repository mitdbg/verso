/**
 * Wartime Movement Network (/provenance/network): visualizes directed place-to-place corridors
 * computed from consecutive documented stops (GET /api/atlas/provenance/network).
 * Undocumented gaps are never bridged into fabricated routes.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLoad } from "../useLoad";
import { countryName, fmt, works, type ActorNetworkAnswer, type NetworkAnswer } from "../provenanceWorks";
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
import { Empty, ExploreSwitch, Filters, ListHead, ListSkeleton, Problem, Tabs } from "./parts";
import { actorUrl, placeUrl, typeOne } from "./placesModel";
import { PvHeader } from "./PvHeader";
import { fileUrl } from "./recordModel";
import { NAV_EVENT } from "./router";
import { TimelineReplay } from "./TimelineReplay";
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

const ACTOR_SOURCES: { key: string; label: string }[] = [
  { key: "", label: "All sources" },
  { key: "err_card", label: "ERR Jeu de Paume" },
  { key: "card", label: "Munich / CCP cards" },
  { key: "dhm_linz", label: "DHM Linz" },
  { key: "goering_record", label: "DHM Göring" },
  { key: "notice", label: "French MNR" },
  { key: "ruling", label: "Commission rulings" },
];

const ACTOR_ROLES: { key: string; label: string }[] = [
  { key: "", label: "All roles" },
  { key: "reported_owner", label: "Reported owner" },
  { key: "collection", label: "Collection" },
  { key: "presumed_owner", label: "Presumed owner" },
  { key: "site", label: "Intake site" },
  { key: "destination", label: "Transfer destination" },
  { key: "custodian", label: "Custodian / depot" },
  { key: "recipient", label: "Repatriation recipient" },
  { key: "seller", label: "Seller" },
  { key: "intermediary", label: "Intermediary" },
  { key: "issuing_body", label: "Issuing body" },
  { key: "mentioned", label: "ALIU index mention" },
];

const ROLE_LABELS: Record<string, string> = Object.fromEntries(ACTOR_ROLES.filter(r => r.key).map(r => [r.key, r.label]));

export function NetworkPage() {
  const [state, setState] = useState<NetworkState>(() => parseNetwork(location.search));
  const [mode, setMode] = useState<"places" | "actors">(() =>
    new URLSearchParams(location.search).get("mode") === "actors" ? "actors" : "places",
  );
  const [actorSource, setActorSource] = useState("err_card");
  const [actorRole, setActorRole] = useState("");
  const [actorQuery, setActorQuery] = useState("");
  const [actorFocus, setActorFocus] = useState("");
  const [replayRange, setReplayRange] = useState<[number, number] | null>(null);
  const stateRef = useRef(state);
  useEffect(() => { document.title = mode === "actors" ? "Human trail & ERR network · Verso" : "Movement network · Verso"; }, [mode]);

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
      setMode(new URLSearchParams(location.search).get("mode") === "actors" ? "actors" : "places");
    };
    addEventListener("popstate", sync);
    addEventListener(NAV_EVENT, sync);
    return () => {
      removeEventListener("popstate", sync);
      removeEventListener(NAV_EVENT, sync);
    };
  }, []);

  const bounds = periodBounds(state.period);
  const activeY0 = replayRange ? replayRange[0] : bounds.y0;
  const activeY1 = replayRange ? replayRange[1] : bounds.y1;
  const net = useLoad<NetworkAnswer>(
    mode === "places" ? `prov-net-${activeY0}-${activeY1}-${state.kind}-${state.hub}` : null,
    s => works.network({ y0: activeY0, y1: activeY1, kind: state.kind || undefined, focus: state.hub || undefined, limit: 80 }, s),
  );
  const actorNet = useLoad<ActorNetworkAnswer>(
    mode === "actors" ? `prov-actors-${actorSource}-${actorRole}-${actorQuery}-${actorFocus}` : null,
    s =>
      works.actorNetwork(
        {
          source: actorSource || undefined,
          role: actorRole || undefined,
          q: actorQuery || undefined,
          focus: actorFocus || undefined,
          limit: 60,
        },
        s,
      ),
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
      <PvHeader
        current="network"
        search={
          mode === "actors"
            ? { q: actorQuery, what: "actors & collections", hint: "Rothschild, Kann, Jeu de Paume, Haberstock...", onLive: words => setActorQuery(words) }
            : undefined
        }
      />
      <main className="pv-main pv-page" id="pv-main">
        <ListHead
          title="Explore"
          line={
            mode === "actors"
              ? actorNet.error
                ? "Couldn’t load the actor network."
                : !actorNet.data
                  ? "Loading…"
                  : `Human trail & ERR network · ${fmt(actorNet.data.summary.actors)} actors & collections · ${fmt(actorNet.data.summary.events)} source-attributed claims · ${fmt(actorNet.data.summary.records)} records`
              : net.error
                ? "Couldn’t load the movement network."
                : !net.data
                  ? "Loading…"
                  : `Wartime movement corridors · ${fmt(net.data.summary.nodes)} places · ${fmt(visibleEdges.length)} documented corridors · ${fmt(net.data.summary.records)} records`
          }
        >
          <div className="pv-seg pv-seg-words" role="tablist" aria-label="Network view">
            <button
              type="button"
              role="tab"
              aria-selected={mode === "places"}
              aria-pressed={mode === "places"}
              onClick={() => setMode("places")}
            >
              Places &amp; depots
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === "actors"}
              aria-pressed={mode === "actors"}
              onClick={() => setMode("actors")}
            >
              Human trail (Actors &amp; ERR)
            </button>
          </div>
          <ExploreSwitch current="network" />
        </ListHead>

        {mode === "actors" ? (
          <div className="pv-read-page">
            <div className="pv-lead" role="note">
              <b>Source-attributed claims</b>
              <span>{actorNet.data?.summary.disclaimer || "Roles reflect original archival wording and never imply wrongdoing or legal ownership."}</span>
            </div>

            <div className="pv-subfilter-row" role="group" aria-label="Archival source">
              {ACTOR_SOURCES.map(src => (
                <button
                  key={src.key || "all"}
                  type="button"
                  className={`pv-inline-filter${actorSource === src.key ? " is-on" : ""}`}
                  onClick={() => { setActorSource(src.key); setActorFocus(""); }}
                >
                  {src.label}
                </button>
              ))}
            </div>

            <div className="pv-actor-controls">
              <label className="pv-net-min">
                <span>Role</span>
                <select value={actorRole} onChange={e => setActorRole(e.target.value)}>
                  {ACTOR_ROLES.map(r => (
                    <option key={r.key || "all"} value={r.key}>{r.label}</option>
                  ))}
                </select>
              </label>
              {actorFocus && (
                <button type="button" className="pv-chip is-on" onClick={() => setActorFocus("")}>
                  Focus: {actorNet.data?.focus_actor?.label || actorFocus} ×
                </button>
              )}
            </div>

            {actorNet.error ? (
              <Problem what="the actor network" retry={actorNet.retry} />
            ) : !actorNet.data ? (
              <ListSkeleton />
            ) : actorNet.data.actors.length === 0 ? (
              <Empty
                title="No actors match"
                text="Try switching archival source, clearing the role filter, or broadening the search."
                actions={[{ label: "Show all sources", onClick: () => { setActorSource(""); setActorRole(""); setActorQuery(""); setActorFocus(""); } }]}
              />
            ) : (
              <div className="pv-two">
                <section aria-labelledby="actor-hubs">
                  <h2 id="actor-hubs">Documented actors, collections &amp; agencies ({fmt(actorNet.data.actors.length)})</h2>
                  <div className="pv-scroll">
                    <table className="pv-plain pv-wide">
                      <thead>
                        <tr>
                          <th>Name</th>
                          <th>Roles as stated</th>
                          <th className="pv-num">Records</th>
                          <th className="pv-num">Claims</th>
                        </tr>
                      </thead>
                      <tbody>
                        {actorNet.data.actors.map(a => (
                          <tr key={a.id} className={actorFocus === a.id ? "is-cur" : undefined}>
                            <td className="pv-title">
                              <button
                                type="button"
                                className="pv-link pv-link-flush pv-net-place-btn"
                                onClick={() => setActorFocus(actorFocus === a.id ? "" : a.id)}
                              >
                                {a.label}
                              </button>
                              <small>
                                {[
                                  a.entity_kind !== "unknown" ? a.entity_kind : "",
                                  ...a.kinds.map(k => (k === "aliu_listed" ? "named in ALIU 1945–46 index" : k)),
                                ].filter(Boolean).join(" · ")}
                              </small>
                            </td>
                            <td className="pv-quiet">{a.roles.map(r => ROLE_LABELS[r] || r.replace(/_/g, " ")).join(", ")}</td>
                            <td className="pv-num">{fmt(a.record_count)}</td>
                            <td className="pv-num">{fmt(a.event_count)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </section>

                <section aria-labelledby="actor-detail">
                  {actorNet.data.focus_actor ? (
                    <>
                      <h2 id="actor-detail" style={{ display: "flex", alignItems: "center", gap: "0.75rem", flexWrap: "wrap" }}>
                        <span>
                          Event claims for {actorNet.data.focus_actor.label}
                          <span className="pv-h2n">{fmt(actorNet.data.focus_events.length)} shown</span>
                        </span>
                        <a className="pv-btn pv-btn-sm" href={actorUrl(actorNet.data.focus_actor.id)}>
                          Open full dossier →
                        </a>
                      </h2>
                      <div className="pv-scroll">
                        <table className="pv-plain pv-wide">
                          <thead>
                            <tr>
                              <th>Event &amp; role</th>
                              <th>Record / subject</th>
                              <th>Date</th>
                            </tr>
                          </thead>
                          <tbody>
                            {actorNet.data.focus_events.map(ev => (
                              <tr key={`${ev.event_id}:${ev.role}`}>
                                <td>
                                  <span className="pv-tag">{ev.kind.replace(/_/g, " ")}</span>{" "}
                                  <span className="pv-quiet">{ROLE_LABELS[ev.role] || ev.role.replace(/_/g, " ")}</span>
                                  {ev.duress !== "unstated" && (
                                    <> <span className="pv-badge is-differ">Duress: {ev.duress}</span></>
                                  )}
                                  <small>{ev.written}</small>
                                </td>
                                <td>
                                  <a className="pv-strong" href={fileUrl(ev.record_id)}>{ev.record_title}</a>
                                  <small>{[ev.source_family, ev.unit !== "object" ? `unit: ${ev.unit}` : ""].filter(Boolean).join(" · ")}</small>
                                </td>
                                <td className="pv-quiet">{ev.date_words || <span className="pv-none">—</span>}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </>
                  ) : (
                    <>
                      <h2 id="actor-detail">Co-documented on the same archival records ({fmt(actorNet.data.edges.length)})</h2>
                      <p className="pv-meta" style={{ marginBottom: 10 }}>
                        Select any actor on the left to inspect its source-attributed event claims. Links below reflect co-occurrence on the same archival records only.
                      </p>
                      <div className="pv-scroll">
                        <table className="pv-plain pv-wide">
                          <thead>
                            <tr>
                              <th>Actor / collection</th>
                              <th>Co-documented with</th>
                              <th className="pv-num">Records</th>
                            </tr>
                          </thead>
                          <tbody>
                            {actorNet.data.edges.slice(0, 35).map(e => {
                              const aName = actorNet.data!.actors.find(x => x.id === e.source)?.label || e.source;
                              const bName = actorNet.data!.actors.find(x => x.id === e.target)?.label || e.target;
                              return (
                                <tr key={`${e.source}-${e.target}`}>
                                  <td>
                                    <button type="button" className="pv-link pv-link-flush pv-net-place-btn" onClick={() => setActorFocus(e.source)}>
                                      {aName}
                                    </button>
                                  </td>
                                  <td>
                                    <button type="button" className="pv-link pv-link-flush pv-net-place-btn" onClick={() => setActorFocus(e.target)}>
                                      {bName}
                                    </button>
                                  </td>
                                  <td className="pv-num">{fmt(e.record_count)}</td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    </>
                  )}
                </section>
              </div>
            )}
          </div>
        ) : (
          <>
        <Tabs
          label="Period"
          tabs={PERIOD_TABS.map(t => ({ key: t.key, label: t.label }))}
          current={state.period}
          hrefOf={k => networkUrl({ ...state, period: k as PeriodPreset })}
          onPick={k => { setReplayRange(null); go({ period: k as PeriodPreset }); }}
        />

        <TimelineReplay
          from={replayRange ? replayRange[0] : null}
          to={replayRange ? replayRange[1] : null}
          onChange={(y0, y1) => setReplayRange([y0, y1])}
          onReset={() => setReplayRange(null)}
          caption="Consecutive documented movement corridors only — undocumented gaps are never bridged."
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
            <span>Min records</span>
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
                      <path d="M 0 1 L 10 5 L 0 9 z" fill="#3f3f46" fillOpacity="0.65" />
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
                        stroke={state.hub ? "#1e3a5f" : "#3f3f46"}
                        strokeOpacity={state.hub ? 0.68 : 0.3}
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
                          r={active ? 8.5 : 6}
                          fill={active ? "#1e3a5f" : "#111113"}
                          stroke="#ffffff"
                          strokeWidth="2"
                        />
                        <text x={n.x} y={n.y + 20} textAnchor="middle" className={active ? "pv-net-label is-on" : "pv-net-label"}>
                          {(() => {
                            const short = n.name.replace(/Central Collecting Point/g, "CCP");
                            return short.length > 26 ? `${short.slice(0, 24)}…` : short;
                          })()} ({fmt(n.records)})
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
                        <th className="pv-num">Records</th>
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
          </>
        )}
      </main>
    </div>
  );
}
