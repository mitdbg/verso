/**
 * One work's file. The file is the records: each record is shown as itself, with its holder and reference, its own
 * words in its own order, and its picture or scan beside its reading. The page adds what helps a reader move between
 * them (the numbers each states, the other records that state them, the places they name, a citation) and never
 * re-dates, re-orders or re-words a record.
 */
import { useEffect, useState } from "react";
import { useLoad } from "../useLoad";
import { fmt, works, workUrl, type FileRecord, type ProvConfig, type SourceInfo, type WorkAnswer } from "../provenanceWorks";
import { compareUrl, imageSrc } from "./compareModel";
import { EMPTY_FIND, findUrl, plainWords } from "./findModel";
import { citeText, compareIds, fileUrl, identLabel, placeLines, sections, splitNotes, kindWord } from "./recordModel";
import { PvHeader } from "./PvHeader";
import "./find.css";

function CopyButton({ text, label = "Copy" }: { text: string; label?: string }) {
  const [done, setDone] = useState(false);
  return <button type="button" className="pv-btn" onClick={() => { void navigator.clipboard?.writeText(text).then(() => { setDone(true); setTimeout(() => setDone(false), 2000); }); }}>{done ? "Copied" : label}</button>;
}

/** A record's images, each beside the machine reading of that image where there is one. */
function Images({ r, reading }: { r: FileRecord; reading: string }) {
  if (!r.images.length) return r.image_note ? <p className="pv-meta">{r.image_note}</p> : null;
  const readings = new Map(r.reading.map(x => [x.image, x.text]));
  return <>
    <div className="pv-scans">
      {r.images.map((image, i) => {
        const text = readings.get(i + 1);
        return <div key={i} className={text ? "pv-scan-row" : "pv-scan-row is-alone"}>
          <a className="pv-scan" href={imageSrc(image)} target="_blank" rel="noreferrer"><img src={imageSrc(image)} alt={image.caption} loading="lazy" /></a>
          <p className="pv-meta pv-scan-cap">{image.caption}{image.rights ? ` · ${image.rights}` : ""}</p>
          {text && <pre className="pv-read" tabIndex={0} aria-label={`Transcription, image ${i + 1}`}>{text}</pre>}
        </div>;
      })}
    </div>
    {r.reading.length > 0 && <p className="pv-meta pv-read-note">Transcription: {reading.includes("National Archives") ? "National Archives OCR" : "OCR"}. Check against the scan.</p>}
  </>;
}

function History({ r }: { r: FileRecord }) {
  const h = r.history;
  if (!h) return null;
  if (h.kind === "notice") return <>
    <h3 className="pv-h3">Provenance</h3>
    <div className="pv-hist">
      <div className="pv-hist-head">Original</div>{h.translated && <div className="pv-hist-head">English (machine translation)</div>}
      {h.paragraphs.map((p, i) => [
        <p key={`o${i}`} lang="fr">{p.fr}</p>,
        h.translated && <p key={`t${i}`} className="pv-hist-en">{p.en.map(s => s.en || s.fr || "").join(" ")}</p>,
      ])}
    </div>
    {r.notes.length > 0 && <ol className="pv-notes">{r.notes.map(n => <li key={n.n}><b>{n.n}</b><span>{n.text}</span></li>)}</ol>}
  </>;
  return <><h3 className="pv-h3">Provenance</h3><div className="pv-scroll"><table className="pv-plain">
    <thead><tr><th className="pv-col-n" /><th>Entry</th><th>Note</th></tr></thead>
    <tbody>{h.lines.map((line, i) => { const s = splitNotes(line); return <tr key={i}><td className="pv-col-n">{i + 1}</td><td lang={h.lang || undefined}>{s.step}</td><td className="pv-note-cell">{s.notes.map((n, j) => <span key={j}>{n}</span>)}</td></tr>; })}</tbody>
  </table></div></>;
}

const LEAD_KINDS = new Set(["commission_ruling", "lostart_report", "loss_entry"]);

function StructuredOcrPanel({ r }: { r: FileRecord }) {
  const ocrFields = r.fields.filter(f =>
    /^(?:ocr|lora|presumed owner \(ocr\)|history.*ocr|dhm)/i.test(f.label),
  );
  const adapterField = r.fields.find(f => /^ocr.?adapter$/i.test(f.label));
  if (!ocrFields.length && !adapterField) return null;
  return (
    <div className="pv-ocr-panel" role="region" aria-label="Structured OCR extraction">
      <div className="pv-ocr-head">
        <b>Structured OCR extraction</b>
        {adapterField && <span className="pv-tag">{adapterField.value}</span>}
        <span className="pv-meta">Verify extracted fields against the scan above.</span>
      </div>
      <dl className="pv-facts-list">
        {ocrFields
          .filter(f => f !== adapterField)
          .map((f, i) => (
            <div key={i}>
              <dt>{f.label}</dt>
              <dd lang={f.lang || undefined}>{f.value}</dd>
            </div>
          ))}
      </dl>
    </div>
  );
}

