/**
 * Archival Collections Directory (/provenance/collections) & Collection Dossier (/provenance/collection/:slug).
 * Surfaces named private collections, wartime collections, recuperation pools (MNR, NK-Collectie),
 * and archival fonds materialized in the Akmon provenance graph.
 */
import { useEffect, useState } from "react";
import { useLoad } from "../useLoad";
import {
  fmt,
  works,
  type CollectionDossierAnswer,
  type CollectionsListAnswer,
  type OntologyRecordSummary,
} from "../provenanceWorks";
import { PvHeader } from "./PvHeader";
import { Empty, ExploreSwitch, Foot, ListHead, ListSkeleton, Problem, Tabs } from "./parts";
import { imageSrc } from "./compareModel";
import { EMPTY_FIND, findUrl } from "./findModel";
import { COLLECTIONS_PATH, collectionUrl, entityUrl } from "./placesModel";
import { fileUrl } from "./recordModel";
import { ASK_PATH } from "./askModel";
import { navigateTo } from "./router";
import "./find.css";

const COLLECTION_KIND_LABELS: Record<string, string> = {
  private_collection: "Private collections",
  wartime_collection: "Wartime collections",
  recuperation_pool: "Recuperation pools",
  archival_fonds: "Archival fonds",
};

const COLLECTION_KIND_ONE: Record<string, string> = {
  private_collection: "Private collection",
  wartime_collection: "Wartime collection",
  recuperation_pool: "Recuperation pool",
  archival_fonds: "Archival fonds",
};

const PAGE_SIZE = 40;

function thumbOf(r: OntologyRecordSummary): string {
  if (r.picture_file || r.picture_url) {
    return imageSrc({ file: r.picture_file || undefined, url: r.picture_url || undefined, caption: r.title, rights: "", source: "" });
  }
  return "";
}

