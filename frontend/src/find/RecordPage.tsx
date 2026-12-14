/**
 * Archival Work Dossier (/provenance/file/<id>).
 * Museum catalogue raisonné layout: centered 2-column monograph hero (matted
 * primary plate + thumbnail strip on the left, concise curatorial tombstone and
 * streamlined actions on the right), followed by single-row section tabs for
 * Overview & Provenance, a 2-column Source Record Reader, Scans & Photos
 * contact sheet, deduplicated Related & Leads, and Citations.
 */
import { lazy, Suspense, useEffect, useMemo, useState } from "react";
import { useLoad } from "../useLoad";
import {
  dossierHref,
  fmt,
  ocrExportHref,
  works,
  type FileRecord,
  type GraphContextAnswer,
  type LeadsAnswer,
  type OcrReviewEntry,
  type ProvConfig,
  type SourceInfo,
  type WorkAnswer,
} from "../provenanceWorks";
import { compareUrl, imageSrc } from "./compareModel";
import { EMPTY_FIND, findUrl, plainWords } from "./findModel";
import { citeText, compareIds, dedupePlaceLines, fileUrl, identLabel, parseProvenanceTimeline, placeLines, kindWord } from "./recordModel";
import { PvHeader } from "./PvHeader";
import { VisualSearchModal, type VisualSearchSeedRecord } from "./VisualSearchModal";
import { pinToCase, removeFromCase, useCaseStore } from "./caseStore";
import { collectionUrl, entityUrl, FRAMEWORKS_PATH, MAP_VIEW, OCR_QUEUE_PATH, saleUrl } from "./placesModel";
import "./find.css";

const DossierMiniMap = lazy(() => import("./DossierMiniMap"));

type DossierTab = "overview" | "records" | "media" | "related" | "citations";

interface MediaPlate {
  key: string;
  src: string;
  caption: string;
  rights: string;
  sourceLabel: string;
  recordId: string;
  rank: number;
}

const PAINTING_KINDS = new Set(["museum", "museum_open", "wikidata", "notice", "met_openaccess", "aic_openaccess", "cleveland_openaccess", "smk_public_domain"]);
const ARTWORK_KINDS = new Set([...PAINTING_KINDS, "photo"]);
const LEAD_KINDS = new Set(["commission_ruling", "lostart_report", "loss_entry"]);
const IGNORED_OCR_LABELS = /^(?:ocr.?adapter|ocr.?model|ocr.?family|model|family|adapter|confidence)$/i;

const DEFAULT_CARD_OCR_FIELDS = [
  "presumed_owner",
  "history_ownership",
  "depot_possessor",
  "subject",
  "classification",
  "measurements",
  "material",
];

const DOSSIER_OCR_LABELS: Record<string, string> = {
  presumed_owner: "Presumed Owner",
  history_ownership: "Ownership History",
  depot_possessor: "Depot / Possessor",
  subject: "Subject",
  classification: "Classification",
  measurements: "Dimensions",
  material: "Medium / Material",
  artist: "Artist",
  title: "Title",
  munich_no: "Munich No.",
  linz_no: "Linz No.",
  err_no: "ERR No.",
};

const ocrFieldTitle = (k: string) =>
  DOSSIER_OCR_LABELS[k] || k.replace(/_/g, " ").replace(/\b\w/g, c => c.toUpperCase());

function cleanVerbatim(text: string): string {
  return text.replace(/^[\s·•]+|[\s·•]+$/g, "").trim();
}

function CopyButton({ text, label = "Copy", className = "pv-btn" }: { text: string; label?: string; className?: string }) {
  const [done, setDone] = useState(false);
  return (
    <button
      type="button"
      className={className}
      onClick={() => {
        void navigator.clipboard?.writeText(text).then(() => {
          setDone(true);
          setTimeout(() => setDone(false), 2000);
        });
      }}
    >
      {done ? "Copied" : label}
    </button>
  );
}

/** Inline darkroom scan viewer with zoom and 90-degree rotation. */
function ScanLightbox({
  src,
  caption,
  onClose,
}: {
  src: string;
  caption: string;
  onClose: () => void;
}) {
  const [zoom, setZoom] = useState(1);
  const [angle, setAngle] = useState(0);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="pv-lightbox-backdrop" role="dialog" aria-modal="true" aria-label={caption} onClick={onClose}>
      <div className="pv-lightbox-bar" onClick={e => e.stopPropagation()}>
        <span className="pv-lightbox-cap">{caption}</span>
        <button type="button" className="pv-btn pv-btn-sm" onClick={() => setZoom(z => Math.max(0.5, z / 1.35))}>−</button>
        <span className="pv-mono-id" style={{ color: "#e4e4e7" }}>{Math.round(zoom * 100)}%</span>
        <button type="button" className="pv-btn pv-btn-sm" onClick={() => setZoom(z => Math.min(5, z * 1.35))}>+</button>
        <button type="button" className="pv-btn pv-btn-sm" onClick={() => setAngle(a => (a + 90) % 360)}>Rotate 90°</button>
        <button type="button" className="pv-btn pv-btn-sm" onClick={() => { setZoom(1); setAngle(0); }}>Reset</button>
        <a className="pv-btn pv-btn-sm" href={src} target="_blank" rel="noreferrer">Open raw</a>
        <button type="button" className="pv-btn pv-btn-sm is-primary" onClick={onClose}>Close</button>
      </div>
      <div className="pv-lightbox-stage" onClick={e => e.stopPropagation()}>
        <img
          src={src}
          alt={caption}
          style={{
            transform: `scale(${zoom}) rotate(${angle}deg)`,
          }}
        />
      </div>
    </div>
  );
}

