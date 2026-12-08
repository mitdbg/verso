/**
 * Requests started by the inline script in index.html (see vite.config.ts),
 * before the app's scripts arrive. Each result is taken once; a missing or
 * failed one is null, and the caller then fetches normally.
 */
type Store = Record<string, Promise<unknown> | undefined>;

const store = (): Store | undefined => (globalThis as unknown as { __atlasPrefetch?: Store }).__atlasPrefetch;

/** The answer of the one page a link opened, inlined by the Atlas service (`window.__atlasPage`). */
interface InlinedPage { view: string; id: string; filter: Record<string, string>; body: unknown }

/**
 * The inlined answer for this page, once: only when it is for the same view and identifier and was
 * computed under the same filter (`filter` in the bootstrap's words: period, start, end, fam,
 * facet, dataset). Anything else is null, and the caller asks the service.
 */
export function takePage<T>(view: string, id: string, filter: Record<string, string | undefined | null> = {}): T | null {
  const w = globalThis as unknown as { __atlasPage?: InlinedPage | null };
  const page = w.__atlasPage;
  if (!page || page.view !== view || page.id !== id) return null;
  const keys = new Set([...Object.keys(page.filter || {}), ...Object.keys(filter)]);
  for (const k of keys) if ((page.filter?.[k] || "") !== (filter[k] || "")) return null;
  w.__atlasPage = null;
  return page.body as T;
}

export function takePrefetched<T>(url: string): Promise<T | null> | null {
  const s = store();
  const found = s?.[url];
  if (!found) return null;
  delete s![url];
  return found as Promise<T | null>;
}

/**
 * Blocks of a basemap archive the inline script of index.html asked for as soon as the page
 * arrived (`window.__atlasSeed`, see vite.config.ts), for pmtiles.ts. Null when none were asked
 * for, or for another block size.
 */
export function seededBlocks(path: string, blockBytes: number): ((index: number) => Promise<Uint8Array | null> | undefined) | null {
  const seed = (globalThis as unknown as { __atlasSeed?: Record<string, { block: number; blocks: Record<number, Promise<Uint8Array | null>> }> }).__atlasSeed?.[path];
  if (!seed || seed.block !== blockBytes) return null;
  return index => {
    const found = seed.blocks[index];
    delete seed.blocks[index];
    return found;
  };
}
