/**
 * Auction Sales Directory (/provenance/sales) & Sale Event Dossier (/provenance/sale/:slug).
 * Surfaces 22,100+ structured SaleEvent nodes (Getty Provenance Index German/European sales +
 * Heidelberg 1930–1945 digitized catalogues) linked to auction houses, cities, and lots.
 */
import { useEffect, useState } from "react";
import { useLoad } from "../useLoad";
import {
  countryName,
  fmt,
  works,
  type OntologyRecordSummary,
  type SaleDossierAnswer,
  type SalesListAnswer,
} from "../provenanceWorks";
import { PvHeader } from "./PvHeader";
import { Empty, ExploreSwitch, FilterButton, Filters, FilterToggle, Foot, ListHead, ListSkeleton, NamedChoices, Problem } from "./parts";
import { imageSrc } from "./compareModel";
import { EMPTY_FIND, findUrl } from "./findModel";
import { entityUrl, placeUrl, SALES_PATH, saleUrl } from "./placesModel";
import { fileUrl } from "./recordModel";
import { ASK_PATH } from "./askModel";
import { navigateTo } from "./router";
import "./find.css";

const PAGE_SIZE = 40;

function thumbOf(r: OntologyRecordSummary): string {
  if (r.picture_file || r.picture_url) {
    return imageSrc({ file: r.picture_file || undefined, url: r.picture_url || undefined, caption: r.title, rights: "", source: "" });
  }
  return "";
}