/** A record's images, each beside its transcription where present. */
function RecordImages({
  r,
  reading,
  onInspect,
}: {
  r: FileRecord;
  reading: string;
  onInspect: (src: string, caption: string) => void;
}) {
  if (!r.images.length) return r.image_note ? <p className="pv-meta">{r.image_note}</p> : null;
  const readings = new Map(r.reading.map(x => [x.image, x.text]));
  const inspectWord = ARTWORK_KINDS.has(r.kind) ? "View full image" : "View scan";
  return (
    <>
      <div className="pv-scans">
        {r.images.map((image, i) => {
          const text = readings.get(i + 1);
          const src = imageSrc(image);
          return (
            <div key={i} className={text ? "pv-scan-row" : "pv-scan-row is-alone"}>
              <button
                type="button"
                className="pv-scan pv-scan-btn"
                title={inspectWord}
                onClick={() => onInspect(src, image.caption)}
              >
                <img src={src} alt={image.caption} loading="lazy" />
              </button>
              <p className="pv-meta pv-scan-cap">
                {image.caption}{image.rights ? ` · ${image.rights}` : ""} ·{" "}
                <button type="button" className="pv-link pv-link-flush" onClick={() => onInspect(src, image.caption)}>
                  {inspectWord}
                </button>
              </p>
              {text && <pre className="pv-read" tabIndex={0} aria-label={`Transcription, image ${i + 1}`}>{text}</pre>}
            </div>
          );
        })}
      </div>
      {r.reading.length > 0 && (
        <p className="pv-meta pv-read-note">
          Transcription: {reading.includes("National Archives") ? "National Archives OCR" : "Automated transcription"}. Verify against the scan.
        </p>
      )}
    </>
  );
}

function HistoryBlock({ r }: { r: FileRecord }) {
  const h = r.history;
  const [expanded, setExpanded] = useState(false);
  const steps = useMemo(() => (h && h.kind !== "notice" ? parseProvenanceTimeline(h.lines) : []), [h]);

  if (!h) return null;
  if (h.kind === "notice") {
    return (
      <div className="pv-dossier-hist">
        <h3 className="pv-h3">
          Provenance Narrative
          <span className="pv-h2n">{[r.label, r.ref].filter(Boolean).join(" · ")}</span>
        </h3>
        <div className="pv-hist">
          <div className="pv-hist-head">Original wording</div>
          {h.translated && <div className="pv-hist-head">English translation</div>}
          {h.paragraphs.map((p, i) => [
            <p key={`o${i}`} lang="fr">{p.fr}</p>,
            h.translated && <p key={`t${i}`} className="pv-hist-en">{p.en.map(s => s.en || s.fr || "").join(" ")}</p>,
          ])}
        </div>
        {r.notes.length > 0 && (
          <ol className="pv-notes">
            {r.notes.map(n => <li key={n.n}><b>{n.n}</b><span>{n.text}</span></li>)}
          </ol>
        )}
      </div>
    );
  }

  const MAX_VISIBLE = 8;
  const needsFold = steps.length > MAX_VISIBLE;
  const shown = expanded || !needsFold ? steps : steps.slice(0, MAX_VISIBLE);

  return (
    <div className="pv-dossier-hist">
      <h3 className="pv-h3">
        Ownership Chronology
        <span className="pv-h2n">
          {[r.label, r.ref, `${fmt(steps.length)} ${steps.length === 1 ? "step" : "steps"}`].filter(Boolean).join(" · ")}
        </span>
      </h3>
      <ol className="pv-timeline" lang={h.lang || undefined}>
        {shown.map(step => (
          <li key={step.n} className={`pv-tl-item${step.wartime ? " is-wartime" : ""}${step.isEllipsis ? " is-gap" : ""}`}>
            {step.gapBefore && (
              <div className="pv-tl-gap-banner" role="note">
                <span>Undocumented interval ({step.gapBefore.from}–{step.gapBefore.to}) · spans 1933–1945</span>
              </div>
            )}
            <div className="pv-tl-row">
              <span className="pv-tl-year">{step.yearLabel || "Undated"}</span>
              <span className="pv-tl-axis" aria-hidden="true"><i /></span>
              <div className="pv-tl-body">
                <p className="pv-tl-text">
                  {step.text}
                  {step.wartime && <em className="pv-tl-war-flag">1933–1945</em>}
                </p>
                {step.notes.length > 0 && (
                  <div className="pv-tl-notes">
                    {step.notes.map((n, j) => <span key={j}>{n}</span>)}
                  </div>
                )}
              </div>
            </div>
          </li>
        ))}
      </ol>
      {needsFold && (
        <p className="pv-tl-more">
          <button type="button" className="pv-link pv-link-flush" onClick={() => setExpanded(e => !e)}>
            {expanded ? "Show fewer steps" : `Show all ${fmt(steps.length)} ownership steps`}
          </button>
        </p>
      )}
    </div>
  );
}

