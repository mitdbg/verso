/**
 * Calm archival Sign In / Create Account modal supporting configured OAuth 2.0
 * providers (Google, GitHub, ORCID) alongside Email + Password registration.
 */
import { useEffect, useId, useState, type FormEvent } from "react";
import { closeAuthModal, loginWithPassword, registerWithPassword, useAuth } from "./authStore";

export function AuthModal() {
  const auth = useAuth();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const idPrefix = useId();

  useEffect(() => {
    if (!auth.modalOpen) return;
    setError(auth.oauthError || "");
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") closeAuthModal();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [auth.modalOpen, auth.oauthError]);

  if (!auth.modalOpen) return null;

  const nextPath = encodeURIComponent(`${location.pathname}${location.search}`);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setError("");
    setBusy(true);
    try {
      if (mode === "login") {
        await loginWithPassword(email.trim(), password);
      } else {
        await registerWithPassword(email.trim(), password, displayName.trim());
      }
      setPassword("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className="pv-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label={mode === "login" ? "Sign in to Verso" : "Create a Verso account"}
      onMouseDown={e => { if (e.target === e.currentTarget) closeAuthModal(); }}
    >
      <div className="pv-modal pv-auth-modal">
        <div className="pv-modal-head">
          <div>
            <h2>{mode === "login" ? "Sign in to Verso" : "Create a Verso account"}</h2>
            <p className="pv-meta">
              {auth.modalReason || "Optional for browsing. Sign in to use AI research features, sync workspaces, and share briefs."}
            </p>
          </div>
          <button type="button" className="pv-x" aria-label="Close" onClick={closeAuthModal}>×</button>
        </div>

        <div className="pv-modal-body pv-auth-body">
          {auth.providers.length > 0 && (
            <>
              <div className="pv-oauth-list">
                {auth.providers.map(p => (
                  <a
                    key={p.id}
                    className="pv-btn pv-oauth-btn"
                    href={`/api/auth/oauth/${encodeURIComponent(p.id)}/start?next=${nextPath}`}
                  >
                    Continue with {p.label}
                  </a>
                ))}
              </div>
              <div className="pv-auth-divider"><span>or use email</span></div>
            </>
          )}

          <div className="pv-seg pv-seg-words pv-auth-tabs" role="tablist" aria-label="Account mode">
            <button
              type="button"
              role="tab"
              aria-selected={mode === "login"}
              aria-pressed={mode === "login"}
              onClick={() => { setMode("login"); setError(""); }}
            >
              Sign in
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === "register"}
              aria-pressed={mode === "register"}
              onClick={() => { setMode("register"); setError(""); }}
            >
              Create account
            </button>
          </div>

          <form className="pv-auth-form" onSubmit={e => void submit(e)}>
            {mode === "register" && (
              <label className="pv-auth-field" htmlFor={`${idPrefix}-name`}>
                <span>Name</span>
                <input
                  id={`${idPrefix}-name`}
                  type="text"
                  autoComplete="name"
                  placeholder="Dr. Ada Lovelace"
                  value={displayName}
                  onChange={e => setDisplayName(e.target.value)}
                  disabled={busy}
                />
              </label>
            )}
            <label className="pv-auth-field" htmlFor={`${idPrefix}-email`}>
              <span>Email</span>
              <input
                id={`${idPrefix}-email`}
                type="email"
                required
                autoComplete="email"
                placeholder="researcher@institution.org"
                value={email}
                onChange={e => setEmail(e.target.value)}
                disabled={busy}
              />
            </label>
            <label className="pv-auth-field" htmlFor={`${idPrefix}-pw`}>
              <span>Password</span>
              <input
                id={`${idPrefix}-pw`}
                type="password"
                required
                minLength={8}
                autoComplete={mode === "login" ? "current-password" : "new-password"}
                placeholder={mode === "register" ? "At least 8 characters" : "Your password"}
                value={password}
                onChange={e => setPassword(e.target.value)}
                disabled={busy}
              />
            </label>

            {error && <p className="pv-problem pv-problem-flush" role="alert">{error}</p>}

            <button type="submit" className="pv-btn is-primary pv-auth-submit" disabled={busy || !email.trim() || password.length < 8}>
              {busy ? "Working…" : mode === "login" ? "Sign in" : "Create free account"}
            </button>
          </form>

          <p className="pv-meta pv-auth-foot">
            Explore, Map, Network, Triage, and every archival dossier remain open without signing in.
          </p>
        </div>
      </div>
    </div>
  );
}
