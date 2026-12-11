/**
 * OCR Verification Desk (/provenance/ocr-queue and embedded in Triage).
 * Keyboard-driven curatorial verification of transcribed archival property
 * cards alongside primary scans: darkroom viewer on the left, structured
 * catalogue transcription sheet on the right, Save & Next (⌘↵), and JSONL export.
 */
import { useCallback, useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { useLoad } from "../useLoad";
import { fmt, ocrExportHref, works, type OcrQueueAnswer, type OcrQueueItem } from "../provenanceWorks";
import { openAuthModal, useAuth } from "./authStore";
import { pinToCase, removeFromCase, useCaseStore } from "./caseStore";
import { imageSrc } from "./compareModel";
import { fileUrl } from "./recordModel";
import { DataSwitch } from "./parts";
import { PvHeader } from "./PvHeader";
import "./find.css";

type QueueStatus = "unreviewed" | "all" | "verified" | "corrected" | "flagged";

const FIELD_LABELS: Record<string, string> = {
  artist: "Artist",
  title: "Title / Subject",
  subject: "Subject",
  munich_no: "Munich No.",
  linz_no: "Linz No.",
  err_no: "ERR No.",
  depot: "Depot / Repository",
  depot_possessor: "Depot / Possessor",
  arrival_date: "Arrival Date",
  exit_date: "Exit Date",
  presumed_owner: "Presumed Owner",
  history_ownership: "Ownership History",
  classification: "Classification",
  measurements: "Dimensions",
  material: "Medium / Material",
  technique: "Technique",
  condition: "Condition",
  provenance: "Provenance",
  notes: "Archival Notes",
};

function fieldLabel(key: string): string {
  if (FIELD_LABELS[key]) return FIELD_LABELS[key];
  return key
    .replace(/_/g, " ")
    .replace(/\b\w/g, c => c.toUpperCase());
}

const STATUS_TABS: { key: QueueStatus; label: string }[] = [
  { key: "unreviewed", label: "Unreviewed" },
  { key: "verified", label: "Verified" },
  { key: "corrected", label: "Corrected" },
  { key: "flagged", label: "Flagged" },
  { key: "all", label: "All Cards" },
];

const PAGE_SIZE = 25;

const IGNORED_OCR_KEYS = new Set([
  "model",
  "family",
  "adapter",
  "source_adapter",
  "confidence",
  "raw_json",
  "schema_version",
  "prompt_version",
]);

const FIELD_ALIASES: Record<string, string> = {
  artist_author: "artist",
  author: "artist",
  subject: "title",
  munich_number: "munich_no",
  ccp_no: "munich_no",
  linz_number: "linz_no",
  err_number: "err_no",
  depot_possessor: "depot",
  ownership_history: "history_ownership",
};

const CORE_CARD_FIELDS = [
  "artist",
  "title",
  "munich_no",
  "depot",
  "arrival_date",
  "exit_date",
  "presumed_owner",
  "history_ownership",
  "classification",
  "material",
  "measurements",
];

function buildInitialDraft(item: OcrQueueItem): Record<string, string> {
  const merged: Record<string, string> = {};
  const ingest = (src?: Record<string, string>) => {
    if (!src) return;
    for (const [rawKey, rawVal] of Object.entries(src)) {
      const k = rawKey.trim().toLowerCase();
      if (!k || IGNORED_OCR_KEYS.has(k)) continue;
      const canon = FIELD_ALIASES[k] || k;
      const val = (rawVal ?? "").trim();
      if (val || !(canon in merged)) {
        if (!merged[canon] || val) merged[canon] = val;
      }
    }
  };
  ingest(item.ocr_fields);
  ingest(item.review?.fields);

  const ordered: Record<string, string> = {};
  for (const k of CORE_CARD_FIELDS) {
    if (k in merged || ["artist", "title", "munich_no", "presumed_owner", "history_ownership"].includes(k)) {
      ordered[k] = merged[k] ?? "";
    }
  }
  for (const [k, v] of Object.entries(merged)) {
    if (!(k in ordered) && v) {
      ordered[k] = v;
    }
  }
  return ordered;
}

export function OcrQueuePage({
  embedded = false,
  externalQ,
  onReviewed,
}: {
  embedded?: boolean;
  externalQ?: string;
  onReviewed?: () => void;
} = {}) {
  const auth = useAuth();
  const { items: caseItems, workspaces, activeWorkspaceId } = useCaseStore();
  const activeWsName = workspaces.find(w => w.id === activeWorkspaceId)?.name;
  const [status, setStatus] = useState<QueueStatus>("unreviewed");
  const [mineOnly, setMineOnly] = useState(false);
  const [localQ, setLocalQ] = useState("");
  const q = embedded ? (externalQ ?? "") : localQ;
  const [offset, setOffset] = useState(0);
  const [cursor, setCursor] = useState(0);
  const [reloadNonce, setReloadNonce] = useState(0);

  const needsSignIn = auth.aiRequiresLogin && !auth.authenticated;

  const [zoom, setZoom] = useState(1);
  const [rot, setRot] = useState(0);
  const [enhance, setEnhance] = useState(false);
  const [invert, setInvert] = useState(false);
  const [panning, setPanning] = useState(false);
  const stageRef = useRef<HTMLDivElement | null>(null);
  const dragOrigin = useRef<{ x: number; y: number; sl: number; st: number } | null>(null);
  const [imgIdx, setImgIdx] = useState(0);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [initialDraft, setInitialDraft] = useState<Record<string, string>>({});
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  useEffect(() => {
    if (!embedded) document.title = "OCR Verification · Triage · Verso";
  }, [embedded]);

  useEffect(() => {
    if (embedded) {
      setOffset(0);
      setCursor(0);
    }
  }, [embedded, externalQ]);

  const load = useLoad<OcrQueueAnswer>(
    `ocr-queue|${status}|${mineOnly ? 1 : 0}|${q}|${offset}|${reloadNonce}`,
    s => works.ocrQueue({ status: mineOnly ? "all" : status, mine: mineOnly ? 1 : undefined, q, offset, limit: PAGE_SIZE }, s),
  );
  const data = load.data;
  const items = useMemo(() => data?.items ?? [], [data]);
  const active = items[cursor] ?? null;

  useEffect(() => {
    if (!active) return;
    const init = buildInitialDraft(active);
    setDraft(init);
    setInitialDraft(init);
    setNote(active.review?.note || "");
    setZoom(1);
    setRot(0);
    setEnhance(false);
    setInvert(false);
    setImgIdx(0);
    setFeedback(null);
  }, [active]);

  const startStageDrag = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (zoom <= 1 || !stageRef.current) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    setPanning(true);
    dragOrigin.current = {
      x: e.clientX,
      y: e.clientY,
      sl: stageRef.current.scrollLeft,
      st: stageRef.current.scrollTop,
    };
  };
  const moveStageDrag = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (!dragOrigin.current || !stageRef.current) return;
    stageRef.current.scrollLeft = dragOrigin.current.sl - (e.clientX - dragOrigin.current.x);
    stageRef.current.scrollTop = dragOrigin.current.st - (e.clientY - dragOrigin.current.y);
  };
  const endStageDrag = () => {
    dragOrigin.current = null;
    setPanning(false);
  };

  const scanFilter =
    enhance && invert
      ? "invert(1) contrast(1.5) brightness(1.04)"
      : enhance
        ? "contrast(1.48) brightness(1.06) grayscale(0.6)"
        : invert
          ? "invert(1) contrast(1.22)"
          : undefined;

  const dirty = useMemo(
    () => Object.keys(draft).some(k => (draft[k] || "") !== (initialDraft[k] || "")),
    [draft, initialDraft],
  );

  const stepBy = useCallback(
    (delta: number) => {
      if (!items.length) return;
      const next = cursor + delta;
      if (next >= 0 && next < items.length) {
        setCursor(next);
      } else if (next >= items.length && data && offset + PAGE_SIZE < data.total) {
        setOffset(o => o + PAGE_SIZE);
        setCursor(0);
      } else if (next < 0 && offset > 0) {
        setOffset(o => Math.max(0, o - PAGE_SIZE));
        setCursor(0);
      }
    },
    [cursor, data, items.length, offset],
  );

  const saveAndAdvance = useCallback(
    async (chosenStatus: "verified" | "corrected" | "flagged") => {
      if (!active || saving) return;
      if (needsSignIn) {
        openAuthModal("Sign in with a free Verso account to verify and correct archival OCR transcriptions.");
        return;
      }
      setSaving(true);
      setFeedback(null);
      try {
        const res = await works.saveOcrReview({
          record_id: active.id,
          status: chosenStatus,
          fields: draft,
          note,
          adapter: active.adapter || "",
        });
        const who = res.reviewer ? ` by ${res.reviewer}` : "";
        setFeedback({ kind: "ok", text: `Saved ${active.ref || active.id} as ${chosenStatus}${who}.` });
        onReviewed?.();
        if (status === "unreviewed" && !mineOnly) {
          if (cursor >= items.length - 1 && cursor > 0) {
            setCursor(c => Math.max(0, c - 1));
          }
          setReloadNonce(n => n + 1);
        } else {
          if (cursor + 1 < items.length) {
            setCursor(c => c + 1);
          } else {
            setReloadNonce(n => n + 1);
          }
        }
      } catch (err) {
        setFeedback({ kind: "err", text: err instanceof Error ? err.message : "Could not save transcription." });
      } finally {
        setSaving(false);
      }
    },
    [active, cursor, draft, items.length, mineOnly, needsSignIn, note, onReviewed, saving, status],
  );

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!active || !data?.enabled) return;
      if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
        e.preventDefault();
        void saveAndAdvance(dirty ? "corrected" : "verified");
      } else if (e.altKey && (e.key === "f" || e.key === "F")) {
        e.preventDefault();
        void saveAndAdvance("flagged");
      } else if (e.altKey && e.key === "]") {
        e.preventDefault();
        stepBy(1);
      } else if (e.altKey && e.key === "[") {
        e.preventDefault();
        stepBy(-1);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [active, data?.enabled, dirty, saveAndAdvance, stepBy]);

  const summary = data?.summary;
  const reviewedCount = summary ? summary.verified + summary.corrected + summary.flagged : 0;
  const currentImg = active?.images?.[Math.min(imgIdx, Math.max(0, (active?.images?.length ?? 1) - 1))];

  const content = (
    <div className="pv-ocrq-shell" id={embedded ? undefined : "pv-main"}>
      <header className="pv-triage-head">
        <div>
          <h1 className="pv-triage-h1">OCR Verification</h1>
          <p className="pv-sub">
            Check machine-transcribed archival index cards against the original scan.
            {summary && (
              <>
                {" "}
                <span className="pv-mono-inline">
                  {fmt(reviewedCount)} / {fmt(summary.total_ocr)} reviewed
                </span>
              </>
            )}
          </p>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
          {!embedded && <DataSwitch current="ocr" />}
          {data?.enabled && (
            <a className="pv-btn" href={ocrExportHref} download>
              Export JSONL
            </a>
          )}
        </div>
      </header>

      <div className="pv-filter-strip" role="tablist" aria-label="Transcription status">
        {STATUS_TABS.map(tab => {
          const count =
            tab.key === "all"
              ? summary?.total_ocr
              : tab.key === "unreviewed"
                ? summary?.unreviewed
                : summary?.[tab.key];
          return (
            <button
              key={tab.key}
              type="button"
              role="tab"
              aria-selected={status === tab.key && !mineOnly}
              className={`pv-filter-tab${status === tab.key && !mineOnly ? " is-on" : ""}`}
              onClick={() => {
                setStatus(tab.key);
                setMineOnly(false);
                setOffset(0);
                setCursor(0);
              }}
            >
              <span>{tab.label}</span>
              {count !== undefined && <em>{fmt(count)}</em>}
            </button>
          );
        })}
        {auth.authenticated && (
          <button
            type="button"
            role="tab"
            aria-selected={mineOnly}
            className={`pv-filter-tab${mineOnly ? " is-on" : ""}`}
            onClick={() => {
              setMineOnly(v => !v);
              setOffset(0);
              setCursor(0);
            }}
          >
            <span>My reviews</span>
          </button>
        )}
      </div>

      <div className="pv-ocrq-scroll">
        {load.error ? (
          <p className="pv-problem" role="alert">
            Could not load the archival card queue.{" "}
            <button type="button" className="pv-link" onClick={load.retry}>
              Retry
            </button>
          </p>
        ) : !data ? (
          <div className="pv-skel-block pv-rev-skel" aria-busy="true" aria-label="Loading archival cards">
            <i style={{ width: "35%" }} />
            <i style={{ width: "92%" }} />
            <i style={{ width: "86%" }} />
          </div>
        ) : !active ? (
          <div className="pv-empty">
            <h2>{status === "unreviewed" ? "All cards verified" : "No matching archival cards"}</h2>
            <p>
              {status === "unreviewed"
                ? "No unreviewed cards match the current filter."
                : "Switch status tabs above or clear the search query."}
            </p>
            {status !== "all" && (
              <p className="pv-empty-actions">
                <button
                  type="button"
                  className="pv-btn is-primary"
                  onClick={() => {
                    setStatus("all");
                    setOffset(0);
                    setCursor(0);
                  }}
                >
                  Show all cards
                </button>
              </p>
            )}
          </div>
        ) : (
          <div className="pv-ocrq-body">
            {/* Compact curatorial stepper bar */}
            <div className="pv-study-nav pv-ocrq-nav">
              <div className="pv-ocrq-card-id">
                <a className="pv-plate-title" href={fileUrl(active.id)}>
                  {active.title}
                </a>
                <span className="pv-colophon">
                  {[active.kind_label, active.ref || active.id].filter(Boolean).join(" · ")}
                </span>
              </div>
              <div className="pv-stepper">
                <span className="pv-stepper-pos">
                  {fmt(offset + cursor + 1)} / {fmt(data.total)}
                </span>
                <button
                  type="button"
                  className="pv-btn"
                  disabled={cursor === 0 && offset === 0}
                  onClick={() => stepBy(-1)}
                >
                  ‹ Prev
                </button>
                <button
                  type="button"
                  className="pv-btn"
                  disabled={offset + cursor + 1 >= data.total}
                  onClick={() => stepBy(1)}
                >
                  Next ›
                </button>
              </div>
            </div>

            <div className="pv-ocrq-workspace">
              {/* Left pane: archival scan darkroom */}
              <section className="pv-ocrq-scan" aria-label="Primary archival scan">
                <div className="pv-ocrq-scan-bar">
                  <span className="pv-plate-label">Primary Scan</span>
                  <div className="pv-ocrq-scan-tools">
                    <button
                      type="button"
                      className="pv-btn pv-btn-sm"
                      aria-label="Zoom out"
                      disabled={zoom <= 1}
                      onClick={() => setZoom(z => Math.max(1, +(z - 0.5).toFixed(1)))}
                    >
                      −
                    </button>
                    <span className="pv-mono-id">{Math.round(zoom * 100)}%</span>
                    <button
                      type="button"
                      className="pv-btn pv-btn-sm"
                      aria-label="Zoom in"
                      disabled={zoom >= 3.5}
                      onClick={() => setZoom(z => Math.min(3.5, +(z + 0.5).toFixed(1)))}
                    >
                      +
                    </button>
                    <button type="button" className="pv-btn pv-btn-sm" onClick={() => setRot(r => (r + 90) % 360)}>
                      Rotate
                    </button>
                    <button
                      type="button"
                      className={`pv-btn pv-btn-sm${enhance ? " is-primary" : ""}`}
                      aria-pressed={enhance}
                      title="Boost contrast for faded carbon-copy typewriting"
                      onClick={() => setEnhance(v => !v)}
                    >
                      Enhance
                    </button>
                    <button
                      type="button"
                      className={`pv-btn pv-btn-sm${invert ? " is-primary" : ""}`}
                      aria-pressed={invert}
                      title="Invert tone for faint pencil annotations"
                      onClick={() => setInvert(v => !v)}
                    >
                      Invert
                    </button>
                    {(zoom !== 1 || rot !== 0 || enhance || invert) && (
                      <button type="button" className="pv-link" onClick={() => { setZoom(1); setRot(0); setEnhance(false); setInvert(false); }}>
                        Reset
                      </button>
                    )}
                  </div>
                </div>

                <div
                  ref={stageRef}
                  className={`pv-ocrq-stage${zoom > 1 ? (panning ? " is-grabbing" : " is-grab") : ""}`}
                  onPointerDown={startStageDrag}
                  onPointerMove={moveStageDrag}
                  onPointerUp={endStageDrag}
                  onPointerCancel={endStageDrag}
                >
                  {currentImg ? (
                    <img
                      draggable={false}
                      src={imageSrc({
                        file: currentImg.file,
                        url: currentImg.url,
                        caption: currentImg.caption || active.title,
                        rights: currentImg.rights || "",
                        source: active.source_name,
                      })}
                      alt={currentImg.caption || active.title}
                      style={{
                        transform: `scale(${zoom}) rotate(${rot}deg)`,
                        filter: scanFilter,
                      }}
                    />
                  ) : (
                    <div className="pv-ocrq-noimg">
                      <p>No local scan image for this card.</p>
                      {active.url && (
                        <a className="pv-btn" href={active.url} target="_blank" rel="noreferrer">
                          Open primary scan ↗
                        </a>
                      )}
                    </div>
                  )}
                </div>

                <div className="pv-ocrq-scan-foot">
                  <span className="pv-mono-id">{active.source_name || "National Archives"}</span>
                  <div className="pv-ocrq-scan-links">
                    {active.images.length > 1 && (
                      <button
                        type="button"
                        className="pv-link"
                        onClick={() => setImgIdx(i => (i + 1) % active.images.length)}
                      >
                        Plate {imgIdx + 1} / {active.images.length} · Next
                      </button>
                    )}
                    <a href={fileUrl(active.id)}>Dossier</a>
                    {active.url && (
                      <a href={active.url} target="_blank" rel="noreferrer">
                        Primary archive ↗
                      </a>
                    )}
                  </div>
                </div>
              </section>

              {/* Right pane: archival transcription sheet */}
              <section className="pv-ocrq-form" aria-label="Transcription fields">
                <div className="pv-ocrq-form-head">
                  <span className="pv-plate-label">Transcription Sheet</span>
                  <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                    {(() => {
                      const pinned = caseItems.some(i => i.key === active.id || i.ids.includes(active.id));
                      const wsLabel = activeWsName ? `“${activeWsName}”` : "Workspace";
                      return (
                        <button
                          type="button"
                          className={`pv-btn pv-btn-sm${pinned ? " is-pinned" : ""}`}
                          onClick={() =>
                            pinned
                              ? void removeFromCase(active.id)
                              : void pinToCase({
                                  id: active.id,
                                  title: active.title,
                                  artist: active.artist || "",
                                  kind: active.kind_label || "OCR Card",
                                })
                          }
                        >
                          {pinned ? `Saved in ${wsLabel}` : `Save to ${wsLabel}`}
                        </button>
                      );
                    })()}
                    {active.review ? (
                      <span className={`pv-dot-status is-${active.review.status === "flagged" ? "disputed" : "verified"}`}>
                        <i aria-hidden="true" />
                        {active.review.status.charAt(0).toUpperCase() + active.review.status.slice(1)}
                        {active.review.reviewer ? ` · ${active.review.reviewer}` : ""}
                      </span>
                    ) : (
                      <span className="pv-dot-status is-unreviewed">
                        <i aria-hidden="true" />
                        Unreviewed
                      </span>
                    )}
                  </div>
                </div>

                {!data.enabled && (
                  <p className="pv-meta" role="note" style={{ marginBottom: 10 }}>
                    Read-only mode: no writable review store configured on this server.
                  </p>
                )}

                {auth.authenticated && auth.user && (
                  <p className="pv-meta" style={{ marginBottom: 8 }}>
                    Recording transcriptions as <strong>{auth.user.display_name}</strong>
                  </p>
                )}

                <div className="pv-ocr-edit-grid">
                  {Object.entries(draft).map(([k, v]) => (
                    <div key={k} className="pv-ocr-edit-row">
                      <label htmlFor={`ocrq-${k}`}>{fieldLabel(k)}</label>
                      {k.includes("history") || k.includes("provenance") || v.length > 85 ? (
                        <textarea
                          id={`ocrq-${k}`}
                          rows={2}
                          value={v}
                          disabled={!data.enabled || needsSignIn}
                          onChange={e => setDraft(d => ({ ...d, [k]: e.target.value }))}
                        />
                      ) : (
                        <input
                          id={`ocrq-${k}`}
                          value={v}
                          disabled={!data.enabled || needsSignIn}
                          onChange={e => setDraft(d => ({ ...d, [k]: e.target.value }))}
                        />
                      )}
                    </div>
                  ))}
                  <div className="pv-ocr-edit-row">
                    <label htmlFor="ocrq-note">Note</label>
                    <input
                      id="ocrq-note"
                      placeholder="Handwriting, stamps, or legibility notes"
                      value={note}
                      disabled={!data.enabled || needsSignIn}
                      onChange={e => setNote(e.target.value)}
                    />
                  </div>
                </div>

                {needsSignIn ? (
                  <div className="pv-triage-gate" style={{ marginTop: 12 }}>
                    <p>Browsing archival scans is open to everyone. Sign in with a free Verso account to verify or correct OCR fields under your name.</p>
                    <button
                      type="button"
                      className="pv-btn is-primary"
                      onClick={() => openAuthModal("Sign in with a free Verso account to save verified OCR transcriptions.")}
                    >
                      Sign in to verify scans
                    </button>
                  </div>
                ) : (
                  <div className="pv-ocrq-actions">
                    <button
                      type="button"
                      className="pv-btn is-primary"
                      disabled={!data.enabled || saving}
                      onClick={() => void saveAndAdvance(dirty ? "corrected" : "verified")}
                    >
                      {saving ? "Saving…" : dirty ? "Save Corrections & Next" : "Verify & Next"}
                      <kbd>⌘↵</kbd>
                    </button>
                    <button
                      type="button"
                      className="pv-btn"
                      disabled={!data.enabled || saving}
                      onClick={() => void saveAndAdvance("flagged")}
                    >
                      Flag Illegible <kbd>⌥F</kbd>
                    </button>
                    {dirty && (
                      <button
                        type="button"
                        className="pv-link"
                        onClick={() => setDraft(initialDraft)}
                      >
                        Revert edits
                      </button>
                    )}
                  </div>
                )}
                {feedback && (
                  <p className={`pv-verdict-note is-${feedback.kind}`} role="status">
                    {feedback.text}
                  </p>
                )}
              </section>
            </div>

            {/* Quiet folio jump bar */}
            <nav className="pv-ocrq-strip" aria-label="Cards in current batch">
              {items.map((item, idx) => (
                <button
                  key={item.id}
                  type="button"
                  className={`pv-ocrq-chip${idx === cursor ? " is-current" : ""}${item.review ? ` is-${item.review.status}` : ""}`}
                  onClick={() => setCursor(idx)}
                >
                  <span>{item.ref || item.id.replace(/^card:/, "")}</span>
                  <small>{item.title.slice(0, 24)}</small>
                </button>
              ))}
            </nav>
          </div>
        )}
      </div>
    </div>
  );

  if (embedded) return content;
  return (
    <div className="pv">
      <PvHeader
        current="sources"
        search={{
          q: localQ,
          what: "OCR cards",
          hint: "card ID, artist, owner, or number",
          onLive: words => {
            setLocalQ(words);
            setOffset(0);
            setCursor(0);
          },
        }}
      />
      <main className="pv-main pv-ocrq-page">{content}</main>
    </div>
  );
}
