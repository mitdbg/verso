/**
 * Reverse image search ("Search by Photo") modal over Verso's 98k DINOv2 multi-vector
 * + RootSIFT/MAGSAC artwork index. Results are ordered visual leads only — never
 * automated identifications and never raw similarity scores.
 */
import { useEffect, useRef, useState, type DragEvent } from "react";
import { fmt, works, type VisualSearchAnswer } from "../provenanceWorks";
import { fileUrl } from "./recordModel";
import { openAuthModal, useAuth } from "./authStore";
import { pinToCase, removeFromCase, useCaseStore } from "./caseStore";

const imageUrl = (file: string) => `/api/atlas/provenance/images/${encodeURIComponent(file)}`;

export interface VisualSearchSeedRecord {
  recordId: string;
  title: string;
  previewSrc: string;
}

export function VisualSearchModal({
  open,
  onClose,
  seedRecord = null,
}: {
  open: boolean;
  onClose: () => void;
  seedRecord?: VisualSearchSeedRecord | null;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [isBlobPreview, setIsBlobPreview] = useState(false);
  const [fileName, setFileName] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<VisualSearchAnswer | null>(null);
  const { items: caseItems } = useCaseStore();
  const auth = useAuth();
  const uploadNeedsLogin = !seedRecord && auth.aiRequiresLogin && !auth.authenticated;

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [open, onClose]);

  useEffect(() => {
    return () => {
      if (previewUrl && isBlobPreview) URL.revokeObjectURL(previewUrl);
    };
  }, [previewUrl, isBlobPreview]);

  // Auto-run fast by-record multi-vector search (~20ms) when opened from a record dossier
  useEffect(() => {
    if (!open || !seedRecord) return;
    const ctrl = new AbortController();
    setPreviewUrl(seedRecord.previewSrc);
    setIsBlobPreview(false);
    setFileName(seedRecord.title || seedRecord.recordId);
    setError(null);
    setResult(null);
    setLoading(true);
    works
      .visualSearchByRecord(seedRecord.recordId, 18, ctrl.signal)
      .then(res => {
        if (!ctrl.signal.aborted) setResult(res);
      })
      .catch(err => {
        if (!ctrl.signal.aborted) {
          setError(err instanceof Error ? err.message : "Visual search failed.");
        }
      })
      .finally(() => {
        if (!ctrl.signal.aborted) setLoading(false);
      });
    return () => ctrl.abort();
  }, [open, seedRecord]);

  if (!open) return null;

  const runSearch = async (file: File) => {
    if (!file.type.startsWith("image/")) {
      setError("Choose a JPEG, PNG, or WebP photograph.");
      return;
    }
    if (previewUrl && isBlobPreview) URL.revokeObjectURL(previewUrl);
    setPreviewUrl(URL.createObjectURL(file));
    setIsBlobPreview(true);
    setFileName(file.name);
    setError(null);
    setResult(null);
    setLoading(true);
    try {
      const res = await works.visualSearch(file, 18);
      setResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Visual search failed.");
    } finally {
      setLoading(false);
    }
  };

  const onDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragging(false);
    const f = e.dataTransfer.files?.[0];
    if (f) void runSearch(f);
  };

  return (
    <div
      className="pv-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Search by photograph"
      onMouseDown={e => { if (e.target === e.currentTarget) onClose(); }}
    >
      <div className="pv-modal pv-vis-modal">
        <div className="pv-modal-head">
          <div>
            <h2>{seedRecord ? "Visually similar photographs" : "Search by photograph"}</h2>
            <p className="pv-meta">
              Compares this artwork against 100,000+ Munich CCP, NARA card, museum, and Wikidata images using multi-vector patch matching and geometric keypoint verification.
            </p>
          </div>
          <button type="button" className="pv-x" aria-label="Close" onClick={onClose}>×</button>
        </div>

        <div className="pv-modal-body">
          {uploadNeedsLogin ? (
            <div className="pv-vis-login-gate">
              <h3>Sign in to search by uploaded photograph</h3>
              <p className="pv-meta">
                Uploading a custom photograph runs DINOv2 multi-vector AI encoding on the server and requires a free Verso account.
                Browsing precomputed visually similar photographs on any record dossier remains open without signing in.
              </p>
              <button
                type="button"
                className="pv-btn is-primary"
                onClick={() => openAuthModal("Sign in with a free Verso account to upload a photograph for AI visual search.")}
              >
                Sign in or create account
              </button>
            </div>
          ) : (
          <div
            className={`pv-vis-drop${dragging ? " is-drag" : ""}${previewUrl ? " has-preview" : ""}`}
            onDragOver={e => { e.preventDefault(); setDragging(true); }}
            onDragLeave={() => setDragging(false)}
            onDrop={onDrop}
            onClick={() => inputRef.current?.click()}
          >
            <input
              ref={inputRef}
              type="file"
              accept="image/jpeg,image/png,image/webp"
              style={{ display: "none" }}
              onChange={e => {
                const f = e.target.files?.[0];
                if (f) void runSearch(f);
                e.target.value = "";
              }}
            />
            {previewUrl ? (
              <div className="pv-vis-query-row">
                <img src={previewUrl} alt="Uploaded artwork" className="pv-vis-query-thumb" />
                <div className="pv-vis-query-meta">
                  <strong>{fileName || "Uploaded photograph"}</strong>
                  <span className="pv-meta">
                    {loading
                      ? "Extracting DINOv2 patch descriptors and checking geometric keypoints…"
                      : result
                        ? `${result.items.length} visual leads from ${fmt(result.total_indexed)} indexed images (${Math.round(result.elapsed_ms)} ms)`
                        : "Click or drop another image to search again"}
                  </span>
                </div>
                <span className="pv-btn">Replace photo</span>
              </div>
            ) : (
              <div className="pv-vis-empty">
                <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true">
                  <path d="M4 7h3l2-2h6l2 2h3a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1Z" />
                  <circle cx="12" cy="13" r="3.5" />
                </svg>
                <p><strong>Drop an artwork photograph here</strong> or click to select a JPEG, PNG, or WebP file</p>
                <small>Works with color museum photos, cropped details, and black-and-white archival prints.</small>
              </div>
            )}
          </div>
          )}

          {error && <p className="pv-problem" role="alert" style={{ marginTop: 12 }}>{error}</p>}

          {loading && (
            <div className="pv-vis-grid" aria-busy="true">
              {Array.from({ length: 6 }, (_, i) => (
                <div key={i} className="pv-vis-card pv-skel-card">
                  <div className="pv-vis-card-img" />
                  <div className="pv-skel-block"><i style={{ width: "80%" }} /><i style={{ width: "55%" }} /></div>
                </div>
              ))}
            </div>
          )}

          {result && !loading && (
            <>
              <p className="pv-meta" style={{ margin: "14px 0 10px" }}>
                Ordered visual leads for side-by-side human review — never an automated identification.
              </p>
              <div className="pv-vis-grid">
                {result.items.map(it => {
                  const pinned = caseItems.some(c => c.key === it.record_id || c.ids.includes(it.record_id));
                  return (
                    <article key={`${it.record_id}-${it.rank}`} className={`pv-vis-card${it.geometric_verified ? " is-geom" : ""}`}>
                      <a href={fileUrl(it.record_id)} className="pv-vis-card-img-link" onClick={onClose}>
                        {it.picture_file ? (
                          <img src={imageUrl(it.picture_file)} alt={it.title} loading="lazy" />
                        ) : it.image_url ? (
                          <img src={it.image_url} alt={it.title} loading="lazy" referrerPolicy="no-referrer" />
                        ) : (
                          <span className="pv-vis-noimg">No open image</span>
                        )}
                      </a>
                      <div className="pv-vis-card-body">
                        <div className="pv-vis-badges">
                          <span className={`pv-vis-badge${it.geometric_verified ? " is-verified" : ""}`}>
                            {it.geometric_verified && it.inliers ? `Geometric match · ${it.inliers} keypoints` : it.match_band}
                          </span>
                          {it.is_crop && <span className="pv-vis-badge">Crop region</span>}
                        </div>
                        <a href={fileUrl(it.record_id)} className="pv-vis-title" onClick={onClose}>{it.title || it.record_id}</a>
                        <span className="pv-meta">{[it.artist, it.kind_label || it.kind].filter(Boolean).join(" · ") || it.record_id}</span>
                        <div className="pv-vis-actions">
                          <a className="pv-link" href={fileUrl(it.record_id)} onClick={onClose}>Open record</a>
                          <button
                            type="button"
                            className="pv-link"
                            onClick={() => pinned
                              ? void removeFromCase(it.record_id)
                              : void pinToCase({ id: it.record_id, title: it.title || it.record_id, artist: it.artist || "", kind: it.kind_label || it.kind || "Record" })}
                          >
                            {pinned ? "Pinned ✓" : "Pin to Case"}
                          </button>
                        </div>
                      </div>
                    </article>
                  );
                })}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
