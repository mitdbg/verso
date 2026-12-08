/**
 * A work's research file: the parts of the work page that show each record as itself (services/atlas/workfile.py).
 * Built from the shared pieces: the facts list, the list row, the section, the image viewer, the copy button.
 * Nothing here writes a sentence about a work. Every word set in the record face is a record's own.
 */
import { useState } from "react";
import { ArrowSquareOut } from "@phosphor-icons/react";
import { Facts, citeText, type Fact } from "./Detail";
import { ImageViewer, RecordPicture } from "./ImageViewer";
import { CopyButton, Rows, type RowData } from "./lists";
import { InfoTip, Section } from "./ui";
import { type FileNumber, type FileRecord, type WorkFile } from "./provenanceWorks";
import { fileAnchor } from "./WorkPath";

const DESCRIBES = ["notice", "museum", "card", "wikidata"];
const SHOWN_IMAGES = 4;
const READING_LABEL = "Machine reading by the National Archives";
const anchor = fileAnchor;
const same = (a: string, b: string) => a.replace(/\s+/g, "").toLowerCase() === b.replace(/\s+/g, "").toLowerCase();
/** A window of text the export cut from a longer sentence reads as cut. */
const clipped = (text: string) => `${/^[A-ZÀ-Ý0-9"«(]/.test(text) ? "" : "… "}${text}${/[.;:!?»")]$/.test(text) ? "" : " …"}`;
/** A card's name is the one name the National Archives' catalogue files it under: the artist on some cards, the presumed owner or a dealer on others. */
const catalogued = (name: string | null) => name ? `catalogued under ${name}` : "";

/** What the search box reads as this number: "Munich 8757", "MNR 442". */
function numberQuery(n: FileNumber): string {
  if (n.kind === "munich") return `Munich ${n.value}`;
  if (n.kind === "linz") return `Linz ${n.value}`;
  if (n.kind === "mnr" || n.kind === "jdp") return `${n.kind.toUpperCase()} ${n.norm}`;
  return n.value;
}

/** A number's statements, one line for the records that write it the same way: "Munich restitution card, Munich Linz card, written 8757/Aussee 3977". */
function statedLines(n: FileNumber): FileNumber["stated"] {
  const lines: FileNumber["stated"] = [];
  for (const s of n.stated) {
    const like = lines.find(x => same(x.verbatim, s.verbatim) && x.how === s.how && x.sentence === s.sentence);
    if (like) like.from = `${like.from}, ${s.from}`;
    else lines.push({ ...s });
  }
  return lines;
}

/** How the records identify the object: what each record writes, and, where a work has several, which record writes it. */
export function identificationFacts(file: WorkFile): Fact[] {
  const tagged = file.records.filter(r => DESCRIBES.includes(r.kind)).length > 1;
  return file.identification.map(row => ({ label: row.label,
    term: row.key === "catalogue" ? <>{row.label}<InfoTip label="the name in the catalogue">The National Archives’ catalogue files each card under one name. On some cards it is the artist, on others the presumed owner or a dealer. The card itself says which.</InfoTip></> : undefined,
    value: <>{row.values.map((v, i) => <span key={i} className="at-id">
      <span lang={v.lang ?? undefined}>{v.parts.join(" · ")}</span>
      {tagged && <span className="at-from">{v.from.join(", ")}</span>}</span>)}</> }));
}

/** "Also Trinkgelage in einem Gartensaal (Wikidata)": the other titles the work's records use. */
export function OtherTitles({ file }: { file: WorkFile }) {
  if (!file.titles.length) return null;
  return <>Also {file.titles.map((t, i) => <span key={t.title}>{i > 0 && "; "}<span className="at-also-title">{t.title}</span> <span className="at-muted">({t.from.join(", ")})</span></span>)}</>;
}

/** Every number the records state, each opening the search for it, and the other records that state the same numbers. */
export function NumbersSection({ file, onSearch, onOpen }: { file: WorkFile; onSearch: (q: string) => void; onOpen: (record: string) => void }) {
  const { stated, others } = file.numbers;
  if (!stated.length) return null;
  const single = file.records.length === 1;
  const kindOf = (record: string) => file.records.find(r => r.id === record)?.kind;
  const rows: RowData[] = others.items.map(o => ({ id: o.id, opens: "page", kind: `${o.label} · ${o.shares.join(", ")}`, title: o.title,
    secondary: [o.artist, catalogued(o.catalogued), o.source.ref].filter(Boolean).join(" · ") || undefined }));
  return <Section title="Numbers">
    <dl className="at-facts" aria-label="Numbers the records state">{stated.map(n => <div key={`${n.kind}:${n.norm}`}><dt>{n.label}</dt><dd>
      <button type="button" className="at-link at-n" title="Every work whose records state this number" onClick={() => onSearch(numberQuery(n))}>{n.value}</button>
      {statedLines(n).map((s, i) => {
        // On a file of one record the record need not be named: only what it writes differently, or where it writes it.
        const parts = [single ? "" : s.from, same(s.verbatim, n.value) ? null : <>written <span className="at-n">{s.verbatim}</span></>, s.how !== "stated" ? s.how_words : ""].filter(Boolean);
        if (!parts.length && !s.sentence) return null;
        return <span key={i} className="at-from">{parts.map((part, j) => <span key={j}>{j > 0 && ", "}{part}</span>)}
          {s.sentence && <>{parts.length > 0 && ": "}<q lang={kindOf(s.record) === "notice" ? "fr" : undefined}>{s.how === "extracted" ? clipped(s.sentence) : s.sentence}</q></>}</span>;
      })}
    </dd></div>)}</dl>
    {others.total > 0 && <>
      <h4 className="at-chain-title at-file-sub">Other records that state these numbers<span className="at-muted"> · {others.total}{others.total > rows.length ? `, first ${rows.length} shown` : ""}</span>
        <InfoTip label="other records that state these numbers">These records state one of this work’s numbers, and nothing links them to it. Records are read together when a Wikidata item states both numbers and the artist’s family name agrees, when two cards write the same number and subject, or when they state the same MNR number.</InfoTip></h4>
      <Rows rows={rows} onOpen={row => onOpen(row.id)} label="Other records that state these numbers" />
    </>}
  </Section>;
}

