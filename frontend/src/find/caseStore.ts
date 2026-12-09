/**
 * Persistent Research Case / Shortlist store.
 * Syncs with GET/POST /api/atlas/provenance/shortlist when the server has
 * VERSO_NOTES_DIR enabled, and falls back gracefully to localStorage when
 * running in read-only mode.
 */
import { useEffect, useState } from "react";

export interface CaseItem {
  key: string;
  ids: string[];
  title: string;
  artist?: string;
  kind?: string;
  note: string;
  updated_at: string;
}

interface CaseState {
  items: CaseItem[];
  serverEnabled: boolean;
  loaded: boolean;
  open: boolean;
  error: string;
}

const STORAGE_KEY = "verso-research-case-v1";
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

let state: CaseState = {
  items: typeof window !== "undefined" ? readLocal() : [],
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

function mapServerItems(raw: ServerShortlistItem[]): CaseItem[] {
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

let initStarted = false;

export async function refreshCase(): Promise<void> {
  try {
    const res = await fetch("/api/atlas/provenance/shortlist", { headers: { Accept: "application/json" } });
    if (!res.ok) {
      setState({ loaded: true, serverEnabled: false });
      return;
    }
    const body = (await res.json()) as { enabled?: boolean; items?: ServerShortlistItem[] };
    if (body.enabled) {
      const mapped = mapServerItems(body.items || []);
      writeLocal(mapped);
      setState({ items: mapped, serverEnabled: true, loaded: true, error: "" });
    } else {
      setState({ items: readLocal(), serverEnabled: false, loaded: true, error: "" });
    }
  } catch {
    setState({ items: readLocal(), serverEnabled: false, loaded: true });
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
  writeLocal(next);
  setState({ items: next, error: "" });
  if (state.serverEnabled) {
    try {
      await postShortlist({ op: "add", ids: [record.id], note: record.note || "" });
      await refreshCase();
    } catch (err) {
      setState({ error: err instanceof Error ? err.message : "Could not save to server." });
    }
  }
}

export async function removeFromCase(key: string): Promise<void> {
  const next = state.items.filter(i => i.key !== key);
  writeLocal(next);
  setState({ items: next, error: "" });
  if (state.serverEnabled) {
    try {
      await postShortlist({ op: "remove", key });
    } catch (err) {
      setState({ error: err instanceof Error ? err.message : "Could not remove from server." });
    }
  }
}

export async function updateCaseNote(key: string, note: string): Promise<void> {
  const next = state.items.map(i => (i.key === key ? { ...i, note, updated_at: new Date().toISOString() } : i));
  writeLocal(next);
  setState({ items: next, error: "" });
  if (state.serverEnabled) {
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
    if (!initStarted && typeof window !== "undefined") {
      initStarted = true;
      void refreshCase();
    }
    return () => { listeners.delete(sync); };
  }, []);
  return snap;
}
