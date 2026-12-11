/**
 * Archival Actor & Dealer Dossier (/provenance/actor/<id>).
 * Presents source-attributed provenance claims, canonical authorities (ULAN/GND/ALIU),
 * chronological activity timeline, co-occurring actors and places, and linked works.
 */
import { useEffect, useState } from "react";
import { useLoad } from "../useLoad";
import {
  actorUrl,
  fmt,
  works,
  type ActorDossierAnswer,
} from "../provenanceWorks";
import { PvHeader } from "./PvHeader";
import { Empty, ListSkeleton, Problem } from "./parts";
import { fileUrl } from "./recordModel";
import { EMPTY_FIND, findUrl } from "./findModel";
import { NETWORK_PATH, placeUrl } from "./placesModel";
import { countryName } from "../provenanceWorks";
import { ASK_PATH } from "./askModel";
import "./find.css";

type ActorTab = "timeline" | "works" | "network";

const thumbUrl = (file: string) => `/api/atlas/provenance/images/${encodeURIComponent(file)}`;

const EVENT_LABELS: Record<string, string> = {
  purchase: "Purchase",
  seizure: "Seizure / Confiscation",
  intake: "Collecting-point intake",
  transfer: "Transfer",
  consignment: "Consignment",
  release: "Release",
  repatriation: "Repatriation",
  restitution: "Restitution",
  reported_loss: "Reported loss",
  decision: "Commission decision",
  archival_mention: "Archival mention",
  unknown: "Unspecified",
};

const ROLE_LABELS: Record<string, string> = {
  reported_owner: "Reported owner",
  presumed_owner: "Presumed owner",
  reported_injured_party: "Injured party (reported)",
  claimant: "Claimant",
  seller: "Seller",
  buyer: "Buyer",
  consignor: "Consignor",
  intermediary: "Dealer / Intermediary",
  custodian: "Custodian / Depot",
  sender: "Sender",
  recipient: "Recipient",
  issuing_body: "Issuing body",
  collection: "Collection",
  mentioned: "Mentioned",
  unknown: "Role unstated",
};

const DURESS_LABELS: Record<string, string> = {
  reported: "Duress reported",
  qualified: "Duress qualified",
  denied: "Duress denied",
  disputed: "Duress disputed",
};

