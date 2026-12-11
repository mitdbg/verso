/**
 * Client auth store for optional Verso accounts (OAuth 2.0 + Email/Password).
 * Browsing remains open without signing in; signing in unlocks persistent
 * per-user Workspaces, shareable Investigation Briefs, and AI features.
 */
import { useEffect, useState } from "react";

export interface AuthUser {
  id: string;
  email: string;
  display_name: string;
  avatar_url?: string;
  role?: string;
}

export interface OAuthProvider {
  id: string;
  label: string;
}

export interface AuthState {
  loaded: boolean;
  enabled: boolean;
  authenticated: boolean;
  user: AuthUser | null;
  providers: OAuthProvider[];
  passwordEnabled: boolean;
  aiRequiresLogin: boolean;
  modalOpen: boolean;
  modalReason: string;
  oauthError: string;
}

let state: AuthState = {
  loaded: false,
  enabled: false,
  authenticated: false,
  user: null,
  providers: [],
  passwordEnabled: true,
  aiRequiresLogin: false,
  modalOpen: false,
  modalReason: "",
  oauthError: "",
};

const listeners = new Set<() => void>();
const authChangeHooks = new Set<(user: AuthUser | null) => void>();
let initStarted = false;

function emit(): void {
  listeners.forEach(fn => fn());
}

function setState(patch: Partial<AuthState>): void {
  const prevId = state.user?.id ?? null;
  state = { ...state, ...patch };
  emit();
  const nextId = state.user?.id ?? null;
  if (prevId !== nextId) {
    authChangeHooks.forEach(fn => fn(state.user));
  }
}

export function onAuthUserChange(cb: (user: AuthUser | null) => void): () => void {
  authChangeHooks.add(cb);
  return () => { authChangeHooks.delete(cb); };
}

export function getAuthSnapshot(): AuthState {
  return state;
}

export async function refreshAuth(): Promise<AuthState> {
  try {
    const res = await fetch("/api/auth/me", {
      headers: { Accept: "application/json" },
      credentials: "same-origin",
    });
    if (!res.ok) {
      setState({ loaded: true, enabled: false, authenticated: false, user: null });
      return state;
    }
    const body = (await res.json()) as {
      enabled?: boolean;
      authenticated?: boolean;
      user?: AuthUser | null;
      providers?: OAuthProvider[];
      password_enabled?: boolean;
      ai_requires_login?: boolean;
    };
    setState({
      loaded: true,
      enabled: Boolean(body.enabled),
      authenticated: Boolean(body.authenticated && body.user),
      user: body.user ?? null,
      providers: Array.isArray(body.providers) ? body.providers : [],
      passwordEnabled: body.password_enabled !== false,
      aiRequiresLogin: Boolean(body.ai_requires_login),
    });
  } catch {
    setState({ loaded: true });
  }
  return state;
}

export function openAuthModal(reason = "", oauthError = ""): void {
  setState({ modalOpen: true, modalReason: reason, oauthError });
}

export function closeAuthModal(): void {
  setState({ modalOpen: false, modalReason: "", oauthError: "" });
}

async function parseError(res: Response, fallback: string): Promise<string> {
  try {
    const data = (await res.json()) as { detail?: string | { message?: string } };
    if (typeof data.detail === "string" && data.detail) return data.detail;
    if (data.detail && typeof data.detail === "object" && data.detail.message) return data.detail.message;
  } catch {
    // fall through
  }
  return fallback;
}

export async function loginWithPassword(email: string, password: string): Promise<AuthUser> {
  const res = await fetch("/api/auth/login", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify({ email, password }),
  });
  if (!res.ok) {
    throw new Error(await parseError(res, "Could not sign in."));
  }
  const body = (await res.json()) as { user: AuthUser };
  setState({ authenticated: true, user: body.user, modalOpen: false, modalReason: "", loaded: true, enabled: true });
  return body.user;
}

export async function registerWithPassword(email: string, password: string, displayName: string): Promise<AuthUser> {
  const res = await fetch("/api/auth/register", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify({ email, password, display_name: displayName }),
  });
  if (!res.ok) {
    throw new Error(await parseError(res, "Could not create account."));
  }
  const body = (await res.json()) as { user: AuthUser };
  setState({ authenticated: true, user: body.user, modalOpen: false, modalReason: "", loaded: true, enabled: true });
  return body.user;
}

export async function logout(): Promise<void> {
  try {
    await fetch("/api/auth/logout", {
      method: "POST",
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    });
  } catch {
    // clear client state regardless
  }
  setState({ authenticated: false, user: null });
}

export function useAuth(): AuthState {
  const [snap, setSnap] = useState<AuthState>(state);
  useEffect(() => {
    const sync = () => setSnap(state);
    listeners.add(sync);
    if (!initStarted && typeof window !== "undefined") {
      initStarted = true;
      const sp = new URLSearchParams(window.location.search);
      const oauthErr = (sp.get("auth_error") || "").trim();
      if (oauthErr) {
        sp.delete("auth_error");
        const qs = sp.toString();
        history.replaceState(null, "", `${window.location.pathname}${qs ? `?${qs}` : ""}${window.location.hash}`);
        openAuthModal("", oauthErr);
      }
      void refreshAuth();
    }
    return () => { listeners.delete(sync); };
  }, []);
  return snap;
}
