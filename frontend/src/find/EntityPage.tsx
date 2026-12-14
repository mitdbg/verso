/**
 * Canonical Person & Organization Dossier (/provenance/entity/<person|organization>/<slug>).
 * Unifies Akmon's 154k Person and 8.5k Organization nodes with external authorities
 * (ULAN, Austrian Lexikon, GND), attributed or held records, owned collections,
 * conducted auction sales, archival fonds, associates, and source-attributed event claims.
 */
import { useEffect, useState } from "react";
import { useLoad } from "../useLoad";
import {
  countryName,
  fmt,
  works,
  type EntityDossierAnswer,
  type OntologyRecordSummary,
} from "../provenanceWorks";
import { PvHeader } from "./PvHeader";
import { Empty, Foot, ListSkeleton, Problem } from "./parts";
import { imageSrc } from "./compareModel";
import { EMPTY_FIND, findUrl } from "./findModel";
import { actorUrl, collectionUrl, entityUrl, NETWORK_PATH, placeUrl, saleUrl } from "./placesModel";
import { fileUrl } from "./recordModel";
import { ASK_PATH } from "./askModel";
import "./find.css";

const ORG_KIND_LABELS: Record<string, string> = {
  museum: "Museum",
  archive: "Archive",
  gallery: "Dealer / Gallery",
  auction_house: "Auction house",
  bank: "Bank / Custodian",
  shipper: "Shipper / Storage",
  wartime_agency: "Wartime agency",
  restitution_body: "Restitution body",
  other: "Organization",
};

function thumbOf(r: OntologyRecordSummary): string {
  if (r.picture_file || r.picture_url) {
    return imageSrc({ file: r.picture_file || undefined, url: r.picture_url || undefined, caption: r.title, rights: "", source: "" });
  }
  return "";
}

