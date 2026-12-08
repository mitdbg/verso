/** "okg:…:gen:20261009T065433296042Z:b838…" -> "9 Oct 2026, 06:54 UTC". */
export function generationLabel(id: string): string {
  const m = /:gen:(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})/.exec(id);
  if (!m) return id;
  const date = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]));
  return `${date.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" })}, ${m[4]}:${m[5]} UTC`;
}