function StructuredOcrPanel({ r }: { r: FileRecord }) {
  const ocrFields = r.fields.filter(f =>
    /^(?:ocr|lora|presumed owner \(ocr\)|history.*ocr|dhm)/i.test(f.label) && !IGNORED_OCR_LABELS.test(f.label.trim()),
  );
  const adapterField = r.fields.find(f => /^ocr.?adapter$/i.test(f.label));
  const isCard = r.kind === "card" || r.id.startsWith("card:");

  const [review, setReview] = useState<OcrReviewEntry | null>(null);
  const [serverEnabled, setServerEnabled] = useState<boolean>(false);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState("");

  useEffect(() => {
    if (!isCard && !ocrFields.length) return;
    const ctrl = new AbortController();
    works
      .ocrReview(r.id, ctrl.signal)
      .then(res => {
        setServerEnabled(res.enabled);
        setReview(res.review);
      })
      .catch(() => { /* read-only server */ });
    return () => ctrl.abort();
  }, [r.id, isCard, ocrFields.length]);

  if (!ocrFields.length && !review && !isCard) return null;

  const startEdit = () => {
    const initial: Record<string, string> = {};
    if (review?.fields) Object.assign(initial, review.fields);
    for (const f of ocrFields) {
      const key = f.label.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "");
      if (!(key in initial)) initial[key] = f.value;
    }
    for (const k of DEFAULT_CARD_OCR_FIELDS) {
      if (!(k in initial)) initial[k] = "";
    }
    setDraft(initial);
    setNote(review?.note || "");
    setMsg("");
    setEditing(true);
  };

  const saveReview = async (status: "verified" | "corrected" | "flagged") => {
    setSaving(true);
    setMsg("");
    try {
      const saved = await works.saveOcrReview({
        record_id: r.id,
        status,
        fields: draft,
        note,
        adapter: adapterField?.value || "",
      });
      setReview(saved);
      setEditing(false);
      setMsg(`Saved as ${saved.status}.`);
    } catch (err) {
      setMsg(err instanceof Error ? err.message : "Could not save transcription.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="pv-ocr-panel" role="region" aria-label="Structured card transcription">
      <div className="pv-ocr-head">
        <span className="pv-plate-label">Structured Card Transcription</span>
        {review && (
          <span className="pv-dot-status is-verified">
            <i aria-hidden="true" />
            {review.status.charAt(0).toUpperCase() + review.status.slice(1)}
          </span>
        )}
        <span className="pv-meta">Verify extracted fields against the primary scan above.</span>
        {serverEnabled && !editing && (
          <button type="button" className="pv-btn pv-btn-sm" style={{ marginLeft: "auto" }} onClick={startEdit}>
            {review ? "Edit transcription" : "Verify / Correct"}
          </button>
        )}
      </div>

      {review && !editing && (
        <>
          <dl className="pv-facts-list">
            {Object.entries(review.fields)
              .filter(([, v]) => v)
              .map(([k, v]) => (
                <div key={k}>
                  <dt>{ocrFieldTitle(k)}</dt>
                  <dd>{v}</dd>
                </div>
              ))}
          </dl>
          {review.note && <p className="pv-meta" style={{ marginTop: 6 }}>Note: {review.note}</p>}
          <p className="pv-meta" style={{ marginTop: 6 }}>
            <a href={ocrExportHref} download>Export JSONL</a>
            {" · "}
            <a href={OCR_QUEUE_PATH}>Open OCR Queue</a>
          </p>
        </>
      )}

      {!review && !editing && ocrFields.length > 0 && (
        <dl className="pv-facts-list">
          {ocrFields.map((f, i) => (
            <div key={i}>
              <dt>{f.label.replace(/\s*\(OCR\)\s*$/i, "")}</dt>
              <dd lang={f.lang || undefined}>{f.value}</dd>
            </div>
          ))}
        </dl>
      )}

      {editing && (
        <div className="pv-ocr-edit-grid">
          {Object.entries(draft).map(([k, v]) => (
            <div key={k} className="pv-ocr-edit-row">
              <label htmlFor={`ocr-${r.id}-${k}`}>{ocrFieldTitle(k)}</label>
              {k.includes("history") || v.length > 90 ? (
                <textarea
                  id={`ocr-${r.id}-${k}`}
                  rows={2}
                  value={v}
                  onChange={e => setDraft(d => ({ ...d, [k]: e.target.value }))}
                />
              ) : (
                <input
                  id={`ocr-${r.id}-${k}`}
                  value={v}
                  onChange={e => setDraft(d => ({ ...d, [k]: e.target.value }))}
                />
              )}
            </div>
          ))}
          <div className="pv-ocr-edit-row">
            <label htmlFor={`ocr-${r.id}-note`}>Note</label>
            <input
              id={`ocr-${r.id}-note`}
              placeholder="Handwriting, stamps, or legibility notes"
              value={note}
              onChange={e => setNote(e.target.value)}
            />
          </div>
          <div className="pv-ocr-edit-foot">
            <button type="button" className="pv-btn is-primary" disabled={saving} onClick={() => void saveReview("corrected")}>
              {saving ? "Saving…" : "Save corrections"}
            </button>
            <button type="button" className="pv-btn" disabled={saving} onClick={() => void saveReview("verified")}>
              Mark verified
            </button>
            <button type="button" className="pv-btn" disabled={saving} onClick={() => void saveReview("flagged")}>
              Flag illegible
            </button>
            <button type="button" className="pv-link" onClick={() => setEditing(false)}>Cancel</button>
          </div>
        </div>
      )}
      {msg && <p className="pv-meta" style={{ marginTop: 6 }}>{msg}</p>}
    </div>
  );
}

/** Concise tombstone row that collapses overly long multi-record lists cleanly. */
function TombstoneField({
  label,
  values,
  multiRecord,
}: {
  label: string;
  values: { parts: string[]; from: string[]; lang?: string | null }[];
  multiRecord: boolean;
}) {
  const [expanded, setExpanded] = useState(false);
  const longSingle = values.length === 1 && values[0].parts.join(" · ").length > 210;
  const maxShown = 2;
  const needsFold = values.length > maxShown || longSingle;
  const shown = expanded ? values : values.slice(0, maxShown);

  return (
    <div className="pv-tomb-row">
      <dt>{label}</dt>
      <dd>
        {shown.map((v, i) => {
          const joined = v.parts.join(" · ");
          const text = !expanded && longSingle ? `${joined.slice(0, 195).trimEnd()}…` : joined;
          return (
            <span key={i} className="pv-tomb-val" lang={v.lang || undefined}>
              {text}
              {multiRecord && v.from.length > 0 && <small>{v.from[0]}</small>}
            </span>
          );
        })}
        {needsFold && (
          <button type="button" className="pv-link pv-link-flush" onClick={() => setExpanded(e => !e)}>
            {expanded ? "Show less" : longSingle ? "Read full text" : `+ ${values.length - maxShown} more across linked records`}
          </button>
        )}
      </dd>
    </div>
  );
}

function RecordReaderDetail({
  r,
  reading,
  sources,
  onInspect,
}: {
  r: FileRecord;
  reading: string;
  sources?: SourceInfo[];
  onInspect: (src: string, caption: string) => void;
}) {
  const kind = kindWord(r, sources);
  const isLead = LEAD_KINDS.has(r.kind);
  const cleanFields = r.fields.filter(f => !IGNORED_OCR_LABELS.test(f.label.trim()));

  return (
    <article className="pv-reader-detail">
      <header className="pv-reader-head">
        <div>
          <p className="pv-plate-label">{r.label || kind}</p>
          <h3 className="pv-reader-title">{r.title || r.ref || r.id}</h3>
          <p className="pv-meta">
            {[r.ref, r.catalogued ? `catalogue name: ${r.catalogued}` : "", r.id].filter(Boolean).join(" · ")}
          </p>
        </div>
        {r.url && (
          <a className="pv-btn pv-btn-sm" href={r.url} target="_blank" rel="noreferrer">
            {r.url_label || "Primary archive"} ↗
          </a>
        )}
      </header>

      {isLead && (
        <div className="pv-lead" role="note">
          <b>Researcher lead</b>
          <span>Reported loss, claim, or commission opinion for verification against primary sources — never an automated determination.</span>
        </div>
      )}
      {r.why.length > 0 && <p className="pv-why-read">Linked: {r.why.join(" ")}</p>}
      {r.kind_note && <p className="pv-meta" style={{ marginBottom: 12 }}>{r.kind_note}</p>}

      <RecordImages r={r} reading={reading} onInspect={onInspect} />
      <StructuredOcrPanel r={r} />
      <HistoryBlock r={r} />

      {r.facts.length > 0 && (
        <dl className="pv-facts-list">
          {r.facts.map((f, i) => (
            <div key={i}>
              <dt>{f.label}</dt>
              <dd lang={f.lang || undefined}>{f.record ? <a href={fileUrl(f.record)}>{f.value}</a> : f.value}</dd>
            </div>
          ))}
        </dl>
      )}
      {r.blocks.map((b, i) => (
        <div key={i} className="pv-block">
          <h4 className="pv-h3">{b.label}</h4>
          <p lang={b.lang || undefined}>{b.value}</p>
        </div>
      ))}
      {cleanFields.length > 0 && (
        <details className="pv-all">
          <summary>All source fields ({fmt(cleanFields.length)})</summary>
          <dl className="pv-facts-list">
            {cleanFields.map((f, i) => (
              <div key={i}>
                <dt>{f.label}</dt>
                <dd lang={f.lang || undefined}>{f.value}</dd>
              </div>
            ))}
          </dl>
        </details>
      )}
      {(r.licence || r.source_note || r.credit) && (
        <p className="pv-meta" style={{ marginTop: 14 }}>{[r.licence, r.source_note, r.credit].filter(Boolean).join(" ")}</p>
      )}
    </article>
  );
}

function File({ w }: { w: WorkAnswer }) {
  const sources = useLoad<ProvConfig>("prov-config", s => works.config(s)).data?.sources;
  const leadsLoad = useLoad<LeadsAnswer>(`leads|${w.id}`, s => works.leads(w.id, 12, s));
  const graphLoad = useLoad<GraphContextAnswer>(`graph-ctx|${w.id}`, s => works.graphContext(w.id, s));
  const graphCtx = graphLoad.data;
  const { items: caseItems } = useCaseStore();

  // Prefer the record matching the requested URL id as focal record!
  const focal = useMemo(
    () => w.file.records.find(r => r.id === w.id) ?? w.file.records[0],
    [w.file.records, w.id],
  );
  const orderedRecords = useMemo(() => {
    if (!focal) return w.file.records;
    return [focal, ...w.file.records.filter(r => r.id !== focal.id)];
  }, [w.file.records, focal]);

  // Collect every unique image across the work, prioritizing color museum/Wikidata paintings -> Munich photos -> card scans
  const allMedia = useMemo<MediaPlate[]>(() => {
    const seen = new Set<string>();
    const list: MediaPlate[] = [];
    const push = (plate: MediaPlate) => {
      if (seen.has(plate.src)) return;
      seen.add(plate.src);
      list.push(plate);
    };
    if (w.picture?.file) {
      push({
        key: `pic:${w.picture.file}`,
        src: `/api/atlas/provenance/images/${encodeURIComponent(w.picture.file)}`,
        caption: w.picture.caption || w.picture.title,
        rights: "",
        sourceLabel: focal?.label || w.kind_label || "Archive",
        recordId: focal?.id || w.id,
        rank: 0,
      });
    }
    for (const r of orderedRecords) {
      const rank = PAINTING_KINDS.has(r.kind) ? 1 : r.kind === "photo" ? 2 : 3;
      for (let i = 0; i < r.images.length; i++) {
        const img = r.images[i];
        push({
          key: `${r.id}:${i}`,
          src: imageSrc(img),
          caption: img.caption || r.title || r.label,
          rights: img.rights || "",
          sourceLabel: [r.label, r.ref].filter(Boolean).join(" · "),
          recordId: r.id,
          rank,
        });
      }
    }
    return list.sort((a, b) => a.rank - b.rank);
  }, [w.picture, w.kind_label, w.id, focal, orderedRecords]);

  const [heroIdx, setHeroIdx] = useState(0);
  const [tab, setTab] = useState<DossierTab>("overview");
  const [similarSeed, setSimilarSeed] = useState<VisualSearchSeedRecord | null>(null);
  const [selectedRecId, setSelectedRecId] = useState(() => focal?.id || w.file.records[0]?.id || "");
  const [showAllTitles, setShowAllTitles] = useState(false);
  const [showAllStops, setShowAllStops] = useState(false);
  const [lightbox, setLightbox] = useState<{ src: string; caption: string } | null>(null);

  useEffect(() => {
    setHeroIdx(0);
    setSelectedRecId(focal?.id || w.file.records[0]?.id || "");
  }, [w.id, focal, w.file.records]);

  const pinned = caseItems.some(i => i.key === w.id || i.ids.includes(w.id));
  const title = focal?.title || w.summary?.title || "Untitled";
  const artist =
    focal?.facts.find(f => /artist|auteur|creator/i.test(f.label))?.value ||
    w.summary?.artist ||
    focal?.catalogued ||
    "";
  const others = w.file.numbers.others;
  const places = useMemo(() => dedupePlaceLines(placeLines(w.stops)), [w.stops]);
  const ids = useMemo(() => compareIds(w), [w]);
  const historyRecords = useMemo(() => orderedRecords.filter(r => !!r.history), [orderedRecords]);

  // Deduplicate cross-source leads that already appear in Related records (`others`)
  const relatedIds = useMemo(() => new Set(others.items.map(o => o.id)), [others.items]);
  const uniqueLeads = useMemo(
    () => (leadsLoad.data?.leads || []).filter(l => !relatedIds.has(l.id)),
    [leadsLoad.data, relatedIds],
  );
  const totalRelated = others.total + uniqueLeads.length;

  const activeHero = allMedia[Math.min(heroIdx, Math.max(0, allMedia.length - 1))] || null;
  const activeRecord = orderedRecords.find(r => r.id === selectedRecId) ?? orderedRecords[0];

  const askPrompt = `Summarize all provenance records, identifiers, locations, and any discrepancies for "${title}" (${w.id}).`;
  const askHref = `/provenance/ask?q=${encodeURIComponent(askPrompt)}`;
  const mapHref = places[0]?.id ? `${MAP_VIEW}&at=${encodeURIComponent(places[0].id)}` : `${MAP_VIEW}&q=${encodeURIComponent(title)}`;

  useEffect(() => { document.title = `${title} · Verso`; }, [title]);

  const togglePin = () => {
    if (pinned) void removeFromCase(w.id);
    else void pinToCase({ id: w.id, title, artist, kind: focal?.label || w.kind_label || "" });
  };

  // Deduplicate alternate titles cleanly
  const altTitles = useMemo(() => {
    const out: { title: string; from: string }[] = [];
    const seen = new Set<string>([title.trim().toLowerCase()]);
    for (const t of w.file.titles) {
      const k = t.title.trim().toLowerCase();
      if (!k || seen.has(k)) continue;
      seen.add(k);
      out.push({ title: t.title, from: t.from[0] || "" });
    }
    return out;
  }, [w.file.titles, title]);

  const shownStops = showAllStops ? places : places.slice(0, 12);
  const multiRecord = orderedRecords.length > 1;

  return (
    <div className="pv-dossier-wrap">
      <nav className="pv-dossier-crumb" aria-label="Breadcrumb">
        <a
          href={findUrl(EMPTY_FIND)}
          onClick={e => {
            if (history.length > 1 && document.referrer.includes("/provenance/find")) {
              e.preventDefault();
              history.back();
            }
          }}
        >
          ← Back to Explore
        </a>
        <span aria-hidden="true">·</span>
        <span className="pv-mono-id">{w.id}</span>
      </nav>

      {/* 1. Museum Monograph Hero: Illuminated Plate + Concise Curatorial Tombstone */}
      <header className={`pv-dossier-hero${activeHero ? "" : " is-text-only"}`}>
        {activeHero && (
          <div className="pv-dossier-visual">
            <figure className="pv-dossier-plate">
              <button
                type="button"
                className="pv-dossier-plate-btn"
                title="Inspect full-resolution plate"
                onClick={() => setLightbox({ src: activeHero.src, caption: activeHero.caption })}
              >
                <img src={activeHero.src} alt={activeHero.caption} />
              </button>
              <figcaption>
                <span>{activeHero.sourceLabel}</span>
                <span style={{ display: "inline-flex", gap: "0.75rem", alignItems: "center" }}>
                  <button
                    type="button"
                    className="pv-link pv-link-flush"
                    onClick={() => setSimilarSeed({ recordId: activeHero.recordId, title, previewSrc: activeHero.src })}
                  >
                    Similar photos
                  </button>
                  <button
                    type="button"
                    className="pv-link pv-link-flush"
                    onClick={() => setLightbox({ src: activeHero.src, caption: activeHero.caption })}
                  >
                    Zoom ↗
                  </button>
                </span>
              </figcaption>
            </figure>

            {allMedia.length > 1 && (
              <div className="pv-dossier-thumbs" role="group" aria-label="Archival plates and scans">
                {allMedia.slice(0, 6).map((m, idx) => (
                  <button
                    key={m.key}
                    type="button"
                    className={`pv-dossier-thumb${idx === heroIdx ? " is-on" : ""}`}
                    onClick={() => setHeroIdx(idx)}
                    title={m.sourceLabel}
                  >
                    <img src={m.src} alt="" loading="lazy" />
                  </button>
                ))}
                {allMedia.length > 6 && (
                  <button
                    type="button"
                    className="pv-dossier-thumb-more"
                    onClick={() => setTab("media")}
                  >
                    +{allMedia.length - 6}
                  </button>
                )}
              </div>
            )}
          </div>
        )}

        <div className="pv-dossier-tombstone">
          <p className="pv-dossier-eyebrow">
            {[
              focal ? focal.label || kindWord(focal, sources) : w.kind_label || "Record",
              focal?.ref,
              multiRecord ? `${fmt(orderedRecords.length)} linked records` : "",
            ]
              .filter(Boolean)
              .join(" · ")}
          </p>
          <h1 className="pv-dossier-title">{title}</h1>
          {artist && <p className="pv-dossier-artist">{artist}</p>}

          {/* Restrained 4-control action row + Export dropdown */}
          <div className="pv-dossier-bar">
            <button type="button" className={`pv-btn is-primary${pinned ? " is-pinned" : ""}`} onClick={togglePin}>
              {pinned ? "Saved in Case ✓" : "Save to Case"}
            </button>
            {ids.length > 1 && (
              <a className="pv-btn" href={compareUrl({ ids, view: "fields", differ: false })}>
                Compare {ids.length}
              </a>
            )}
            <a className="pv-btn" href={askHref}>Ask Verso</a>
            {activeHero && (
              <button
                type="button"
                className="pv-btn"
                onClick={() => setSimilarSeed({ recordId: activeHero.recordId, title, previewSrc: activeHero.src })}
              >
                Similar photos
              </button>
            )}
            <details className="pv-export-menu">
              <summary className="pv-btn">Export &amp; Cite ▾</summary>
              <div className="pv-export-pop">
                {focal && <CopyButton className="pv-export-item" text={citeText(focal.cite)} label="Copy citation" />}
                <a className="pv-export-item" href={dossierHref(w.id, "jsonld")} download>Download JSON-LD</a>
                <a className="pv-export-item" href={dossierHref(w.id, "markdown")} download>Download Markdown</a>
                {places.length > 0 && <a className="pv-export-item" href={mapHref}>View on Explore Map</a>}
                <button type="button" className="pv-export-item" onClick={() => window.print()}>Print dossier</button>
              </div>
            </details>
          </div>

          {w.differences.length > 0 && (
            <div className="pv-finding" role="note">
              <b>{w.differences.length === 1 ? "1 discrepancy" : `${fmt(w.differences.length)} discrepancies`}</b>
              <span>{plainWords(w.differences.map(d => `${d.name}: ${d.summary}`).join(" "))}</span>
            </div>
          )}

          {w.file.identification.length > 0 && (
            <dl className="pv-tomb-dl">
              {w.file.identification.map(row => (
                <TombstoneField
                  key={row.key}
                  label={identLabel(row)}
                  values={row.values}
                  multiRecord={multiRecord}
                />
              ))}
            </dl>
          )}

          {altTitles.length > 0 && (
            <div className="pv-alt-titles">
              <span className="pv-tomb-subhead">Also recorded as</span>
              <p>
                {(showAllTitles ? altTitles : altTitles.slice(0, 3))
                  .map(t => (t.from ? `${t.title} (${t.from})` : t.title))
                  .join(" · ")}
                {altTitles.length > 3 && (
                  <>
                    {" "}
                    <button type="button" className="pv-link pv-link-flush" onClick={() => setShowAllTitles(s => !s)}>
                      {showAllTitles ? "Show fewer" : `+${altTitles.length - 3} more`}
                    </button>
                  </>
                )}
              </p>
            </div>
          )}
        </div>
      </header>

      {/* 2. Single-Row Architectural Section Tabs */}
      <nav className="pv-filter-strip pv-dossier-tabs" role="tablist" aria-label="Dossier sections">
        <button type="button" role="tab" aria-selected={tab === "overview"} className={`pv-filter-tab${tab === "overview" ? " is-on" : ""}`} onClick={() => setTab("overview")}>
          <span>Overview &amp; Provenance</span>
        </button>
        <button type="button" role="tab" aria-selected={tab === "records"} className={`pv-filter-tab${tab === "records" ? " is-on" : ""}`} onClick={() => setTab("records")}>
          <span>Source Records</span>
          <em>{fmt(orderedRecords.length)}</em>
        </button>
        {allMedia.length > 0 && (
          <button type="button" role="tab" aria-selected={tab === "media"} className={`pv-filter-tab${tab === "media" ? " is-on" : ""}`} onClick={() => setTab("media")}>
            <span>Scans &amp; Photos</span>
            <em>{fmt(allMedia.length)}</em>
          </button>
        )}
        {totalRelated > 0 && (
          <button type="button" role="tab" aria-selected={tab === "related"} className={`pv-filter-tab${tab === "related" ? " is-on" : ""}`} onClick={() => setTab("related")}>
            <span>Related &amp; Leads</span>
            <em>{fmt(totalRelated)}</em>
          </button>
        )}
        <button type="button" role="tab" aria-selected={tab === "citations"} className={`pv-filter-tab${tab === "citations" ? " is-on" : ""}`} onClick={() => setTab("citations")}>
          <span>Citations</span>
          <em>{fmt(orderedRecords.length)}</em>
        </button>
      </nav>

      {/* 3. Active Section Panel */}
      <div className="pv-dossier-panel">
        {tab === "overview" && (
          <>
            {historyRecords.length > 0 && (
              <section className="pv-dossier-sec">
                <h2>Provenance History</h2>
                {historyRecords.map(r => <HistoryBlock key={r.id} r={r} />)}
              </section>
            )}

            {places.length > 0 && (
              <section className="pv-dossier-sec">
                <h2>
                  Locations &amp; Documented Stops
                  <span className="pv-h2n">{fmt(places.length)} recorded</span>
                </h2>
                <div className={w.stops.some(s => typeof s.place?.lat === "number" && typeof s.place?.lon === "number") ? "pv-loc-split" : ""}>
                  {w.stops.some(s => typeof s.place?.lat === "number" && typeof s.place?.lon === "number") && (
                    <Suspense fallback={<div className="pv-minimap pv-minimap-loading">Loading route map…</div>}>
                      <DossierMiniMap stops={w.stops} />
                    </Suspense>
                  )}
                  <div className="pv-loc-list-wrap">
                    <ol className="pv-loc-list">
                      {shownStops.map((p, i) => (
                        <li key={i}>
                          <span className="pv-loc-n">{p.n}</span>
                          <div className="pv-loc-body">
                            <div className="pv-loc-top">
                              {p.id ? <a className="pv-strong" href={`/provenance/place/${encodeURIComponent(p.id)}`}>{p.name}</a> : <strong>{p.name}</strong>}
                              {p.date && <span className="pv-loc-date">{p.date}</span>}
                            </div>
                            {(p.words || p.paper) && (
                              <p className="pv-loc-quote">
                                {p.words ? `“${p.words}”` : ""}
                                {p.paper ? ` (on paper only: “${p.paper}”)` : ""}
                                {p.field ? ` · ${p.field}` : ""}
                              </p>
                            )}
                          </div>
                        </li>
                      ))}
                    </ol>
                    {places.length > 12 && (
                      <p className="pv-loc-more">
                        <button type="button" className="pv-link pv-link-flush" onClick={() => setShowAllStops(s => !s)}>
                          {showAllStops ? "Show fewer stops" : `Show all ${fmt(places.length)} stops`}
                        </button>
                      </p>
                    )}
                  </div>
                </div>
              </section>
            )}

            {graphCtx && graphCtx.available && graphCtx.total_connections > 0 && (
              <section className="pv-dossier-sec">
                <h2>
                  Graph Connections
                  <span className="pv-h2n">{fmt(graphCtx.total_connections)} canonical links</span>
                </h2>
                <dl className="pv-tomb-dl pv-ont-dl">
                  {graphCtx.artists.length > 0 && (
                    <div className="pv-tomb-row">
                      <dt>Attributed to</dt>
                      <dd className="pv-ont-inline">
                        {graphCtx.artists.map((a, i) => (
                          <span key={a.id} className="pv-ont-item">
                            {i > 0 ? " · " : ""}
                            {a.qualifier && a.qualifier !== "by" ? <span className="pv-quiet">{a.qualifier} </span> : null}
                            <a className="pv-strong" href={entityUrl("person", a.slug)}>{a.name}</a>
                            {a.authorities.map(auth => (
                              <a
                                key={`${auth.scheme}:${auth.external_id}`}
                                className="pv-ont-tag"
                                href={auth.uri || undefined}
                                target="_blank"
                                rel="noreferrer noopener"
                              >
                                {auth.scheme.toUpperCase()} {auth.external_id}
                              </a>
                            ))}
                          </span>
                        ))}
                      </dd>
                    </div>
                  )}
                  {graphCtx.holding_orgs.length > 0 && (
                    <div className="pv-tomb-row">
                      <dt>Held by</dt>
                      <dd className="pv-ont-inline">
                        {graphCtx.holding_orgs.map((o, i) => (
                          <span key={o.id} className="pv-ont-item">
                            {i > 0 ? " · " : ""}
                            <a className="pv-strong" href={entityUrl("organization", o.slug)}>{o.name}</a>
                          </span>
                        ))}
                      </dd>
                    </div>
                  )}
                  {graphCtx.collections.length > 0 && (
                    <div className="pv-tomb-row">
                      <dt>Collections</dt>
                      <dd className="pv-ont-inline">
                        {graphCtx.collections.map((c, i) => (
                          <span key={c.id} className="pv-ont-item">
                            {i > 0 ? " · " : ""}
                            <a className="pv-strong" href={collectionUrl(c.slug)}>{c.name}</a>
                          </span>
                        ))}
                      </dd>
                    </div>
                  )}
                  {graphCtx.sales.length > 0 && (
                    <div className="pv-tomb-row">
                      <dt>Auction sale</dt>
                      <dd>
                        {graphCtx.sales.map(s => (
                          <span key={s.id} className="pv-tomb-val">
                            <a className="pv-strong" href={saleUrl(s.slug)}>{s.title}</a>
                            <small>{[s.auction_house, s.city, s.date].filter(Boolean).join(" · ")}</small>
                          </span>
                        ))}
                      </dd>
                    </div>
                  )}
                  {graphCtx.archival_units.length > 0 && (
                    <div className="pv-tomb-row">
                      <dt>Archival unit</dt>
                      <dd>
                        {graphCtx.archival_units.map(u => (
                          <span key={u.id} className="pv-tomb-val">
                            {u.title}
                            <small>{u.unit_kind.replace(/_/g, " ")}</small>
                          </span>
                        ))}
                      </dd>
                    </div>
                  )}
                  {graphCtx.classifications.length > 0 && (
                    <div className="pv-tomb-row">
                      <dt>Object type</dt>
                      <dd className="pv-ont-inline">
                        {graphCtx.classifications.map((cl, i) => (
                          <span key={cl.id} className="pv-ont-item">
                            {i > 0 ? " · " : ""}
                            {cl.uri ? (
                              <a className="pv-link pv-link-flush" href={cl.uri} target="_blank" rel="noreferrer noopener">
                                {cl.label}
                              </a>
                            ) : (
                              cl.label
                            )}
                            {cl.code && <span className="pv-ont-tag">AAT {cl.code}</span>}
                          </span>
                        ))}
                      </dd>
                    </div>
                  )}
                  {graphCtx.legal_frameworks.length > 0 && (
                    <div className="pv-tomb-row">
                      <dt>Cited framework</dt>
                      <dd>
                        {graphCtx.legal_frameworks.map(fw => (
                          <span key={fw.id} className="pv-tomb-val">
                            <a className="pv-strong" href={FRAMEWORKS_PATH}>{fw.title}</a>
                            {fw.jurisdiction && <small>{fw.jurisdiction}</small>}
                          </span>
                        ))}
                      </dd>
                    </div>
                  )}
                  {graphCtx.exact_links.length > 0 && (
                    <div className="pv-tomb-row">
                      <dt>Exact record links</dt>
                      <dd>
                        {graphCtx.exact_links.slice(0, 6).map(link => (
                          <span key={`${link.record_id}:${link.edge_type}`} className="pv-tomb-val">
                            <a className="pv-strong" href={fileUrl(link.record_id)}>{link.title}</a>
                            <small>
                              {[link.label, link.identifier_value, link.source_name].filter(Boolean).join(" · ")}
                            </small>
                          </span>
                        ))}
                      </dd>
                    </div>
                  )}
                </dl>
              </section>
            )}

            {w.file.numbers.stated.length > 0 && (
              <section className="pv-dossier-sec">
                <h2>
                  Identifiers
                  <span className="pv-h2n">{fmt(w.file.numbers.stated.length)} stated</span>
                </h2>
                <div className="pv-scroll">
                  <table className="pv-plain pv-ident-table">
                    <thead>
                      <tr>
                        <th>Type</th>
                        <th>Number</th>
                        <th>As recorded</th>
                        <th>Source</th>
                      </tr>
                    </thead>
                    <tbody>
                      {w.file.numbers.stated.flatMap(n =>
                        n.stated.map((s, i) => {
                          const raw = cleanVerbatim(s.sentence || s.verbatim);
                          return (
                            <tr key={`${n.kind}${n.norm}${i}`} className={i === 0 ? "is-group-start" : "is-group-cont"}>
                              <td className={i === 0 ? "" : "pv-quiet"}>{n.label}</td>
                              <td className="pv-mono-id">
                                {i === 0 ? (
                                  <a className="pv-strong" href={findUrl({ ...EMPTY_FIND, q: n.value })}>{n.value}</a>
                                ) : (
                                  <span className="pv-quiet">{n.value}</span>
                                )}
                              </td>
                              <td>{raw ? `“${raw}”` : <span className="pv-none">—</span>}</td>
                              <td className="pv-quiet">
                                {s.from}
                                {s.how !== "stated" && <small>{s.how_words}</small>}
                              </td>
                            </tr>
                          );
                        }),
                      )}
                    </tbody>
                  </table>
                </div>
              </section>
            )}

            {orderedRecords.length === 1 && activeRecord && (
              <section className="pv-dossier-sec pv-single-source-foot">
                <div className="pv-single-source-bar">
                  <div>
                    <span className="pv-plate-label">Primary Source Record</span>
                    <p className="pv-meta">
                      {[activeRecord.label || kindWord(activeRecord, sources), activeRecord.ref, activeRecord.licence]
                        .filter(Boolean)
                        .join(" · ")}
                    </p>
                  </div>
                  <div className="pv-single-source-actions">
                    <button type="button" className="pv-btn pv-btn-sm" onClick={() => setTab("records")}>
                      Inspect all source fields ({fmt(activeRecord.fields.length)})
                    </button>
                    {activeRecord.url && (
                      <a className="pv-btn pv-btn-sm" href={activeRecord.url} target="_blank" rel="noreferrer">
                        {activeRecord.url_label || "Original entry"} ↗
                      </a>
                    )}
                  </div>
                </div>
              </section>
            )}
          </>
        )}

        {tab === "records" && (
          <div className="pv-reader-shell">
            {orderedRecords.length > 1 && (
              <>
                <div className="pv-reader-picker-bar">
                  <label className="pv-picker-wrap">
                    <span>Record</span>
                    <select
                      className="pv-triage-picker"
                      value={activeRecord?.id || ""}
                      onChange={e => setSelectedRecId(e.target.value)}
                    >
                      {orderedRecords.map(r => (
                        <option key={r.id} value={r.id}>
                          {[r.label || kindWord(r, sources), r.ref || r.id].filter(Boolean).join(" · ")}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>

                <aside className="pv-reader-rail" aria-label="Linked archival records">
                  {orderedRecords.map(r => {
                    const isOn = activeRecord?.id === r.id;
                    const label = r.label || kindWord(r, sources);
                    return (
                      <button
                        key={r.id}
                        type="button"
                        className={`pv-reader-item${isOn ? " is-on" : ""}`}
                        onClick={() => setSelectedRecId(r.id)}
                      >
                        <strong>{label}</strong>
                        <span className="pv-reader-ref">{r.ref || r.id}</span>
                        <small>
                          {[r.title && r.title !== title ? r.title : "", r.images.length ? `${r.images.length} ${r.images.length === 1 ? "image" : "images"}` : ""]
                            .filter(Boolean)
                            .join(" · ") || r.id}
                        </small>
                      </button>
                    );
                  })}
                </aside>
              </>
            )}

            {activeRecord && (
              <RecordReaderDetail
                key={activeRecord.id}
                r={activeRecord}
                reading={w.file.machine_reading}
                sources={sources}
                onInspect={(src, caption) => setLightbox({ src, caption })}
              />
            )}
          </div>
        )}

        {tab === "media" && (
          <section className="pv-dossier-sec">
            <div className="pv-wall pv-wall-media">
              {allMedia.map(m => (
                <article
                  key={m.key}
                  className="pv-wall-item"
                  onClick={() => setLightbox({ src: m.src, caption: m.caption })}
                >
                  <figure className="pv-wall-mat">
                    <img src={m.src} alt={m.caption} loading="lazy" />
                  </figure>
                  <div className="pv-wall-caption">
                    <span className="pv-wall-kicker">{m.sourceLabel}</span>
                    <strong>{m.caption}</strong>
                    {m.rights && <span>{m.rights}</span>}
                  </div>
                </article>
              ))}
            </div>
          </section>
        )}

        {tab === "related" && (
          <section className="pv-dossier-sec">
            {others.total > 0 && (
              <>
                <h2>
                  Related Records
                  <span className="pv-h2n">{fmt(others.total)} sharing an archival identifier</span>
                </h2>
                <div className="pv-scroll">
                  <table className="pv-plain">
                    <thead>
                      <tr>
                        <th>Record</th>
                        <th>Shared identifier</th>
                        <th className="pv-col-act" />
                      </tr>
                    </thead>
                    <tbody>
                      {others.items.map(o => (
                        <tr key={o.id}>
                          <td>
                            <a className="pv-strong" href={fileUrl(o.id)}>{o.title || o.id}</a>
                            <small>{[o.label, o.source.ref, o.artist || (o.catalogued ? `catalogue name: ${o.catalogued}` : "")].filter(Boolean).join(" · ")}</small>
                          </td>
                          <td>{o.shares.map((s, i) => <span key={i} className="pv-line">{s}</span>)}</td>
                          <td className="pv-col-act">
                            <a className="pv-btn pv-btn-sm" href={compareUrl({ ids: [w.id, o.id], view: "fields", differ: false })}>Compare</a>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}

            {uniqueLeads.length > 0 && (
              <div style={{ marginTop: others.total > 0 ? 32 : 0 }}>
                <h2>
                  Unmerged Candidate Leads
                  <span className="pv-h2n">{fmt(uniqueLeads.length)} cross-source leads</span>
                </h2>
                <div className="pv-lead" role="note">
                  <b>Researcher leads</b>
                  <span>{leadsLoad.data?.disclaimer || "Candidate links are unmerged researcher leads to verify against primary sources."}</span>
                </div>
                <div className="pv-scroll">
                  <table className="pv-plain">
                    <thead>
                      <tr>
                        <th>Candidate record</th>
                        <th>Source</th>
                        <th>Basis</th>
                        <th className="pv-col-act" />
                      </tr>
                    </thead>
                    <tbody>
                      {uniqueLeads.map(lead => (
                        <tr key={lead.id}>
                          <td>
                            <a className="pv-strong" href={fileUrl(lead.id)}>{lead.title}</a>
                            <small>{[lead.artist, lead.ref].filter(Boolean).join(" · ")}</small>
                          </td>
                          <td className="pv-quiet">{lead.source_name || lead.kind_label || lead.kind}</td>
                          <td className="pv-note-cell">{lead.reasons.map((r, idx) => <span key={idx}>{r}</span>)}</td>
                          <td className="pv-col-act">
                            <a className="pv-btn pv-btn-sm" href={compareUrl({ ids: [w.id, lead.id], view: "fields", differ: false })}>Compare</a>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </section>
        )}

        {tab === "citations" && (
          <section className="pv-dossier-sec">
            <h2>Archival Citations</h2>
            {orderedRecords.map(r => (
              <div key={r.id} className="pv-cite">
                <div>
                  <span className="pv-plate-label">{[r.label || kindWord(r, sources), r.ref].filter(Boolean).join(" · ")}</span>
                  <p className="pv-cite-text">{citeText(r.cite)}</p>
                  {r.cite.text_of && <small>{r.cite.text_of}</small>}
                </div>
                <CopyButton className="pv-btn pv-btn-sm" text={citeText(r.cite)} />
              </div>
            ))}
          </section>
        )}
      </div>

      {lightbox && <ScanLightbox src={lightbox.src} caption={lightbox.caption} onClose={() => setLightbox(null)} />}
      <VisualSearchModal
        open={similarSeed !== null}
        seedRecord={similarSeed}
        onClose={() => setSimilarSeed(null)}
      />
    </div>
  );
}

export function RecordPage({ id }: { id: string }) {
  const load = useLoad<WorkAnswer>(`file|${id}`, s => works.work(id, s));
  return (
    <div className="pv">
      <PvHeader />
      <main className="pv-main pv-page" id="pv-main">
        {load.error ? (
          <div className="pv-dossier-wrap">
            <div className="pv-empty pv-empty-flush">
              <h2>{load.missing ? "Record not found" : "Couldn’t load this record"}</h2>
              <p>{load.missing ? "Its identifier may have changed in a newer data release." : load.error}</p>
              <p className="pv-empty-actions">
                {!load.missing && <button type="button" className="pv-btn is-primary" onClick={load.retry}>Retry</button>}
                <a className="pv-btn" href={findUrl(EMPTY_FIND)}>Open Explore</a>
              </p>
            </div>
          </div>
        ) : !load.data ? (
          <div className="pv-dossier-wrap">
            <div className="pv-skel-block" aria-busy="true" aria-label="Loading">
              <i style={{ width: "30%" }} />
              <i style={{ width: "55%" }} />
              <i style={{ width: "90%" }} />
              <i style={{ width: "84%" }} />
            </div>
          </div>
        ) : (
          <File w={load.data} />
        )}
      </main>
    </div>
  );
}
