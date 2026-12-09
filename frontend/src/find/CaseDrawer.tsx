/**
 * Persistent Research Case / Shortlist drawer accessible from every Verso page.
 * Lets researchers pin works, record working notes, open pinned records side-by-side
 * in Compare, and export a summary of their working case.
 */
import { useEffect, useState } from "react";
import { compareUrl, COMPARE_MAX } from "./compareModel";
import { fileUrl } from "./recordModel";
import { removeFromCase, setCaseDrawerOpen, updateCaseNote, useCaseStore, type CaseItem } from "./caseStore";

function CaseRow({ item }: { item: CaseItem }) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(item.note);
  const save = () => {
    void updateCaseNote(item.key, draft);
    setEditing(false);
  };
  return (
    <li className="pv-case-item">
      <div className="pv-case-item-top">
        <div>
          <a className="pv-strong" href={fileUrl(item.ids[0])} onClick={() => setCaseDrawerOpen(false)}>
            {item.title}
          </a>
          <small>{[item.artist, item.kind, item.ids[0]].filter(Boolean).join(" · ")}</small>
        </div>
        <button
          type="button"
          className="pv-x"
          aria-label={`Remove ${item.title} from case`}
          title="Remove from case"
          onClick={() => void removeFromCase(item.key)}
        >
          ×
        </button>
      </div>
      {editing ? (
        <div className="pv-case-note-edit">
          <textarea
            rows={2}
            value={draft}
            placeholder="Add working provenance note…"
            onChange={e => setDraft(e.target.value)}
          />
          <div className="pv-case-note-actions">
            <button type="button" className="pv-btn is-primary" onClick={save}>Save note</button>
            <button type="button" className="pv-btn" onClick={() => { setDraft(item.note); setEditing(false); }}>Cancel</button>
          </div>
        </div>
      ) : (
        <div className="pv-case-note-view">
          {item.note ? <p>{item.note}</p> : <p className="pv-quiet">No note yet.</p>}
          <button type="button" className="pv-link pv-link-flush" onClick={() => { setDraft(item.note); setEditing(true); }}>
            {item.note ? "Edit note" : "Add note"}
          </button>
        </div>
      )}
    </li>
  );
}

export function CaseDrawer() {
  const { items, open, serverEnabled, error } = useCaseStore();

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setCaseDrawerOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  if (!open) return null;

  const compareIds = Array.from(new Set(items.flatMap(i => i.ids))).slice(0, COMPARE_MAX);

  const exportCaseMarkdown = () => {
    const lines = [
      "# Verso Working Research Case",
      "",
      `Exported: ${new Date().toISOString()}`,
      "",
      ...items.flatMap((it, idx) => [
        `## ${idx + 1}. ${it.title}`,
        `- **ID:** \`${it.ids.join(", ")}\``,
        ...(it.artist ? [`- **Artist:** ${it.artist}`] : []),
        ...(it.note ? [`- **Research note:** ${it.note}`] : []),
        "",
      ]),
    ];
    const blob = new Blob([lines.join("\n")], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "verso-research-case.md";
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="pv-drawer-backdrop" onClick={() => setCaseDrawerOpen(false)}>
      <aside
        className="pv-drawer"
        role="dialog"
        aria-modal="true"
        aria-label="Research case shortlist"
        onClick={e => e.stopPropagation()}
      >
        <div className="pv-drawer-head">
          <div>
            <h2>Research case</h2>
            <p className="pv-meta">
              {items.length} {items.length === 1 ? "pinned item" : "pinned items"} ·{" "}
              {serverEnabled ? "Synced to server notes" : "Saved in this browser"}
            </p>
          </div>
          <button type="button" className="pv-x" aria-label="Close research case" onClick={() => setCaseDrawerOpen(false)}>×</button>
        </div>

        {error && <p className="pv-problem pv-problem-flush" role="alert">{error}</p>}

        {items.length === 0 ? (
          <div className="pv-drawer-empty">
            <p>Pin works from Records or any Dossier to assemble a working research case, annotate leads, and compare records side by side.</p>
          </div>
        ) : (
          <>
            <div className="pv-drawer-actions">
              {compareIds.length >= 2 && (
                <a
                  className="pv-btn is-primary"
                  href={compareUrl({ ids: compareIds, view: "fields", differ: false })}
                  onClick={() => setCaseDrawerOpen(false)}
                >
                  Compare {compareIds.length} records
                </a>
              )}
              <button type="button" className="pv-btn" onClick={exportCaseMarkdown}>Export Markdown</button>
            </div>
            <ol className="pv-case-list">
              {items.map(item => <CaseRow key={item.key} item={item} />)}
            </ol>
          </>
        )}
      </aside>
    </div>
  );
}
