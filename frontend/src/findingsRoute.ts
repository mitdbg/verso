/** Art provenance lives under /provenance, the path of its own knowledge base. */
export const isFindingsPath = (pathname: string) => /^\/provenance(\/|$)/.test(pathname);