export function CollectionsPage() {
  const [q, setQ] = useState(() => new URLSearchParams(location.search).get("q") || "");
  const [kind, setKind] = useState(() => new URLSearchParams(location.search).get("kind") || "");
  const [page, setPage] = useState(() => Math.max(1, Number(new URLSearchParams(location.search).get("page") || "1") || 1));

  const offset = (page - 1) * PAGE_SIZE;
  const load = useLoad<CollectionsListAnswer>(
    `collections|${q}|${kind}|${offset}`,
    s => works.collections({ q, kind, offset, limit: PAGE_SIZE }, s),
  );
  const data = load.data;

  useEffect(() => {
    document.title = "Collections · Art provenance · Verso";
  }, []);

  const syncUrl = (nextQ: string, nextKind: string, nextPage: number) => {
    const p = new URLSearchParams();
    if (nextQ) p.set("q", nextQ);
    if (nextKind) p.set("kind", nextKind);
    if (nextPage > 1) p.set("page", String(nextPage));
    const qs = p.toString();
    navigateTo(COLLECTIONS_PATH + (qs ? `?${qs}` : ""), { replace: true });
  };

  const applyQ = (nextQ: string) => {
    setQ(nextQ);
    setPage(1);
    syncUrl(nextQ, kind, 1);
  };

  const applyKind = (nextKind: string) => {
    setKind(nextKind);
    setPage(1);
    syncUrl(q, nextKind, 1);
  };

  const goPage = (nextPage: number) => {
    setPage(nextPage);
    syncUrl(q, kind, nextPage);
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  const tabs = data
    ? Object.entries(data.kinds).map(([k, count]) => ({
        key: k,
        label: COLLECTION_KIND_LABELS[k] || k.replace(/_/g, " "),
        count,
      }))
    : [];

  const total = data?.total ?? 0;
  const from = total ? offset + 1 : 0;
  const to = Math.min(offset + PAGE_SIZE, total);

  return (
    <div className="pv">
      <PvHeader
        current="find"
        search={{
          q,
          what: "collections",
          hint: "name or collector (e.g. Rothschild, Göring, MNR)",
          onLive: applyQ,
        }}
      />
      <main className="pv-main" id="pv-main">
        <div className="pv-list-wrap">
          <ListHead
            title="Collections"
            line={
              data
                ? `${fmt(data.total)} named ${data.total === 1 ? "collection" : "collections"} documented across ERR, MNR, NK-Collectie, LostArt, and museum archives`
                : "Loading collections…"
            }
          >
            <ExploreSwitch current="collections" />
          </ListHead>

          {tabs.length > 0 && (
            <Tabs
              label="Collection types"
              tabs={tabs}
              current={kind}
              all={data?.all_total}
              hrefOf={k => `${COLLECTIONS_PATH}${k ? `?kind=${encodeURIComponent(k)}` : ""}`}
              onPick={applyKind}
            />
          )}

          {load.error ? (
            <Problem what="collections" retry={load.retry} />
          ) : !data ? (
            <ListSkeleton />
          ) : data.items.length === 0 ? (
            <Empty
              title="No matching collections"
              text={q ? `No documented collection matched “${q}”.` : "No collections match this filter."}
              actions={[{ label: "Reset filters", onClick: () => { setQ(""); setKind(""); setPage(1); syncUrl("", "", 1); } }]}
            />
          ) : (
            <>
              <div className="pv-scroll">
                <table className="pv-plain">
                  <thead>
                    <tr>
                      <th>Collection</th>
                      <th>Category</th>
                      <th>Owner / Custodian</th>
                      <th className="pv-col-num">Records</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.items.map(c => (
                      <tr key={c.id}>
                        <td>
                          <a className="pv-strong" href={collectionUrl(c.slug)}>{c.name}</a>
                          {c.err_code && <small>ERR code: {c.err_code}</small>}
                        </td>
                        <td className="pv-quiet">{COLLECTION_KIND_ONE[c.kind] || c.kind.replace(/_/g, " ")}</td>
                        <td>
                          {c.owner ? (
                            <a className="pv-link pv-link-flush" href={entityUrl(c.owner.type, c.owner.slug)}>
                              {c.owner.name}
                            </a>
                          ) : (
                            <span className="pv-none">—</span>
                          )}
                        </td>
                        <td className="pv-col-num pv-mono-id">{fmt(c.record_count)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Foot
                from={from}
                to={to}
                total={total}
                onPrev={page > 1 ? () => goPage(page - 1) : undefined}
                onNext={to < total ? () => goPage(page + 1) : undefined}
              />
            </>
          )}
        </div>
      </main>
    </div>
  );
}

export function CollectionPage({ slug }: { slug: string }) {
  const [page, setPage] = useState(1);
  const limit = 50;
  const offset = (page - 1) * limit;
  const load = useLoad<CollectionDossierAnswer>(
    `collection|${slug}|${offset}`,
    s => works.collection(slug, { offset, limit }, s),
  );
  const data = load.data;

  useEffect(() => {
    document.title = data ? `${data.collection.name} · Collection · Verso` : "Collection · Verso";
  }, [data]);

  const askHref = data
    ? `${ASK_PATH}?q=${encodeURIComponent(`What records and provenance history are linked to ${data.collection.name}?`)}`
    : ASK_PATH;
  const searchHref = data ? findUrl({ ...EMPTY_FIND, q: data.collection.name }) : findUrl(EMPTY_FIND);

  const total = data?.records.total ?? 0;
  const from = total ? offset + 1 : 0;
  const to = Math.min(offset + limit, total);

  return (
    <div className="pv">
      <PvHeader current="find" />
      <main className="pv-main" id="pv-main">
        <div className="pv-actor-wrap">
          <nav className="pv-crumb" aria-label="Breadcrumb">
            <a href={findUrl(EMPTY_FIND)}>Explore</a>
            <span aria-hidden="true">·</span>
            <a href={COLLECTIONS_PATH}>Collections</a>
            <span aria-hidden="true">·</span>
            <span className="pv-mono-id">{slug}</span>
          </nav>

          {load.error ? (
            <Problem what="this collection dossier" retry={load.retry} />
          ) : !data ? (
            <ListSkeleton />
          ) : (
            <>
              <header className="pv-actor-hero">
                <div>
                  <p className="pv-dossier-eyebrow">
                    {[
                      COLLECTION_KIND_ONE[data.collection.kind] || "Collection",
                      data.collection.err_code ? `ERR code ${data.collection.err_code}` : "",
                    ].filter(Boolean).join(" · ")}
                  </p>
                  <h1 className="pv-dossier-title">{data.collection.name}</h1>
                  {data.owners.length > 0 && (
                    <p className="pv-meta">
                      Associated owner / custodian:{" "}
                      {data.owners.map((o, i) => (
                        <span key={o.id}>
                          {i > 0 ? ", " : ""}
                          <a className="pv-link pv-link-flush" href={entityUrl(o.type, o.slug)}>{o.name}</a>
                        </span>
                      ))}
                    </p>
                  )}
                </div>
                <div className="pv-dossier-bar">
                  <a className="pv-btn is-primary" href={searchHref}>Search records</a>
                  <a className="pv-btn" href={askHref}>Ask Verso</a>
                </div>
              </header>

              <p className="pv-quiet" style={{ marginTop: 0, marginBottom: "1rem", fontSize: "0.875rem" }}>
                {data.collection.disclaimer}
              </p>

              <div className="pv-actor-stats">
                <div className="pv-actor-stat">
                  <span className="pv-actor-stat-n">{fmt(data.stats.records)}</span>
                  <span className="pv-actor-stat-l">Linked archival records</span>
                </div>
                <div className="pv-actor-stat">
                  <span className="pv-actor-stat-n">{fmt(Object.keys(data.stats.by_kind).length)}</span>
                  <span className="pv-actor-stat-l">Source families{data.stats.sample_capped ? " (sampled)" : ""}</span>
                </div>
                <div className="pv-actor-stat">
                  <span className="pv-actor-stat-n">{fmt(data.top_artists.length)}</span>
                  <span className="pv-actor-stat-l">Top named artists</span>
                </div>
              </div>

              {data.top_artists.length > 0 && (
                <section className="pv-dossier-sec">
                  <h2>Frequently Named Artists{data.stats.sample_capped ? <span className="pv-h2n">in first 400 records</span> : null}</h2>
                  <div className="pv-actor-chips">
                    {data.top_artists.map(a => (
                      <a
                        key={a.name}
                        className="pv-chip"
                        href={findUrl({ ...EMPTY_FIND, q: `${a.name} ${data.collection.name}` })}
                      >
                        {a.name} <span className="pv-chip-count">{fmt(a.count)}</span>
                      </a>
                    ))}
                  </div>
                </section>
              )}

              <section className="pv-dossier-sec">
                <h2>
                  Documented Records
                  <span className="pv-h2n">{fmt(data.records.total)} total</span>
                </h2>
                {data.records.items.length === 0 ? (
                  <Empty title="No records listed" text="No records are currently linked to this collection." actions={[]} />
                ) : (
                  <>
                    <div className="pv-scroll">
                      <table className="pv-plain">
                        <thead>
                          <tr>
                            <th>Work / Record</th>
                            <th>Artist</th>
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
                                <td>{r.artist || <span className="pv-none">—</span>}</td>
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
            </>
          )}
        </div>
      </main>
    </div>
  );
}