export function SalesPage() {
  const [q, setQ] = useState(() => new URLSearchParams(location.search).get("q") || "");
  const [city, setCity] = useState(() => new URLSearchParams(location.search).get("city") || "");
  const [naziEra, setNaziEra] = useState(() => new URLSearchParams(location.search).get("era") === "1933-1945");
  const [page, setPage] = useState(() => Math.max(1, Number(new URLSearchParams(location.search).get("page") || "1") || 1));

  const offset = (page - 1) * PAGE_SIZE;
  const load = useLoad<SalesListAnswer>(
    `sales|${q}|${city}|${naziEra ? 1 : 0}|${offset}`,
    s => works.sales({ q, city, nazi_era: naziEra || undefined, offset, limit: PAGE_SIZE }, s),
  );
  const data = load.data;

  useEffect(() => {
    document.title = "Auction Sales · Art provenance · Verso";
  }, []);

  const syncUrl = (nextQ: string, nextCity: string, nextEra: boolean, nextPage: number) => {
    const p = new URLSearchParams();
    if (nextQ) p.set("q", nextQ);
    if (nextCity) p.set("city", nextCity);
    if (nextEra) p.set("era", "1933-1945");
    if (nextPage > 1) p.set("page", String(nextPage));
    const qs = p.toString();
    navigateTo(SALES_PATH + (qs ? `?${qs}` : ""), { replace: true });
  };

  const applyQ = (nextQ: string) => { setQ(nextQ); setPage(1); syncUrl(nextQ, city, naziEra, 1); };
  const applyCity = (nextCity: string) => { setCity(nextCity); setPage(1); syncUrl(q, nextCity, naziEra, 1); };
  const toggleEra = () => { const n = !naziEra; setNaziEra(n); setPage(1); syncUrl(q, city, n, 1); };
  const clearAll = () => { setQ(""); setCity(""); setNaziEra(false); setPage(1); syncUrl("", "", false, 1); };
  const goPage = (nextPage: number) => { setPage(nextPage); syncUrl(q, city, naziEra, nextPage); window.scrollTo({ top: 0, behavior: "smooth" }); };

  const activeFilters = (city ? 1 : 0) + (naziEra ? 1 : 0);
  const total = data?.total ?? 0;
  const from = total ? offset + 1 : 0;
  const to = Math.min(offset + PAGE_SIZE, total);

  return (
    <div className="pv">
      <PvHeader
        current="find"
        search={{
          q,
          what: "auction sales",
          hint: "auction house, city, catalogue number, or year",
          onLive: applyQ,
        }}
      />
      <main className="pv-main" id="pv-main">
        <div className="pv-list-wrap">
          <ListHead
            title="Auction Sales"
            line={
              data
                ? `${fmt(data.total)} auction ${data.total === 1 ? "sale" : "sales"}${naziEra ? " (1933–1945)" : ""} · ${fmt(data.nazi_era_total)} documented in 1933–1945`
                : "Loading auction sales…"
            }
          >
            <ExploreSwitch current="sales" />
          </ListHead>

          <Filters set={activeFilters} onClearAll={clearAll}>
            <FilterToggle
              name="1933–1945 era"
              on={naziEra}
              count={data?.nazi_era_total}
              onToggle={toggleEra}
            />
            {data && data.top_cities.length > 0 && (
              <FilterButton name="City" value={city} onClear={() => applyCity("")}>
                {close => (
                  <NamedChoices
                    items={data.top_cities.map(c => ({ id: c.name, name: c.name, count: c.count }))}
                    chosen={city}
                    placeholder="Filter city"
                    onPick={id => { applyCity(id); close(); }}
                  />
                )}
              </FilterButton>
            )}
          </Filters>

          {load.error ? (
            <Problem what="auction sales" retry={load.retry} />
          ) : !data ? (
            <ListSkeleton />
          ) : data.items.length === 0 ? (
            <Empty
              title="No matching auction sales"
              text={q ? `No auction sale matched “${q}”.` : "No auction sales match these filters."}
              actions={[{ label: "Reset filters", onClick: clearAll }]}
            />
          ) : (
            <>
              <div className="pv-scroll">
                <table className="pv-plain">
                  <thead>
                    <tr>
                      <th>Date</th>
                      <th>Auction Sale</th>
                      <th>Auction House</th>
                      <th>City</th>
                      <th className="pv-col-num">Lots</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.items.map(s => (
                      <tr key={s.id}>
                        <td className="pv-mono-id pv-quiet" style={{ whiteSpace: "nowrap" }}>
                          {s.sale_date || (s.year ? String(s.year) : "—")}
                        </td>
                        <td>
                          <a className="pv-strong" href={saleUrl(s.slug)}>{s.title}</a>
                          <small className="pv-mono-id">
                            {[s.catalog_number, s.sale_code].filter(Boolean).join(" · ")}
                          </small>
                        </td>
                        <td>{s.auction_house || <span className="pv-none">—</span>}</td>
                        <td className="pv-quiet">{[s.city, s.country].filter(Boolean).join(", ") || "—"}</td>
                        <td className="pv-col-num pv-mono-id">{fmt(s.lot_count)}</td>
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

export function SalePage({ slug }: { slug: string }) {
  const [page, setPage] = useState(1);
  const limit = 60;
  const offset = (page - 1) * limit;
  const load = useLoad<SaleDossierAnswer>(
    `sale|${slug}|${offset}`,
    s => works.sale(slug, { offset, limit }, s),
  );
  const data = load.data;

  useEffect(() => {
    document.title = data ? `${data.sale.title} · Auction Sale · Verso` : "Auction Sale · Verso";
  }, [data]);

  const askHref = data
    ? `${ASK_PATH}?q=${encodeURIComponent(`What lots and consignors are documented in auction sale ${data.sale.catalog_number} (${data.sale.auction_house || data.sale.title})?`)}`
    : ASK_PATH;

  const total = data?.lots.total ?? 0;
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
            <a href={SALES_PATH}>Auction Sales</a>
            <span aria-hidden="true">·</span>
            <span className="pv-mono-id">{slug}</span>
          </nav>

          {load.error ? (
            <Problem what="this auction sale dossier" retry={load.retry} />
          ) : !data ? (
            <ListSkeleton />
          ) : (
            <>
              <header className="pv-actor-hero">
                <div>
                  <p className="pv-dossier-eyebrow">
                    {[
                      "Auction Sale",
                      data.sale.sale_date || (data.sale.year ? String(data.sale.year) : ""),
                      data.sale.catalog_number,
                    ].filter(Boolean).join(" · ")}
                  </p>
                  <h1 className="pv-dossier-title">{data.sale.title}</h1>
                  <p className="pv-meta">
                    {data.auction_house_org ? (
                      <>
                        Conducted by{" "}
                        <a className="pv-link pv-link-flush" href={entityUrl("organization", data.auction_house_org.slug)}>
                          {data.auction_house_org.name}
                        </a>
                      </>
                    ) : data.sale.auction_house ? (
                      <>Conducted by {data.sale.auction_house}</>
                    ) : null}
                    {data.place ? (
                      <>
                        {data.auction_house_org || data.sale.auction_house ? " · " : ""}
                        <a className="pv-link pv-link-flush" href={placeUrl(data.place.id)}>
                          {data.place.name}{data.place.country ? `, ${countryName(data.place.country)}` : ""}
                        </a>
                      </>
                    ) : data.sale.city ? (
                      <> · {[data.sale.city, data.sale.country].filter(Boolean).join(", ")}</>
                    ) : null}
                  </p>
                </div>
                <div className="pv-dossier-bar">
                  {data.sale.catalogue_record_id && (
                    <a className="pv-btn is-primary" href={fileUrl(data.sale.catalogue_record_id)}>
                      Catalogue record
                    </a>
                  )}
                  <a className="pv-btn" href={askHref}>Ask Verso</a>
                </div>
              </header>

              <p className="pv-quiet" style={{ marginTop: 0, marginBottom: "1rem", fontSize: "0.875rem" }}>
                {data.sale.disclaimer}
              </p>

              <div className="pv-actor-stats">
                <div className="pv-actor-stat">
                  <span className="pv-actor-stat-n">{fmt(data.lots.total)}</span>
                  <span className="pv-actor-stat-l">Documented lots</span>
                </div>
                {data.sale.sale_date && (
                  <div className="pv-actor-stat">
                    <span className="pv-actor-stat-n">{data.sale.sale_date}</span>
                    <span className="pv-actor-stat-l">Sale date</span>
                  </div>
                )}
                {data.sale.sale_code && (
                  <div className="pv-actor-stat">
                    <span className="pv-actor-stat-n">{data.sale.sale_code}</span>
                    <span className="pv-actor-stat-l">Sale code</span>
                  </div>
                )}
              </div>

              <section className="pv-dossier-sec">
                <h2>
                  Catalogued Lots
                  <span className="pv-h2n">{fmt(data.lots.total)} total</span>
                </h2>
                {data.lots.items.length === 0 ? (
                  <Empty title="No lots linked" text="No individual lot records are linked to this sale catalogue yet." actions={[]} />
                ) : (
                  <>
                    <div className="pv-scroll">
                      <table className="pv-plain">
                        <thead>
                          <tr>
                            <th>Lot / Title</th>
                            <th>Artist</th>
                            <th>Source</th>
                          </tr>
                        </thead>
                        <tbody>
                          {data.lots.items.map(r => {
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
