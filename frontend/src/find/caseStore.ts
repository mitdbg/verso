/**
 * Persistent Research Case / Per-User Workspace store.
 * - Anonymous visitors: saves pinned works & notes in localStorage (or server shortlist when enabled).
 * - Signed-in users: syncs multiple named Workspaces directly to PostgreSQL
 *   (/api/atlas/provenance/workspaces), migrates any anonymous browser pins on sign-in,
 *   and supports toggleable public Investigation Brief permalinks (/provenance/brief/<slug>).
 */
import { useEffect, useState } from "react";
import { getAuthSnapshot, onAuthUserChange } from "./authStore";

export interface CaseItemSource {
  name?: string;
  ref?: string;
  url?: string;
  licence?: string;
}

export interface CaseItem {
  key: string;
  ids: string[];
  title: string;
  artist?: string;
  kind?: string;
  note: string;
  updated_at: string;
  picture?: string | null;
  image_url?: string | null;
  source?: CaseItemSource | null;
  place?: string | null;
  first?: number | null;
  last?: number | null;
}

export interface WorkspaceSummary {
  id: string;
  name: string;
  description: string;
  share_slug: string | null;
  is_public: boolean;
  item_count: number;
  created_at: string | null;
  updated_at: string | null;
}

interface CaseState {
  items: CaseItem[];
  workspaces: WorkspaceSummary[];
  activeWorkspaceId: string | null;
  mode: "local" | "shortlist" | "workspace";
  serverEnabled: boolean;
  loaded: boolean;
  open: boolean;
  error: string;
}

const STORAGE_KEY = "verso-research-case-v1";
const ACTIVE_WS_KEY = "verso-active-workspace-v1";
const listeners = new Set<() => void>();

function readLocal(): CaseItem[] {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function writeLocal(items: CaseItem[]): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(items));
  } catch {
    // ignore quota errors
  }
}

function readSavedWsId(): string | null {
  try {
    return localStorage.getItem(ACTIVE_WS_KEY) || null;
  } catch {
    return null;
  }
}

function writeSavedWsId(id: string | null): void {
  try {
    if (id) localStorage.setItem(ACTIVE_WS_KEY, id);
    else localStorage.removeItem(ACTIVE_WS_KEY);
  } catch {
    // ignore
  }
}

let state: CaseState = {
  items: typeof window !== "undefined" ? readLocal() : [],
  workspaces: [],
  activeWorkspaceId: typeof window !== "undefined" ? readSavedWsId() : null,
  mode: "local",
  serverEnabled: false,
  loaded: false,
  open: false,
  error: "",
};

function emit(): void {
  listeners.forEach(fn => fn());
}

function setState(patch: Partial<CaseState>): void {
  state = { ...state, ...patch };
  emit();
}

interface ServerShortlistItem {
  key: string;
  ids: string[];
  note?: string;
  updated_at?: string;
  records?: { id: string; title?: string; artist?: string; kind?: string }[];
}

interface WorkspaceItemDTO {
  id?: string;
  record_id?: string;
  title?: string;
  artist?: string;
  kind?: string;
  kind_label?: string;
  note?: string;
  picture?: string | null;
  image_url?: string | null;
  source?: CaseItemSource | null;
  place?: string | null;
  first?: number | null;
  last?: number | null;
  added_at?: string | null;
  addedAt?: number;
}

function mapShortlistItems(raw: ServerShortlistItem[]): CaseItem[] {
  return raw.map(item => {
    const first = item.records?.[0];
    return {
      key: item.key,
      ids: item.ids,
      title: first?.title || item.ids[0] || item.key,
      artist: first?.artist || "",
      kind: first?.kind || "",
      note: item.note || "",
      updated_at: item.updated_at || new Date().toISOString(),
    };
  });
}

function mapWorkspaceItems(raw: WorkspaceItemDTO[]): CaseItem[] {
  const out: CaseItem[] = [];
  for (const item of raw) {
    const rid = item.id || item.record_id || "";
    if (!rid) continue;
    out.push({
      key: rid,
      ids: [rid],
      title: item.title || rid,
      artist: item.artist || "",
      kind: item.kind_label || item.kind || "",
      note: item.note || "",
      picture: item.picture ?? null,
      image_url: item.image_url ?? null,
      source: item.source ?? null,
      place: item.place ?? null,
      first: item.first ?? null,
      last: item.last ?? null,
      updated_at: item.added_at || (item.addedAt ? new Date(item.addedAt).toISOString() : new Date().toISOString()),
    });
  }
  return out;
}

let initStarted = false;
let authSubscribed = false;

