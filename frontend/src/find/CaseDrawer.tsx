/**
 * Persistent Research Case / Per-User Workspace drawer accessible from every Verso page.
 * Lets researchers switch between named workspaces, record working notes, compare pinned
 * records side by side, toggle shareable Investigation Brief permalinks, and export Markdown.
 */
import { useEffect, useState, type FormEvent } from "react";
import { openAuthModal, useAuth } from "./authStore";
import { compareUrl, COMPARE_MAX } from "./compareModel";
import { briefUrl } from "./placesModel";
import { fileUrl } from "./recordModel";
import {
  createWorkspace,
  removeFromCase,
  selectWorkspace,
  setCaseDrawerOpen,
  toggleWorkspaceShare,
  updateCaseNote,
  useCaseStore,
  type CaseItem,
} from "./caseStore";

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
  const { items, workspaces, activeWorkspaceId, mode, open, error } = useCaseStore();
  const auth = useAuth();
  const [creating, setCreating] = useState(false);
  const [newName, setNewName] = useState("");
  const [copied, setCopied] = useState(false);
  const [sharingBusy, setSharingBusy] = useState(false);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setCaseDrawerOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  if (!open) return null;

  const activeWs = workspaces.find(w => w.id === activeWorkspaceId) || null;
  const compareIds = Array.from(new Set(items.flatMap(i => i.ids))).slice(0, COMPARE_MAX);
  const sharePath = activeWs?.is_public && activeWs.share_slug ? briefUrl(activeWs.share_slug) : "";

  const handleCreate = async (e: FormEvent) => {
    e.preventDefault();
    if (!newName.trim()) return;
    await createWorkspace(newName.trim());
    setNewName("");
    setCreating(false);
  };

  const handleToggleShare = async () => {
    if (!activeWs || sharingBusy) return;
    setSharingBusy(true);
    await toggleWorkspaceShare(activeWs.id, !activeWs.is_public);
    setSharingBusy(false);
  };

  const copyShareUrl = () => {
    if (!sharePath) return;
    const full = `${location.origin}${sharePath}`;
    void navigator.clipboard?.writeText(full).then(() => {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    });
  };

  const exportCaseMarkdown = () => {
    const title = activeWs ? activeWs.name : "Verso Working Research Case";
    const lines = [
      `# ${title}`,
      "",
      `Exported: ${new Date().toISOString()}`,
      ...(sharePath ? [`Shared brief: ${location.origin}${sharePath}`] : []),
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
        aria-label="Research case workspaces"
        onClick={e => e.stopPropagation()}
      >
        <div className="pv-drawer-head">
          <div>
            <h2>{activeWs ? activeWs.name : "Research case"}</h2>
            <p className="pv-meta">
              {items.length} {items.length === 1 ? "pinned item" : "pinned items"} ·{" "}
              {mode === "workspace"
                ? `Synced to ${auth.user?.display_name || "your account"}`
                : mode === "shortlist"
                  ? "Synced to server notes"
                  : "Saved in this browser"}
            </p>
          </div>
          <button type="button" className="pv-x" aria-label="Close research case" onClick={() => setCaseDrawerOpen(false)}>×</button>
        </div>

        {auth.authenticated && mode === "workspace" ? (
          <div className="pv-ws-bar">
            <div className="pv-ws-row">
              <label className="pv-ws-select">
                <span className="pv-sr">Workspace</span>
                <select
                  value={activeWorkspaceId || ""}
                  onChange={e => void selectWorkspace(e.target.value)}
                >
                  {workspaces.map(w => (
                    <option key={w.id} value={w.id}>
                      {w.name} ({w.item_count})
                    </option>
                  ))}
                </select>
              </label>
              <button type="button" className="pv-btn" onClick={() => setCreating(c => !c)}>
                {creating ? "Cancel" : "+ New case"}
              </button>
            </div>

            {creating && (
              <form className="pv-ws-create" onSubmit={e => void handleCreate(e)}>
                <input
                  type="text"
                  placeholder="Case name (e.g. Haberstock 1941 Paris sales)"
                  value={newName}
                  onChange={e => setNewName(e.target.value)}
                  autoFocus
                />
                <button type="submit" className="pv-btn is-primary" disabled={!newName.trim()}>Create</button>
              </form>
            )}

            {activeWs && (
              <div className="pv-ws-share">
                <label className="pv-ws-toggle">
                  <input
                    type="checkbox"
                    checked={activeWs.is_public}
                    disabled={sharingBusy}
                    onChange={() => void handleToggleShare()}
                  />
                  <span>Share read-only brief</span>
                </label>
                {sharePath && (
                  <div className="pv-ws-share-links">
                    <button type="button" className="pv-link" onClick={copyShareUrl}>
                      {copied ? "Copied link ✓" : "Copy link"}
                    </button>
                    <a className="pv-link" href={sharePath} onClick={() => setCaseDrawerOpen(false)}>
                      Open brief →
                    </a>
                  </div>
                )}
              </div>
            )}
          </div>
        ) : (
          <div className="pv-ws-anon">
            <span>Saved locally in this browser.</span>
            <button
              type="button"
              className="pv-link"
              onClick={() => openAuthModal("Sign in to keep multiple named workspaces and share read-only Investigation Briefs.")}
            >
              Sign in to sync &amp; share
            </button>
          </div>
        )}

        {error && <p className="pv-problem pv-problem-flush" role="alert">{error}</p>}

        {items.length === 0 ? (
          <div className="pv-drawer-empty">
            <p>Save works from Explore or any record page to keep notes and compare them later.</p>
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
