/**
 * Legal & Procedural Frameworks + Global Authority Reference (/provenance/frameworks).
 * Keeps international principles, commission procedures, and binding arbitration rules
 * clearly dated and distinct from individual object dossiers.
 */
import { useEffect, useState } from "react";
import { useLoad } from "../useLoad";
import { fmt, works, type AuthoritiesAnswer, type FrameworksAnswer } from "../provenanceWorks";
import { DataSwitch } from "./parts";
import { PvHeader } from "./PvHeader";
import "./find.css";

type TabKey = "frameworks" | "authorities";

const SCHEMES = [
  { key: "", label: "All schemes" },
  { key: "ulan", label: "Getty ULAN" },
  { key: "tgn", label: "Getty TGN" },
  { key: "aat", label: "Getty AAT" },
  { key: "gnd", label: "DNB GND" },
];

export function FrameworksPage() {
  const [tab, setTab] = useState<TabKey>("frameworks");
  const [q, setQ] = useState("");
  const [jurisdiction, setJurisdiction] = useState("");
  const [scheme, setScheme] = useState("");

  useEffect(() => {
    document.title = "Legal Frameworks & Authorities · Verso";
  }, []);

  const fw = useLoad<FrameworksAnswer>(
    tab === "frameworks" ? `frameworks|${q}|${jurisdiction}` : null,
    s => works.frameworks({ q: q || undefined, jurisdiction: jurisdiction || undefined }, s),
  );
  const auth = useLoad<AuthoritiesAnswer>(
    tab === "authorities" ? `authorities|${q}|${scheme}` : null,
    s => works.authorities({ q: q || undefined, scheme: scheme || undefined, limit: 100 }, s),
  );

  return (
    <div className="pv">
      <PvHeader
        current="sources"
        search={{
          q,
          what: tab === "frameworks" ? "frameworks" : "authorities",
          hint: tab === "frameworks" ? "Washington, duress, arbitration..." : "ULAN, GND, TGN, artist, place...",
          onLive: words => setQ(words),
        }}
      />
      <main className="pv-main pv-page" id="pv-main">
        <div className="pv-read-page">
          <div className="pv-bar pv-bar-flush">
            <div className="pv-bar-title">
              <h1>Data · Legal Frameworks &amp; Authorities</h1>
              <p className="pv-sub">
                Dated international principles, restitution commission procedures, and reconciled Getty ULAN / TGN / AAT &amp; DNB GND identifiers.
              </p>
            </div>
            <DataSwitch current="frameworks" />
          </div>
          <div className="pv-ocrq-tabs" role="tablist" aria-label="Reference section" style={{ marginBottom: 14 }}>
            <button type="button" role="tab" className={`pv-ocrq-tab${tab === "frameworks" ? " is-on" : ""}`} aria-selected={tab === "frameworks"} onClick={() => setTab("frameworks")}>
              Legal frameworks
            </button>
            <button type="button" role="tab" className={`pv-ocrq-tab${tab === "authorities" ? " is-on" : ""}`} aria-selected={tab === "authorities"} onClick={() => setTab("authorities")}>
              Authority IDs (Getty / GND)
            </button>
          </div>

          {tab === "frameworks" ? (
            <>
              <div className="pv-lead" role="note" style={{ marginBottom: 16 }}>
                <b>Reference context only</b>
                <span>
                  {fw.data?.disclaimer ||
                    "Legal and procedural reference instruments only. Frameworks are never automatically attached to artwork dossiers unless an archival record or ruling explicitly cites them."}
                </span>
              </div>

              <div className="pv-ocrq-tabs" role="group" aria-label="Jurisdiction filter">
                {["", "International", "Germany", "Netherlands"].map(j => (
                  <button
                    key={j || "all"}
                    type="button"
                    className={`pv-ocrq-tab${jurisdiction === j ? " is-on" : ""}`}
                    onClick={() => setJurisdiction(j)}
                  >
                    {j || "All jurisdictions"}
                  </button>
                ))}
              </div>

              {fw.error ? (
                <p className="pv-problem pv-problem-flush" role="alert">
                  Could not load legal frameworks.{" "}
                  <button type="button" className="pv-link" onClick={fw.retry}>Retry</button>
                </p>
              ) : !fw.data ? (
                <div className="pv-skel-block" aria-busy="true"><i style={{ width: "45%" }} /><i style={{ width: "90%" }} /></div>
              ) : fw.data.documents.length === 0 ? (
                <p className="pv-empty-line">No frameworks match your filter.</p>
              ) : (
                <div className="pv-fw-list">
                  {fw.data.documents.map(doc => (
                    <article key={doc.id} className="pv-fw-card">
                      <div className="pv-fw-card-head">
                        <div>
                          <div className="pv-fw-badges">
                            <span className="pv-tag">{doc.jurisdiction}</span>
                            <span className="pv-tag">{doc.edition}</span>
                            <span className={`pv-badge ${doc.legal_effect === "binding_arbitral_award" ? "is-verified" : "is-close"}`}>
                              {doc.legal_effect_label}
                            </span>
                            {doc.effective_to && <span className="pv-tag">Superseded {doc.effective_to}</span>}
                          </div>
                          <h2>{doc.title}</h2>
                          <p className="pv-meta">
                            {doc.issuer} · Published {doc.published_on}
                            {doc.source_uri && (
                              <>
                                {" · "}
                                <a href={doc.source_uri} target="_blank" rel="noreferrer">Official source ↗</a>
                              </>
                            )}
                          </p>
                        </div>
                      </div>
                      <dl className="pv-facts-list pv-fw-passages">
                        {doc.passages.map(p => (
                          <div key={p.anchor}>
                            <dt>{p.section_label}</dt>
                            <dd>
                              <strong>{p.heading}:</strong> {p.text}
                            </dd>
                          </div>
                        ))}
                      </dl>
                    </article>
                  ))}
                </div>
              )}
            </>
          ) : (
            <>
              <div className="pv-lead" role="note" style={{ marginBottom: 16 }}>
                <b>Reconciliation discipline</b>
                <span>
                  Authority links come only from source-stated IDs, verified Wikidata crosswalks (P245 / P1667 / P1014 / P227), or curated reference records. Private individuals absent from authority files intentionally remain unlinked (“no authority record”).
                </span>
              </div>

              <div className="pv-ocrq-tabs" role="group" aria-label="Authority scheme filter">
                {SCHEMES.map(sc => (
                  <button
                    key={sc.key || "all"}
                    type="button"
                    className={`pv-ocrq-tab${scheme === sc.key ? " is-on" : ""}`}
                    onClick={() => setScheme(sc.key)}
                  >
                    {sc.label}
                  </button>
                ))}
              </div>

              {auth.error ? (
                <p className="pv-problem pv-problem-flush" role="alert">
                  Could not load authority identifiers.{" "}
                  <button type="button" className="pv-link" onClick={auth.retry}>Retry</button>
                </p>
              ) : !auth.data ? (
                <div className="pv-skel-block" aria-busy="true"><i style={{ width: "45%" }} /><i style={{ width: "90%" }} /></div>
              ) : (
                <div className="pv-scroll">
                  <table className="pv-plain pv-wide">
                    <thead>
                      <tr>
                        <th>Scheme</th>
                        <th>Identifier</th>
                        <th>Preferred label</th>
                        <th>Class</th>
                        <th className="pv-num">Linked entities</th>
                      </tr>
                    </thead>
                    <tbody>
                      {auth.data.items.map(it => (
                        <tr key={`${it.scheme}:${it.external_id}`}>
                          <td><span className="pv-tag">{it.scheme.toUpperCase()}</span></td>
                          <td>
                            <a href={it.canonical_uri} target="_blank" rel="noreferrer" className="pv-strong">
                              {it.external_id} ↗
                            </a>
                          </td>
                          <td>{it.preferred_label}</td>
                          <td className="pv-quiet">{it.entity_class.replace(/_/g, " ")}</td>
                          <td className="pv-num">{it.link_count ? fmt(it.link_count) : <span className="pv-none">—</span>}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}
        </div>
      </main>
    </div>
  );
}