function RecordSection({ r, index, reading, sources }: { r: FileRecord; index: number; reading: string; sources?: SourceInfo[] }) {
  const kind = kindWord(r, sources);
  const isLead = LEAD_KINDS.has(r.kind);
  return <section aria-labelledby={`record-${index}`}>
    <h2 id={`record-${index}`}>{r.label || kind}<span className="pv-h2n">{[r.label && kind !== r.label ? kind : "", r.ref, r.catalogued ? `catalogue name: ${r.catalogued}` : ""].filter(Boolean).join(" · ")}{r.url && <> · <a href={r.url} target="_blank" rel="noreferrer">{r.url_label || "Source record"}</a></>}</span></h2>
    {isLead && (
      <div className="pv-lead" role="note">
        <b>Researcher lead</b>
        <span>This record is a reported loss, claim, or commission opinion for a researcher to verify against primary sources — never an automated determination of ownership or looting.</span>
      </div>
    )}
    {r.why.length > 0 && <p className="pv-why-read">Linked: {r.why.join(" ")}</p>}
    {r.kind_note && <p className="pv-meta">{r.kind_note}</p>}
    <Images r={r} reading={reading} />
    <StructuredOcrPanel r={r} />
    <History r={r} />
    {r.facts.length > 0 && <dl className="pv-facts-list">{r.facts.map((f, i) => <div key={i}><dt>{f.label}</dt><dd lang={f.lang || undefined}>{f.record ? <a href={fileUrl(f.record)}>{f.value}</a> : f.value}</dd></div>)}</dl>}
    {r.blocks.map((b, i) => <div key={i} className="pv-block"><h3 className="pv-h3">{b.label}</h3><p lang={b.lang || undefined}>{b.value}</p></div>)}
    {r.fields.length > 0 && <details className="pv-all"><summary>All fields ({fmt(r.fields.length)})</summary>
      <dl className="pv-facts-list">{r.fields.map((f, i) => <div key={i}><dt>{f.label}</dt><dd lang={f.lang || undefined}>{f.value}</dd></div>)}</dl></details>}
    {(r.licence || r.source_note || r.credit) && <p className="pv-meta">{[r.licence, r.source_note, r.credit].filter(Boolean).join(" ")}</p>}
  </section>;
}