export function EntityPage({ type, slug }: { type: "person" | "organization"; slug: string }) {
  const [page, setPage] = useState(1);
  const [tab, setTab] = useState<"records" | "events" | "structure" | null>(null);
  const limit = 50;
  const offset = (page - 1) * limit;

  const load = useLoad<EntityDossierAnswer>(
    `entity|${type}|${slug}|${offset}`,
    s => works.entity(type, slug, { offset, limit }, s),
  );
  const data = load.data;

  useEffect(() => {
    setTab(null);
    setPage(1);
  }, [type, slug]);

  useEffect(() => {
    document.title = data ? `${data.entity.name} · Verso` : `${type === "person" ? "Person" : "Organization"} · Verso`;
  }, [data, type]);

  const askHref = data
    ? `${ASK_PATH}?q=${encodeURIComponent(`What works, sales, and provenance records are connected to ${data.entity.name}?`)}`
    : ASK_PATH;
  const searchHref = data ? findUrl({ ...EMPTY_FIND, q: data.entity.name }) : findUrl(EMPTY_FIND);

  const total = data?.records.total ?? 0;
  const from = total ? offset + 1 : 0;
  const to = Math.min(offset + limit, total);
  const structureCount = (data?.collections.length ?? 0) + (data?.sales.length ?? 0) + (data?.archival_units.length ?? 0) + (data?.associates.length ?? 0);
  const activeTab: "records" | "events" | "structure" =
    tab ?? (data && data.records.total === 0 ? (structureCount > 0 ? "structure" : data.events.total > 0 ? "events" : "records") : "records");

  return (
    <div className="pv">
      <PvHeader current="find" />
      <main className="pv-main" id="pv-main">
        <div className="pv-actor-wrap">
          <nav className="pv-crumb" aria-label="Breadcrumb">
            <a href={findUrl(EMPTY_FIND)}>Explore</a>
            <span aria-hidden="true">·</span>
            <a href={NETWORK_PATH}>Network</a>
            <span aria-hidden="true">·</span>
            <span className="pv-mono-id">{type}:{slug}</span>
          </nav>

          {load.error ? (
            <Problem what={`this ${type} dossier`} retry={load.retry} />
          ) : !data ? (
            <ListSkeleton />
          ) : (
            <>
              <header className="pv-actor-hero">
                <div>
                  <p className="pv-dossier-eyebrow">
                    {type === "organization"
                      ? ORG_KIND_LABELS[data.entity.org_kind] || "Organization"
                      : "Person"}
                    {data.places.length > 0 && (
                      <>
                        {" · "}
                        {data.places.map((p, i) => (
                          <span key={p.id}>
                            {i > 0 ? ", " : ""}
                            <a className="pv-link pv-link-flush" href={placeUrl(p.id)}>
                              {p.name}{p.country ? `, ${countryName(p.country)}` : ""}
                            </a>
                          </span>
                        ))}
                      </>
                    )}
                  </p>
                  <h1 className="pv-dossier-title">{data.entity.name}</h1>
                </div>
                <div className="pv-dossier-bar">
                  <a className="pv-btn is-primary" href={searchHref}>Search all records</a>
                  <a className="pv-btn" href={askHref}>Ask Verso</a>
                  {data.entity.source_actor_id && (
                    <a className="pv-btn" href={actorUrl(data.entity.source_actor_id)}>Actor claim trail</a>
                  )}
                </div>
              </header>

              <p className="pv-quiet" style={{ marginTop: 0, marginBottom: "1rem", fontSize: "0.875rem" }}>
                {data.entity.disclaimer}
              </p>

              {/* External authorities (ULAN, Austrian Lexikon, GND) */}
              {data.authorities.length > 0 && (
                <div className="pv-actor-chips" style={{ marginBottom: "1.25rem" }}>
                  {data.authorities.map(a =>
                    a.uri ? (
                      <a
                        key={a.id}
                        className="pv-chip"
                        href={a.uri}
                        target="_blank"
                        rel="noreferrer noopener"
                      >
                        {a.scheme.toUpperCase()}: {a.external_id} ↗
                      </a>
                    ) : (
                      <span key={a.id} className="pv-chip">
                        {a.scheme.toUpperCase()}: {a.external_id}
                      </span>
                    ),
                  )}
                </div>
              )}

              {/* Summary counters */}
              <div className="pv-actor-stats">
                <div className="pv-actor-stat">
                  <span className="pv-actor-stat-n">{fmt(data.records.total)}</span>
                  <span className="pv-actor-stat-l">
                    {data.records.role === "attributed" ? "Attributed works & records" : "Held archival records"}
                  </span>
                </div>
                <div className="pv-actor-stat">
                  <span className="pv-actor-stat-n">{fmt(data.events.total)}</span>
                  <span className="pv-actor-stat-l">Provenance event claims</span>
                </div>
                {data.sales.length > 0 && (
                  <div className="pv-actor-stat">
                    <span className="pv-actor-stat-n">{fmt(data.sales.length)}</span>
                    <span className="pv-actor-stat-l">Auction sales conducted</span>
                  </div>
                )}
                {data.collections.length > 0 && (
                  <div className="pv-actor-stat">
                    <span className="pv-actor-stat-n">{fmt(data.collections.length)}</span>
                    <span className="pv-actor-stat-l">Collections</span>
                  </div>
                )}
              </div>

              {/* Section tabs */}
              <nav className="pv-filter-strip pv-dossier-tabs" role="tablist" aria-label="Entity sections">
                <button
                  type="button"
                  role="tab"
                  aria-selected={activeTab === "records"}
                  className={`pv-filter-tab${activeTab === "records" ? " is-on" : ""}`}
                  onClick={() => setTab("records")}
                >
                  <span>{data.records.role === "attributed" ? "Attributed Records" : "Held Records"}</span>
                  <em>{fmt(data.records.total)}</em>
                </button>
                {data.events.total > 0 && (
                  <button
                    type="button"
                    role="tab"
                    aria-selected={activeTab === "events"}
                    className={`pv-filter-tab${activeTab === "events" ? " is-on" : ""}`}
                    onClick={() => setTab("events")}
                  >
                    <span>Event Claims</span>
                    <em>{fmt(data.events.total)}</em>
                  </button>
                )}
                {structureCount > 0 && (
                  <button
                    type="button"
                    role="tab"
                    aria-selected={activeTab === "structure"}
                    className={`pv-filter-tab${activeTab === "structure" ? " is-on" : ""}`}
                    onClick={() => setTab("structure")}
                  >
                    <span>Collections, Sales &amp; Links</span>
                    <em>{fmt(structureCount)}</em>
                  </button>
                )}
              </nav>

              {activeTab === "records" && (
                <section className="pv-dossier-sec">
                  {data.records.items.length === 0 ? (
                    <Empty
                      title="No directly linked records"
                      text={
                        data.events.total > 0
                          ? "This entity appears in provenance event claims rather than as primary creator or holding repository."
                          : "No archival records are directly linked to this node yet."
                      }
                      actions={data.events.total > 0 ? [{ label: "View event claims", onClick: () => setTab("events") }] : []}
                    />
                  ) : (
                    <>
                      <div className="pv-scroll">
                        <table className="pv-plain">
                          <thead>
                            <tr>
                              <th>Work / Record</th>
                              {type === "organization" && <th>Artist</th>}
                              <th>Source</th>
                            </tr>
                          </thead>
                          <tbody>
                            {data.records.items.map(r => {
                              const thumb = thumbOf(r);
                              return (
                                <tr key={r.id}>
                                  <td>
                                    <div className="pv-ont-rec-cell">
                                      {thumb && (
                                        <img
                                          className="pv-ont-thumb"
                                          src={thumb}
                                          alt=""
                                          loading="lazy"
                                          onError={e => { e.currentTarget.style.display = "none"; }}
                                        />
                                      )}
                                      <div>
                                        <a className="pv-strong" href={fileUrl(r.id)}>{r.title}</a>
                                        <small className="pv-mono-id">{r.ref || r.id}</small>
                                      </div>
                                    </div>
                                  </td>
                                  {type === "organization" && <td>{r.artist || <span className="pv-none">—</span>}</td>}
                                  <td className="pv-quiet pv-ont-src-col">{r.source_name || r.kind.replace(/_/g, " ")}</td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                      <Foot
                        from={from}
                        to={to}
                        total={total}
                        onPrev={page > 1 ? () => { setPage(p => p - 1); window.scrollTo({ top: 0, behavior: "smooth" }); } : undefined}
                        onNext={to < total ? () => { setPage(p => p + 1); window.scrollTo({ top: 0, behavior: "smooth" }); } : undefined}
                      />
                    </>
                  )}
                </section>
              )}

              {activeTab === "events" && (
                <section className="pv-dossier-sec">
                  <div className="pv-scroll">
                    <table className="pv-plain">
                      <thead>
                        <tr>
                          <th>Date</th>
                          <th>Role &amp; Event</th>
                          <th>Archival reading</th>
                          <th>Record</th>
                        </tr>
                      </thead>
                      <tbody>
                        {data.events.items.map(ev => (
                          <tr key={ev.id}>
                            <td className="pv-mono-id pv-quiet" style={{ whiteSpace: "nowrap" }}>
                              {ev.date_words || "—"}
                            </td>
                            <td>
                              <strong>{ev.role.replace(/_/g, " ")}</strong>
                              <small>{ev.event_kind.replace(/_/g, " ")}{ev.duress && ev.duress !== "unstated" ? ` · duress ${ev.duress}` : ""}</small>
                            </td>
                            <td>{ev.excerpt || <span className="pv-none">—</span>}</td>
                            <td>
                              {ev.record_id ? (
                                <a className="pv-link pv-link-flush pv-mono-id" href={fileUrl(ev.record_id)}>
                                  {ev.record_id}
                                </a>
                              ) : (
                                <span className="pv-none">—</span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </section>
              )}

              {activeTab === "structure" && (
                <div className="pv-dossier-panel">
                  {data.collections.length > 0 && (
                    <section className="pv-dossier-sec">
                      <h2>Collections</h2>
                      <div className="pv-actor-chips">
                        {data.collections.map(c => (
                          <a key={c.id} className="pv-chip" href={collectionUrl(c.slug)}>
                            {c.name}
                          </a>
                        ))}
                      </div>
                    </section>
                  )}
                  {data.sales.length > 0 && (
                    <section className="pv-dossier-sec">
                      <h2>Auction Sales Conducted</h2>
                      <div className="pv-scroll">
                        <table className="pv-plain">
                          <thead>
                            <tr>
                              <th>Date</th>
                              <th>Sale</th>
                              <th>City</th>
                            </tr>
                          </thead>
                          <tbody>
                            {data.sales.map(s => (
                              <tr key={s.id}>
                                <td className="pv-mono-id pv-quiet">{s.sale_date || "—"}</td>
                                <td><a className="pv-strong" href={saleUrl(s.slug)}>{s.title}</a></td>
                                <td className="pv-quiet">{s.city || "—"}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </section>
                  )}
                  {data.archival_units.length > 0 && (
                    <section className="pv-dossier-sec">
                      <h2>Archival Units &amp; Series</h2>
                      <ul className="pv-ont-list">
                        {data.archival_units.map(u => (
                          <li key={u.id}>
                            <strong>{u.title}</strong>
                            <span className="pv-quiet"> · {u.unit_kind.replace(/_/g, " ")}</span>
                          </li>
                        ))}
                      </ul>
                    </section>
                  )}
                  {data.associates.length > 0 && (
                    <section className="pv-dossier-sec">
                      <h2>Documented Associates</h2>
                      <div className="pv-actor-chips">
                        {data.associates.map(p => (
                          <a key={p.id} className="pv-chip" href={entityUrl(p.type, p.slug)}>
                            {p.name}
                          </a>
                        ))}
                      </div>
                    </section>
                  )}
                </div>
              )}
            </>
          )}
        </div>
      </main>
    </div>
  );
}