/** The records of a file with three or more, each a jump to its section. */
export function RecordsIndex({ file }: { file: WorkFile }) {
  if (file.records.length < 3) return null;
  const jump = (id: string) => { const el = document.getElementById(anchor(id)); el?.scrollIntoView({ block: "start" }); el?.querySelector<HTMLElement>("h3")?.focus({ preventScroll: true }); };
  return <Section title={`Records in this file · ${file.records.length}`}>
    <ul className="at-file-index">{file.records.map(r => <li key={r.id}><button type="button" className="at-link" onClick={() => jump(r.id)}>{r.label}{r.ref && <> <span className="at-n">{r.ref}</span></>}</button></li>)}</ul>
  </Section>;
}

const OUT_LABEL: Record<string, string> = { notice: "Notice on POP", card: "National Archives", wikidata: "Wikidata", museum: "Museum’s page" };
const outLabel = (r: FileRecord) => r.url_label || OUT_LABEL[r.kind] || "Source’s page";
const OutLink = ({ r }: { r: FileRecord }) => r.url ? <a className="at-out" href={r.url} target="_blank" rel="noreferrer noopener">{outLabel(r)}<ArrowSquareOut size={12} aria-hidden="true" /><span className="at-sr"> (opens in a new tab)</span></a> : null;

/** Where the picture is when these pages may not show it: the main record's own note, with the way to it. */
export function PictureElsewhere({ file }: { file: WorkFile }) {
  const r = file.records[0];
  if (!r?.image_note) return null;
  return <p className="at-muted at-filerec-nopic">{r.image_note} <OutLink r={r} /></p>;
}

/** The words of a record a researcher lifts into their own file: its history as published, its notes, or its reading. The first line says whose words they are. */
function recordText(r: FileRecord): string {
  const h = r.history;
  const words = h?.kind === "notice" ? [h.paragraphs.map(p => p.fr).join("\n\n"), r.notes.map(n => `${n.n ? `(${n.n}) ` : ""}${n.text}`).join("\n")].filter(Boolean).join("\n\n")
    : h?.kind === "museum" ? h.lines.join(" ") : r.reading.map(x => x.text).join("\n\n");
  if (!words) return "";
  const whose = [[r.cite.source, r.cite.identifier].filter(Boolean).join(", "), r.cite.text_of].filter(Boolean).join(". ");
  return `${whose}.\n\n${words}`;
}