function File({ w }: { w: WorkAnswer }) {
  const main = w.file.records[0];
  const sources = useLoad<ProvConfig>("prov-config", s => works.config(s)).data?.sources;
  const title = w.summary?.title || main?.title || "Untitled";
  const others = w.file.numbers.others;
  const places = placeLines(w.stops);
  const ids = compareIds(w);
  const jump = sections(w);
  useEffect(() => { document.title = `${title} · Verso`; }, [title]);
  return <div className="pv-read-page">
    <p className="pv-crumb"><a href={findUrl(EMPTY_FIND)} onClick={e => { if (history.length > 1 && document.referrer.includes("/provenance/find")) { e.preventDefault(); history.back(); } }}>Back to results</a></p>
    <div className="pv-bar pv-bar-flush">
      <div className="pv-bar-title">
        <span className="pv-tag">{w.kind_label || (main ? kindWord(main, sources) : "Record")}</span>
        <h1 className="pv-file-title">{title}</h1>
        <p className="pv-sub">{[main?.ref, main?.label, w.summary?.artist || (main?.catalogued ? `catalogue name: ${main.catalogued}` : "")].filter(Boolean).join(" · ")}</p>
      </div>
      {ids.length > 1 && <a className="pv-btn is-primary" href={compareUrl({ ids, view: "fields", differ: false })}>Compare {ids.length} records</a>}
      {main && <CopyButton text={citeText(main.cite)} label="Copy citation" />}
      <CopyButton text={location.origin + fileUrl(w.id)} label="Copy link" />
      {places.length > 0 && <a className="pv-btn" href={workUrl(w.id)}>Map</a>}
    </div>

    {w.file.titles.length > 0 && <p className="pv-meta">Other titles: {w.file.titles.map(t => `${t.title} (${t.from.join(", ")})`).join("; ")}</p>}
    {w.file.identification.length > 0 && <dl className="pv-facts">
      {w.file.identification.map(row => <div key={row.key}><dt>{identLabel(row)}</dt><dd>{row.values.map((v, i) => <span key={i} lang={v.lang || undefined}>{v.parts.join(" · ")}{row.values.length > 1 && <small> {v.from.join(", ")}</small>}</span>)}</dd></div>)}
    </dl>}
    {w.differences.length > 0 && <div className="pv-finding" role="note">
      <b>{w.differences.length === 1 ? "1 discrepancy" : `${fmt(w.differences.length)} discrepancies`}</b>
      <span>{plainWords(w.differences.map(d => `${d.name}: ${d.summary}`).join(" "))}</span>
    </div>}

    <nav className="pv-jump" aria-label="On this page">{jump.map(s => <a key={s.id} href={`#${s.id}`}>{s.label}{s.count !== undefined && <span>{fmt(s.count)}</span>}</a>)}</nav>

    {w.file.numbers.stated.length > 0 && <section aria-labelledby="numbers">
      <h2 id="numbers">Identifiers</h2>
      <div className="pv-scroll"><table className="pv-plain">
        <thead><tr><th>Type</th><th>Value</th><th>As recorded</th><th>Source</th></tr></thead>
        <tbody>{w.file.numbers.stated.flatMap(n => n.stated.map((s, i) => <tr key={`${n.kind}${n.norm}${i}`}>
          <td>{i === 0 ? n.label : ""}</td>
          <td>{i === 0 ? <a className="pv-strong" href={findUrl({ ...EMPTY_FIND, q: n.value })}>{n.value}</a> : ""}</td>
          <td>“{s.sentence || s.verbatim}”</td>
          <td className="pv-quiet">{s.from}{s.how !== "stated" && <small>{s.how_words}</small>}</td>
        </tr>))}</tbody>
      </table></div>
    </section>}

    {others.total > 0 && <section aria-labelledby="others">
      <h2 id="others">Related records<span className="pv-h2n">{fmt(others.total)} with a shared identifier</span></h2>
      <div className="pv-scroll"><table className="pv-plain">
        <thead><tr><th className="pv-col-thumb" /><th>Record</th><th>Shared identifier</th><th className="pv-col-act" /></tr></thead>
        <tbody>{others.items.map(o => <tr key={o.id}>
          <td className="pv-col-thumb">{o.thumb && <img src={imageSrc(o.thumb)} alt="" loading="lazy" />}</td>
          <td><a className="pv-strong" href={fileUrl(o.id)}>{o.title || o.id}</a><small>{[o.label, o.source.ref, o.artist || (o.catalogued ? `catalogue name: ${o.catalogued}` : "")].filter(Boolean).join(" · ")}</small></td>
          <td>{o.shares.map((s, i) => <span key={i} className="pv-line">{s}</span>)}</td>
          <td className="pv-col-act"><a className="pv-btn" href={compareUrl({ ids: [w.id, o.id], view: "fields", differ: false })}>Compare</a></td>
        </tr>)}</tbody>
      </table></div>
      {others.total > others.items.length && <p className="pv-meta">Showing {fmt(others.items.length)} of {fmt(others.total)}.</p>}
    </section>}

    {w.file.records.map((r, i) => <RecordSection key={r.id} r={r} index={i} reading={w.file.machine_reading} sources={sources} />)}

    {places.length > 0 && <section aria-labelledby="places">
      <h2 id="places">Locations</h2>
      <ol className="pv-route">{places.map((p, i) => <li key={i}><b>{p.n}</b><span>{p.name}</span><small>{[p.date || "undated", p.paper ? "on paper only" : ""].filter(Boolean).join(" · ")}</small></li>)}</ol>
      <div className="pv-scroll"><table className="pv-plain">
        <thead><tr><th>Place</th><th>Source text</th><th>Date</th></tr></thead>
        <tbody>{places.map((p, i) => <tr key={i}>
          <td>{p.id ? <a className="pv-strong" href={`/provenance/place/${encodeURIComponent(p.id)}`}>{p.name}</a> : p.name}{p.paper && <small>on paper only: “{p.paper}”</small>}</td>
          <td>“{p.words}”<small>{p.field}</small></td>
          <td>{p.date || <span className="pv-none">—</span>}</td>
        </tr>)}</tbody>
      </table></div>
    </section>}

    <section aria-labelledby="cite">
      <h2 id="cite">Citation</h2>
      {w.file.records.map(r => <div key={r.id} className="pv-cite"><span>{citeText(r.cite)}{r.cite.text_of && <small>{r.cite.text_of}</small>}</span><CopyButton text={citeText(r.cite)} /></div>)}
    </section>
  </div>;
}

export function RecordPage({ id }: { id: string }) {
  const load = useLoad<WorkAnswer>(`file|${id}`, s => works.work(id, s));
  return <div className="pv">
    <PvHeader />
    <main className="pv-main pv-page" id="pv-main">
      {load.error ? <div className="pv-empty pv-empty-flush"><h2>{load.missing ? "Record not found" : "Couldn’t load this record"}</h2><p>{load.missing ? "Its identifier may have changed in a newer data release." : load.error}</p>
        <p className="pv-empty-actions">{!load.missing && <button type="button" className="pv-btn is-primary" onClick={load.retry}>Retry</button>}<a className="pv-btn" href={findUrl(EMPTY_FIND)}>Open Records</a></p></div>
        : !load.data ? <div className="pv-skel-block pv-read-page" aria-busy="true" aria-label="Loading"><i style={{ width: "30%" }} /><i style={{ width: "55%" }} /><i style={{ width: "90%" }} /><i style={{ width: "84%" }} /><i style={{ width: "70%" }} /><i style={{ width: "88%" }} /></div>
        : <File w={load.data} />}
    </main>
  </div>;
}
