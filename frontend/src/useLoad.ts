import { useCallback, useEffect, useState } from "react";

export interface Loaded<T> {
  /** The value for the current key, or null while it loads or after an error. */
  data: T | null;
  /** The last value loaded for any key, to show dimmed while the next one loads. */
  previous: T | null;
  error: string; loading: boolean; retry: () => void;
  /** The service said there is no such thing (404): asking again will not help. */
  missing: boolean;
}

interface State<T> { dataKey: string | null; data: T | null; errorKey: string | null; error: string; missing?: boolean }

/** Load one value for a key; abort stale requests; keep the last value; offer a retry. */
export function useLoad<T>(key: string | null, load: (signal: AbortSignal) => Promise<T>): Loaded<T> {
  const [state, setState] = useState<State<T>>({ dataKey: null, data: null, errorKey: null, error: "" });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!key) return;
    const controller = new AbortController();
    setState(s => ({ ...s, errorKey: null, error: "" }));
    load(controller.signal).then(data => setState({ dataKey: key, data, errorKey: null, error: "" })).catch(reason => {
      if ((reason as Error).name !== "AbortError") setState(s => ({ ...s, errorKey: key, error: (reason as Error).message, missing: (reason as { status?: number }).status === 404 }));
    });
    return () => controller.abort();
    // `load` is recreated each render; the key names everything it depends on.
  }, [key, attempt]);
  const retry = useCallback(() => setAttempt(a => a + 1), []);
  const current = !!key && state.dataKey === key;
  const error = !!key && state.errorKey === key ? state.error : "";
  return { data: current ? state.data : null, previous: state.data, error, loading: !!key && !current && !error, retry, missing: !!error && !!state.missing };
}
