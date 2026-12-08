/**
 * Caching for Atlas API reads.
 *
 * Atlas reads one published graph generation, which never changes, so an
 * answer fetched once stays right. Two layers use that:
 *
 * 1. In memory, for this page: every GET is kept by its path (the most
 *    recently used `LIMIT`), and callers asking for a path that is already on
 *    its way share that request. Going back to a place, or opening a record
 *    whose data was fetched while the pointer was over its row, costs no
 *    round trip.
 * 2. In the browser's HTTP cache, across reloads: the server names its
 *    generation and code in a cache tag. Sending the tag back (`g=`) makes the
 *    server answer `immutable`, so the browser stops asking. The tag is taken
 *    only from the bootstrap, which arrives with the page and is revalidated
 *    on every load. It is never stored: a tag remembered from last week would
 *    address last week's answers, which the browser still holds as immutable,
 *    and show an old graph version under the new one's name.
 */

const LIMIT = 400;

let tag = "";

/** The path with the server's cache tag, once one is known. */
export function tagged(path: string): string {
  if (!tag) return path;
  const join = !path.includes("?") ? "?" : path.endsWith("?") || path.endsWith("&") ? "" : "&";
  return `${path}${join}g=${encodeURIComponent(tag)}`;
}

/** Take the cache tag the bootstrap carries (`cache_tag`). Requests made before it arrives go untagged. */
export function setTag(next: string | null | undefined): void {
  if (!next || next === tag) return;
  if (tag) entries.clear();   // another generation or deployment: drop what the old one said
  tag = next;
}

interface Entry { promise: Promise<unknown>; settled: boolean }
const entries = new Map<string, Entry>();

const aborted = () => new DOMException("The request was aborted.", "AbortError");

/**
 * The value for `path`: from memory, from a request already under way, or from `load`.
 *
 * The shared request is never aborted (its answer is kept for the next
 * caller); `signal` only releases this caller, with an `AbortError`.
 */
export function remember<T>(path: string, load: () => Promise<T>, signal?: AbortSignal): Promise<T> {
  let entry = entries.get(path);
  if (entry) {
    entries.delete(path);          // re-insert: most recently used last
    entries.set(path, entry);
  } else {
    const created: Entry = { promise: Promise.resolve(), settled: false };
    created.promise = load().then(value => { created.settled = true; return value; }, error => {
      if (entries.get(path) === created) entries.delete(path);   // an error is not an answer; ask again next time
      throw error;
    });
    created.promise.catch(() => { /* reported to each caller below */ });
    entry = created;
    entries.set(path, entry);
    if (entries.size > LIMIT) {
      for (const [key, old] of entries) {
        if (entries.size <= LIMIT) break;
        if (old.settled) entries.delete(key);
      }
    }
  }
  const shared = entry.promise as Promise<T>;
  if (!signal) return shared;
  if (signal.aborted) return Promise.reject(aborted());
  return new Promise<T>((resolve, reject) => {
    const stop = () => reject(aborted());
    signal.addEventListener("abort", stop, { once: true });
    shared.then(resolve, reject).finally(() => signal.removeEventListener("abort", stop));
  });
}

/** Whether an answer for `path` is in memory or on its way. */
export const isRemembered = (path: string) => entries.has(path);

/** Forget everything (tests). */
export function forgetAll(): void {
  entries.clear();
}