export function ActorPage({ id }: { id: string }) {
  const [tab, setTab] = useState<ActorTab>("timeline");
  const load = useLoad<ActorDossierAnswer>(`actor|${id}`, s => works.actor(id, 120, s));
  const data = load.data;

  useEffect(() => {
    document.title = data ? `${data.actor.label} · Actor Dossier · Verso` : "Actor Dossier · Verso";
  }, [data]);

  const askHref = data
    ? `${ASK_PATH}?q=${encodeURIComponent(`What do the provenance records say about ${data.actor.label}?`)}`
    : ASK_PATH;
  const searchHref = data ? findUrl({ ...EMPTY_FIND, q: data.actor.label }) : findUrl(EMPTY_FIND);

  return (
    <div className="pv">
      <PvHeader current="find" />
      <main className="pv-main" id="pv-main">
        <div className="pv-actor-wrap">
          <nav className="pv-crumb" aria-label="Breadcrumb">
            <a href={findUrl(EMPTY_FIND)}>Explore</a>
            <span aria-hidden="true">·</span>
            <a href={`${NETWORK_PATH}?mode=actors`}>Actor network</a>
            <span aria-hidden="true">·</span>
            <span className="pv-mono-id">{id}</span>
          </nav>

          {load.error ? (
            <Problem what="this actor dossier" retry={load.retry} />
          ) : !data ? (
            <ListSkeleton />
          ) : (
            <>
              <header className="pv-actor-hero">
                <div>
                  <p className="pv-dossier-eyebrow">
                    {[
                      data.actor.entity_kind === "organization" ? "Organization / Agency" : data.actor.entity_kind === "person" ? "Person / Dealer" : "Provenance actor",
                      ...data.actor.kinds.map(k => k === "aliu_listed" ? "ALIU 1945–46 index" : k.replace(/_/g, " ")),
                    ].join(" · ")}
                  </p>
                  <h1 className="pv-dossier-title">{data.actor.label}</h1>
                  {data.stats.first_year && (
                    <p className="pv-meta">
                      Documented span: {data.stats.first_year}
                      {data.stats.last_year && data.stats.last_year !== data.stats.first_year ? `–${data.stats.last_year}` : ""}
                    </p>
                  )}
                </div>
                <div className="pv-dossier-bar">
                  <a className="pv-btn is-primary" href={searchHref}>Search all mentions</a>
                  <a className="pv-btn" href={askHref}>Ask Verso</a>
                  <a className="pv-btn" href={`${NETWORK_PATH}?mode=actors&focus=${encodeURIComponent(data.actor.id)}`}>View in network</a>
                </div>
              </header>

              {data.actor.aliu_notice && (
                <div className="pv-finding" role="note">
                  <b>ALIU 1945–46 index lead</b>
                  <span>{data.actor.aliu_notice}</span>
                </div>
              )}

              <p className="pv-quiet" style={{ marginTop: 0, marginBottom: "1rem", fontSize: "0.875rem" }}>
                {data.actor.disclaimer}
              </p>

              {/* Summary counters */}
              <div className="pv-actor-stats">
                <div className="pv-actor-stat">
                  <span className="pv-actor-stat-n">{fmt(data.stats.claims)}</span>
                  <span className="pv-actor-stat-l">Source-attributed claims</span>
                </div>
                <div className="pv-actor-stat">
                  <span className="pv-actor-stat-n">{fmt(data.stats.records)}</span>
                  <span className="pv-actor-stat-l">Archival records</span>
                </div>
                <div className="pv-actor-stat">
                  <span className="pv-actor-stat-n">{fmt(data.stats.co_actors)}</span>
                  <span className="pv-actor-stat-l">Co-occurring actors</span>
                </div>
                <div className="pv-actor-stat">
                  <span className="pv-actor-stat-n">{fmt(data.stats.places)}</span>
                  <span className="pv-actor-stat-l">Linked places</span>
                </div>
              </div>

              {/* Canonical external authorities + related variant actor records */}
              {(data.authorities.length > 0 || data.variants.length > 0) && (
                <div className="pv-actor-chips">
                  {data.authorities.map(a => (
                    a.uri ? (
                      <a
                        key={`${a.scheme}:${a.external_id}`}
                        className="pv-chip"
                        href={a.uri}
                        target="_blank"
                        rel="noreferrer noopener"
                        title={a.explanation || `${a.scheme.toUpperCase()} ${a.external_id}`}
                      >
                        {a.scheme.toUpperCase()}: {a.external_id} ↗
                      </a>
                    ) : (
                      <span key={`${a.scheme}:${a.external_id}`} className="pv-chip">
                        {a.scheme.toUpperCase()}: {a.external_id}
                      </span>
                    )
                  ))}
                  {data.variants.map(v => (
                    <a key={v.id} className="pv-chip" href={actorUrl(v.id)} title={`Related actor node: ${v.id}`}>
                      Also listed as: {v.id.split(":")[1] || "variant"}
                    </a>
                  ))}
                </div>
              )}

              {/* Breakdown chips by event kind & role */}
              {Object.keys(data.stats.by_event_kind).length > 0 && (
                <div className="pv-actor-chips">
                  {Object.entries(data.stats.by_event_kind).slice(0, 8).map(([k, n]) => (
                    <span key={k} className="pv-pill">
                      {EVENT_LABELS[k] || k} · {fmt(n)}
                    </span>
                  ))}
                  {Object.entries(data.stats.by_duress)
                    .filter(([k]) => k !== "unstated")
                    .map(([k, n]) => (
                      <span key={k} className="pv-pill is-warn">
                        {DURESS_LABELS[k] || k} · {fmt(n)}
                      </span>
                    ))}
                </div>
              )}

              {/* Single-row section tabs */}
              <div className="pv-dossier-tabs" role="tablist" aria-label="Actor dossier sections">
                <button
                  type="button"
                  role="tab"
                  aria-selected={tab === "timeline"}
                  className={`pv-dossier-tab${tab === "timeline" ? " is-on" : ""}`}
                  onClick={() => setTab("timeline")}
                >
                  Chronological claims ({fmt(data.timeline.length)})
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={tab === "works"}
                  className={`pv-dossier-tab${tab === "works" ? " is-on" : ""}`}
                  onClick={() => setTab("works")}
                >
                  Attributed records ({fmt(data.works.length)})
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={tab === "network"}
                  className={`pv-dossier-tab${tab === "network" ? " is-on" : ""}`}
                  onClick={() => setTab("network")}
                >
                  Co-occurring actors &amp; places ({fmt(data.co_actors.length + data.places.length)})
                </button>
              </div>

              {tab === "timeline" && (
                <section aria-label="Chronological provenance claims">
                  {data.timeline.length === 0 ? (
                    <Empty
                      title="No event claims recorded yet"
                      text="This actor appears in Verso's authority index without parsed event claims."
                      actions={[{ label: "Search all mentions", href: searchHref }]}
                    />
                  ) : (
                    <div className="pv-scroll">
                      <table className="pv-plain pv-wide">
                        <thead>
                          <tr>
                            <th style={{ width: "8rem" }}>Date</th>
                            <th style={{ width: "13rem" }}>Event &amp; role</th>
                            <th>Archival record</th>
                            <th>Source excerpt</th>
                          </tr>
                        </thead>
                        <tbody>
                          {data.timeline.map(ev => (
                            <tr key={`${ev.event_id}:${ev.role}`}>
                              <td className="pv-mono-id">
                                {ev.date_words || (ev.y0 ? (ev.y1 && ev.y1 !== ev.y0 ? `${ev.y0}–${ev.y1}` : String(ev.y0)) : "Undated")}
                              </td>
                              <td>
                                <strong>{EVENT_LABELS[ev.kind] || ev.kind}</strong>
                                <div className="pv-meta">{ROLE_LABELS[ev.role] || ev.role}</div>
                                {ev.duress && ev.duress !== "unstated" && (
                                  <span className="pv-pill is-warn" style={{ marginTop: "0.25rem", display: "inline-block" }}>
                                    {DURESS_LABELS[ev.duress] || ev.duress}
                                  </span>
                                )}
                              </td>
                              <td>
                                <a className="pv-strong" href={fileUrl(ev.record_id)}>{ev.record_title}</a>
                                {ev.record_artist && <div className="pv-meta">{ev.record_artist}</div>}
                                <div className="pv-meta">{ev.record_kind_label} · <span className="pv-mono-id">{ev.record_id}</span></div>
                              </td>
                              <td className="pv-actor-excerpt">
                                {ev.excerpt || ev.written || "—"}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </section>
              )}

              {tab === "works" && (
                <section aria-label="Attributed records">
                  {data.works.length === 0 ? (
                    <Empty title="No linked records" text="Try searching full provenance text for broader mentions." actions={[{ label: "Search mentions", href: searchHref }]} />
                  ) : (
                    <div className="pv-vis-grid">
                      {data.works.map(w => (
                        <article key={w.id} className="pv-vis-card">
                          <a className="pv-vis-thumb" href={fileUrl(w.id)}>
                            {w.picture ? (
                              <img src={thumbUrl(w.picture)} alt={w.title} loading="lazy" />
                            ) : (
                              <span className="pv-vis-noimg">No scan</span>
                            )}
                          </a>
                          <div className="pv-vis-card-body">
                            <a className="pv-strong pv-vis-title" href={fileUrl(w.id)}>{w.title}</a>
                            {w.artist && <div className="pv-meta">{w.artist}</div>}
                            <div className="pv-meta">{w.kind_label} · <span className="pv-mono-id">{w.id}</span></div>
                          </div>
                        </article>
                      ))}
                    </div>
                  )}
                </section>
              )}

              {tab === "network" && (
                <section className="pv-actor-net-grid" aria-label="Co-occurring actors and places">
                  <div>
                    <h2 className="pv-h3">Co-occurring actors<span className="pv-h2n">{fmt(data.co_actors.length)}</span></h2>
                    {data.co_actors.length === 0 ? (
                      <p className="pv-quiet">No co-occurring actors recorded on shared claims.</p>
                    ) : (
                      <table className="pv-plain pv-wide">
                        <thead><tr><th>Actor</th><th className="pv-num">Shared records</th></tr></thead>
                        <tbody>
                          {data.co_actors.map(c => (
                            <tr key={c.id}>
                              <td><a className="pv-strong" href={actorUrl(c.id)}>{c.label}</a></td>
                              <td className="pv-num">{fmt(c.shared_records)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    )}
                  </div>
                  <div>
                    <h2 className="pv-h3">Linked places<span className="pv-h2n">{fmt(data.places.length)}</span></h2>
                    {data.places.length === 0 ? (
                      <p className="pv-quiet">No geocoded provenance stops linked to this actor's records.</p>
                    ) : (
                      <table className="pv-plain pv-wide">
                        <thead><tr><th>Place</th><th className="pv-num">Records</th></tr></thead>
                        <tbody>
                          {data.places.map(p => (
                            <tr key={p.id}>
                              <td>
                                <a className="pv-strong" href={placeUrl(p.id)}>{p.name}</a>
                                {p.country && <span className="pv-meta"> · {countryName(p.country)}</span>}
                              </td>
                              <td className="pv-num">{fmt(p.records)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    )}
                  </div>
                </section>
              )}
            </>
          )}
        </div>
      </main>
    </div>
  );
}