/** One record of the file, as itself: holder and reference, why it is read with the work, its own account, its fields. */
export function RecordSheet({ r, main, generation, machineNote, noteShown, pictureFile, onOpen }: { r: FileRecord; main: boolean; generation: string; machineNote: string;
  /** Opens another record's page: a field whose value is a record's id (a lot's "Sale") is a button to it. */ onOpen?: (record: string) => void;
  /** The page has already said where this record's picture is. */ noteShown?: boolean;
  /** The picture the page already shows at its head: a record's same image is not shown twice. */ pictureFile?: string | null }) {
  const [viewer, setViewer] = useState(false);
  const id = anchor(r.id);
  const h = r.history;
  const lang = r.kind === "notice" ? "fr" : h?.kind === "museum" ? h.lang ?? undefined : undefined;
  const citation = citeText({ title: [r.cite.title, r.cite.artist].filter(Boolean).join(". "), source: r.cite.source, identifier: r.cite.identifier, uri: r.cite.uri, generation });
  const text = recordText(r);
  const images = r.images.filter(image => !image.file || image.file !== pictureFile);
  const facts: Fact[] = r.facts.map(f => ({ label: f.label, value: f.record && onOpen
    ? <button type="button" className="at-link" onClick={() => onOpen(f.record!)}>{f.value}</button>
    : <span lang={f.lang ?? undefined}>{f.value}</span> }));
  const credit = images[0] ? [images[0].source, images[0].rights].filter(Boolean).join(". ") : "";
  const named = [r.title, r.artist, catalogued(r.catalogued)].filter(Boolean).join(" · ");
  return <section className="at-section at-filerec" id={id} aria-labelledby={`${id}-h`}>
    <div className="at-section-head"><h3 id={`${id}-h`} tabIndex={-1}>{r.label}{r.ref && <span className="at-n at-filerec-ref">{r.ref}</span>}</h3></div>
    {!main && named && <p className="at-filerec-as" lang={lang}>{named}</p>}
    {r.why.length > 0 && <p className="at-muted at-filerec-why">Read with this work: {r.why.join(" ")}</p>}
    {r.kind_note && <p className="at-muted at-filerec-why">{r.kind_note}</p>}
    {images.length > 0 && <>
      <div className="at-card-images">{images.slice(0, SHOWN_IMAGES).map((image, i) => <figure key={image.file || image.url || i} className="at-figure">
        <RecordPicture image={image} onOpen={() => setViewer(true)} />{images.length > 1 && <figcaption className="at-caption">Image {i + 1}</figcaption>}</figure>)}</div>
      <p className="at-caption">{credit}{credit && !/[.!?]$/.test(credit) ? "." : ""} <button type="button" className="at-link" onClick={() => setViewer(true)}>
        {images.length > 1 ? `Open the ${images.length} images side by side` : "Open large"}{r.reading.length > 0 ? ", with the reading" : ""}</button></p>
      {viewer && <ImageViewer images={images} title={[r.label, r.ref].filter(Boolean).join(" ")} onClose={() => setViewer(false)}
        readings={r.reading.length ? images.map((_, i) => r.reading.find(x => x.image === i + 1)?.text) : undefined} readingLabel={READING_LABEL} />}
    </>}
    {h?.kind === "notice" && <>
      <h4 className="at-chain-title">History<span className="at-muted"> · the notice’s Historique{h.translated ? "; under each paragraph, a machine translation" : ""}</span></h4>
      <div className="at-paras">{h.paragraphs.map((p, i) => <div key={i} className="at-para">
        <p lang="fr">{p.fr}</p>
        {h.translated && <p className="at-para-aid">{p.en.map((x, j) => x.en !== undefined ? <span key={j}>{x.en} </span> : <span key={j} lang="fr">{x.fr} </span>)}</p>}
      </div>)}</div>
    </>}
    {r.notes.length > 0 && <>
      <h4 className="at-chain-title">Notes</h4>
      <ol className="at-notelist">{r.notes.map((n, i) => <li key={i}><span className="at-n">{n.n ? `(${n.n})` : ""}</span><span lang="fr">{n.text}</span></li>)}</ol>
    </>}
    {h?.kind === "museum" && <>
      <h4 className="at-chain-title">Ownership history<span className="at-muted"> · as published by the museum</span></h4>
      <ol className="at-lines" lang={h.lang ?? undefined}>{h.lines.map((line, i) => <li key={i}>{line}</li>)}</ol>
      {h.note_marks.length > 0 && <p className="at-muted at-chain-foot">The museum’s notes [1]{h.note_marks.length > 1 ? ` to [${h.note_marks.length}]` : ""} are not in this data.</p>}
    </>}
    {r.reading.length > 0 && <>
      <h4 className="at-chain-title at-file-sub">Machine reading<span className="at-muted"> · by the National Archives</span><InfoTip label="the machine reading">{machineNote}</InfoTip></h4>
      {r.reading.map(x => <div key={x.image}>{r.reading.length > 1 && <p className="at-cardread-label">Image {x.image}</p>}<pre className="at-cardread">{x.text}</pre></div>)}
    </>}
    <Facts facts={facts} label={`${r.label}: its own fields`} className="at-facts at-filerec-facts" />
    {(r.licence || r.source_note || r.credit) && <dl className="at-attrs">
      {r.licence && <div><dt>Licence</dt><dd>{r.licence}</dd></div>}
      {r.source_note && <div><dt>Note from the source</dt><dd>{r.source_note}</dd></div>}
      {r.credit && <div><dt>Credit</dt><dd>{r.credit}</dd></div>}
    </dl>}
    {r.blocks.map(b => <div key={b.label}><h4 className="at-chain-title">{b.label}</h4><p className="at-filerec-block" lang={b.lang ?? undefined}>{b.value}</p></div>)}
    {r.image_note && !noteShown && <p className="at-muted at-chain-foot">{r.image_note}</p>}
    <p className="at-actions">
      <OutLink r={r} />
      <CopyButton className="at-action" text={() => citation} label="Copy citation" />
      {text && <CopyButton className="at-action" text={() => text} label="Copy text" />}
    </p>
    {/* A ledger entry and a photo have shown every field they have. */}
    {r.kind !== "ledger" && r.kind !== "photo" && <details className="at-more at-filerec-fields"><summary>All {r.fields.length} fields of this record</summary>
      <dl className="at-attrs">{r.fields.map((f, i) => <div key={i}><dt lang={f.lang}>{f.label}</dt><dd lang={f.lang}>{f.value}</dd></div>)}</dl>
    </details>}
  </section>;
}