async function loadWorkspaceItems(wsId: string): Promise<CaseItem[]> {
  const res = await fetch(`/api/atlas/provenance/workspaces/${encodeURIComponent(wsId)}/items`, {
    credentials: "same-origin",
    headers: { Accept: "application/json" },
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const body = (await res.json()) as { items?: WorkspaceItemDTO[] };
  return mapWorkspaceItems(body.items || []);
}

async function syncUserWorkspaces(migrateLocal = false): Promise<void> {
  try {
    const res = await fetch("/api/atlas/provenance/workspaces", {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    });
    if (!res.ok) {
      await loadAnonymousCase();
      return;
    }
    const body = (await res.json()) as { workspaces?: WorkspaceSummary[] };
    const list = body.workspaces || [];
    if (list.length === 0) {
      setState({ workspaces: [], activeWorkspaceId: null, items: [], mode: "workspace", serverEnabled: true, loaded: true, error: "" });
      return;
    }
    const preferred = state.activeWorkspaceId && list.some(w => w.id === state.activeWorkspaceId)
      ? state.activeWorkspaceId
      : list[0].id;
    writeSavedWsId(preferred);

    // One-time seamless migration of any anonymous localStorage pins on sign-in
    if (migrateLocal) {
      const localPins = readLocal();
      if (localPins.length > 0) {
        for (const pin of localPins) {
          const rid = pin.ids[0] || pin.key;
          if (!rid) continue;
          await fetch(`/api/atlas/provenance/workspaces/${encodeURIComponent(preferred)}/items`, {
            method: "POST",
            credentials: "same-origin",
            headers: { "Content-Type": "application/json", Accept: "application/json" },
            body: JSON.stringify({
              record_id: rid,
              title: pin.title,
              artist: pin.artist || "",
              kind: pin.kind || "",
              note: pin.note || "",
            }),
          }).catch(() => undefined);
        }
        writeLocal([]);
      }
    }

    const items = await loadWorkspaceItems(preferred);
    const updatedList = list.map(w => (w.id === preferred ? { ...w, item_count: items.length } : w));
    setState({
      workspaces: updatedList,
      activeWorkspaceId: preferred,
      items,
      mode: "workspace",
      serverEnabled: true,
      loaded: true,
      error: "",
    });
  } catch (err) {
    setState({
      loaded: true,
      error: err instanceof Error ? err.message : "Could not load workspaces.",
    });
  }
}

async function loadAnonymousCase(): Promise<void> {
  try {
    const res = await fetch("/api/atlas/provenance/shortlist", { headers: { Accept: "application/json" } });
    if (!res.ok) {
      setState({ items: readLocal(), workspaces: [], activeWorkspaceId: null, mode: "local", loaded: true, serverEnabled: false });
      return;
    }
    const body = (await res.json()) as { enabled?: boolean; items?: ServerShortlistItem[] };
    if (body.enabled) {
      const mapped = mapShortlistItems(body.items || []);
      writeLocal(mapped);
      setState({ items: mapped, workspaces: [], activeWorkspaceId: null, mode: "shortlist", serverEnabled: true, loaded: true, error: "" });
    } else {
      setState({ items: readLocal(), workspaces: [], activeWorkspaceId: null, mode: "local", serverEnabled: false, loaded: true, error: "" });
    }
  } catch {
    setState({ items: readLocal(), workspaces: [], activeWorkspaceId: null, mode: "local", serverEnabled: false, loaded: true });
  }
}

export async function refreshCase(): Promise<void> {
  if (getAuthSnapshot().authenticated) {
    await syncUserWorkspaces(false);
  } else {
    await loadAnonymousCase();
  }
}

async function postShortlist(payload: Record<string, unknown>): Promise<boolean> {
  const res = await fetch("/api/atlas/provenance/shortlist", {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(text || `HTTP ${res.status}`);
  }
  return true;
}

export function setCaseDrawerOpen(open: boolean): void {
  setState({ open });
}

export function toggleCaseDrawer(): void {
  setState({ open: !state.open });
}

export async function selectWorkspace(wsId: string): Promise<void> {
  if (!wsId || state.mode !== "workspace") return;
  writeSavedWsId(wsId);
  setState({ activeWorkspaceId: wsId, error: "" });
  try {
    const items = await loadWorkspaceItems(wsId);
    setState({
      items,
      workspaces: state.workspaces.map(w => (w.id === wsId ? { ...w, item_count: items.length } : w)),
    });
  } catch (err) {
    setState({ error: err instanceof Error ? err.message : "Could not load workspace." });
  }
}

export async function createWorkspace(name: string, description = ""): Promise<void> {
  const trimmed = name.trim();
  if (!trimmed) return;
  try {
    const res = await fetch("/api/atlas/provenance/workspaces", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ name: trimmed, description: description.trim() }),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const body = (await res.json()) as { workspace?: WorkspaceSummary } | WorkspaceSummary;
    const ws = "workspace" in body && body.workspace ? body.workspace : (body as WorkspaceSummary);
    writeSavedWsId(ws.id);
    setState({
      workspaces: [ws, ...state.workspaces],
      activeWorkspaceId: ws.id,
      items: [],
      error: "",
    });
  } catch (err) {
    setState({ error: err instanceof Error ? err.message : "Could not create workspace." });
  }
}

export async function toggleWorkspaceShare(wsId: string, isPublic: boolean): Promise<WorkspaceSummary | null> {
  try {
    const res = await fetch(`/api/atlas/provenance/workspaces/${encodeURIComponent(wsId)}`, {
      method: "PATCH",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ is_public: isPublic }),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const body = (await res.json()) as { workspace?: WorkspaceSummary } | WorkspaceSummary;
    const updated = "workspace" in body && body.workspace ? body.workspace : (body as WorkspaceSummary);
    setState({
      workspaces: state.workspaces.map(w => (w.id === wsId ? { ...w, ...updated } : w)),
      error: "",
    });
    return updated;
  } catch (err) {
    setState({ error: err instanceof Error ? err.message : "Could not update sharing." });
    return null;
  }
}

export async function pinToCase(record: { id: string; title?: string; artist?: string; kind?: string; note?: string }): Promise<void> {
  const key = record.id;
  if (state.items.some(i => i.key === key)) return;
  const optimistic: CaseItem = {
    key,
    ids: [record.id],
    title: record.title || record.id,
    artist: record.artist || "",
    kind: record.kind || "",
    note: record.note || "",
    updated_at: new Date().toISOString(),
  };
  const next = [optimistic, ...state.items];

  if (state.mode === "workspace" && state.activeWorkspaceId) {
    const wsId = state.activeWorkspaceId;
    setState({
      items: next,
      workspaces: state.workspaces.map(w => (w.id === wsId ? { ...w, item_count: next.length } : w)),
      error: "",
    });
    try {
      const res = await fetch(`/api/atlas/provenance/workspaces/${encodeURIComponent(wsId)}/items`, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({
          record_id: record.id,
          title: record.title || record.id,
          artist: record.artist || "",
          kind: record.kind || "",
          note: record.note || "",
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
    } catch (err) {
      setState({ error: err instanceof Error ? err.message : "Could not save item to workspace." });
    }
    return;
  }

  writeLocal(next);
  setState({ items: next, error: "" });
  if (state.mode === "shortlist") {
    try {
      await postShortlist({ op: "add", ids: [record.id], note: record.note || "" });
      await loadAnonymousCase();
    } catch (err) {
      setState({ error: err instanceof Error ? err.message : "Could not save to server." });
    }
  }
}

export async function removeFromCase(key: string): Promise<void> {
  const next = state.items.filter(i => i.key !== key);
  if (state.mode === "workspace" && state.activeWorkspaceId) {
    const wsId = state.activeWorkspaceId;
    setState({
      items: next,
      workspaces: state.workspaces.map(w => (w.id === wsId ? { ...w, item_count: next.length } : w)),
      error: "",
    });
    try {
      const res = await fetch(
        `/api/atlas/provenance/workspaces/${encodeURIComponent(wsId)}/items/${encodeURIComponent(key)}`,
        { method: "DELETE", credentials: "same-origin", headers: { Accept: "application/json" } },
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
    } catch (err) {
      setState({ error: err instanceof Error ? err.message : "Could not remove item from workspace." });
    }
    return;
  }

  writeLocal(next);
  setState({ items: next, error: "" });
  if (state.mode === "shortlist") {
    try {
      await postShortlist({ op: "remove", key });
    } catch (err) {
      setState({ error: err instanceof Error ? err.message : "Could not remove from server." });
    }
  }
}

export async function updateCaseNote(key: string, note: string): Promise<void> {
  const existing = state.items.find(i => i.key === key);
  const next = state.items.map(i => (i.key === key ? { ...i, note, updated_at: new Date().toISOString() } : i));
  if (state.mode === "workspace" && state.activeWorkspaceId) {
    const wsId = state.activeWorkspaceId;
    setState({ items: next, error: "" });
    try {
      const res = await fetch(`/api/atlas/provenance/workspaces/${encodeURIComponent(wsId)}/items`, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({
          record_id: key,
          title: existing?.title || key,
          artist: existing?.artist || "",
          kind: existing?.kind || "",
          note,
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
    } catch (err) {
      setState({ error: err instanceof Error ? err.message : "Could not update note." });
    }
    return;
  }

  writeLocal(next);
  setState({ items: next, error: "" });
  if (state.mode === "shortlist") {
    try {
      await postShortlist({ op: "note", key, note });
    } catch (err) {
      setState({ error: err instanceof Error ? err.message : "Could not update note." });
    }
  }
}

export function isPinned(recordId: string): boolean {
  return state.items.some(i => i.key === recordId || i.ids.includes(recordId));
}

export function useCaseStore(): CaseState {
  const [snap, setSnap] = useState<CaseState>(state);
  useEffect(() => {
    const sync = () => setSnap(state);
    listeners.add(sync);
    if (!authSubscribed && typeof window !== "undefined") {
      authSubscribed = true;
      onAuthUserChange(user => {
        if (user) {
          void syncUserWorkspaces(true);
        } else {
          void loadAnonymousCase();
        }
      });
    }
    if (!initStarted && typeof window !== "undefined") {
      initStarted = true;
      void refreshCase();
    }
    return () => { listeners.delete(sync); };
  }, []);
  return snap;
}
