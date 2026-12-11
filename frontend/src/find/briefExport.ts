/**
 * Archival Investigation Brief & Research Case export utilities.
 * Produces deterministic, citation-complete Markdown, Linked Art / Schema.org
 * JSON-LD, BibTeX (.bib), and print-ready PDF archival dossiers without
 * inventing unverified claims or legal determinations.
 */
import { fileUrl } from "./recordModel";

export interface BriefSourceRef {
  name?: string;
  ref?: string;
  url?: string;
  licence?: string;
}

export interface ExportableBriefItem {
  id: string;
  title: string;
  artist?: string;
  kind?: string;
  kind_label?: string;
  note?: string;
  picture?: string | null;
  image_url?: string | null;
  source?: BriefSourceRef | null;
  place?: string | null;
  first?: number | null;
  last?: number | null;
  added_at?: string | null;
}

export interface ExportableBrief {
  name: string;
  description?: string;
  author?: string;
  slug?: string;
  permalink?: string;
  updated_at?: string | null;
  disclaimer?: string;
  items: ExportableBriefItem[];
}

export const DEFAULT_BRIEF_DISCLAIMER =
  "Researcher-curated investigation brief compiled from Verso archival records. " +
  "Records and leads represent source-attributed historical evidence, not legal determinations.";

export function briefThumbSrc(item: Pick<ExportableBriefItem, "picture" | "image_url">): string | null {
  if (item.picture) {
    return `/api/atlas/provenance/images/${encodeURIComponent(item.picture)}`;
  }
  if (item.image_url && item.image_url.startsWith("https://")) {
    return `/api/atlas/provenance/ext-image?url=${encodeURIComponent(item.image_url)}`;
  }
  return null;
}

export function briefYearSpan(first?: number | null, last?: number | null): string {
  if (first && last) return first === last ? String(first) : `${first}–${last}`;
  if (first) return String(first);
  if (last) return String(last);
  return "";
}

function slugifyFile(name: string): string {
  const s = name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 48);
  return s || "verso-brief";
}

function absoluteUrl(path: string, origin?: string): string {
  const base = (origin || (typeof location !== "undefined" ? location.origin : "")).replace(/\/+$/, "");
  if (!base) return path;
  return path.startsWith("http") ? path : `${base}${path.startsWith("/") ? "" : "/"}${path}`;
}

export function buildBriefMarkdown(brief: ExportableBrief, origin?: string): string {
  const exported = brief.updated_at || new Date().toISOString();
  const lines: string[] = [
    `# ${brief.name}`,
    "",
    ...(brief.description ? [brief.description, ""] : []),
    `- **Compiled by:** ${brief.author || "Verso researcher"}`,
    `- **Date:** ${exported}`,
    ...(brief.permalink ? [`- **Permalink:** ${brief.permalink}`] : []),
    `- **Records:** ${brief.items.length}`,
    "",
    `> ${brief.disclaimer || DEFAULT_BRIEF_DISCLAIMER}`,
    "",
  ];

  brief.items.forEach((it, idx) => {
    const years = briefYearSpan(it.first, it.last);
    const dossierHref = absoluteUrl(fileUrl(it.id), origin);
    lines.push(`## ${idx + 1}. ${it.title || it.id}`);
    lines.push(`- **Record ID:** \`${it.id}\``);
    if (it.artist) lines.push(`- **Artist:** ${it.artist}`);
    if (it.kind_label || it.kind) lines.push(`- **Source kind:** ${it.kind_label || it.kind}`);
    if (it.source?.name) {
      const refPart = it.source.ref ? ` (${it.source.ref})` : "";
      lines.push(`- **Repository / Registry:** ${it.source.name}${refPart}`);
    }
    if (it.source?.url) lines.push(`- **Source URL:** ${it.source.url}`);
    if (it.source?.licence) lines.push(`- **Rights / Licence:** ${it.source.licence}`);
    if (it.place) lines.push(`- **Recorded place:** ${it.place}`);
    if (years) lines.push(`- **Recorded dates:** ${years}`);
    lines.push(`- **Verso dossier:** ${dossierHref}`);
    if (it.note) lines.push(`- **Research note:** ${it.note}`);
    lines.push("");
  });

  return lines.join("\n");
}

export function buildBriefJsonLd(brief: ExportableBrief, origin?: string): string {
  const payload = {
    "@context": [
      "https://schema.org",
      {
        verso: "https://github.com/mitdbg/verso#",
        researchNote: "verso:researchNote",
        sourceReference: "verso:sourceReference",
        recordKind: "verso:recordKind",
      },
    ],
    "@type": "Collection",
    name: brief.name,
    ...(brief.description ? { description: brief.description } : {}),
    creator: {
      "@type": "Person",
      name: brief.author || "Verso Researcher",
    },
    dateModified: brief.updated_at || new Date().toISOString(),
    ...(brief.permalink ? { url: brief.permalink } : {}),
    disclaimer: brief.disclaimer || DEFAULT_BRIEF_DISCLAIMER,
    numberOfItems: brief.items.length,
    hasPart: brief.items.map((it, idx) => {
      const years = briefYearSpan(it.first, it.last);
      return {
        "@type": "ArchiveComponent",
        position: idx + 1,
        "@id": absoluteUrl(fileUrl(it.id), origin),
        identifier: it.id,
        name: it.title || it.id,
        ...(it.artist ? { creator: it.artist } : {}),
        ...(it.kind_label || it.kind ? { recordKind: it.kind_label || it.kind } : {}),
        ...(it.place ? { contentLocation: it.place } : {}),
        ...(years ? { temporalCoverage: years } : {}),
        ...(it.source?.name
          ? {
              holdingArchive: {
                "@type": "ArchiveOrganization",
                name: it.source.name,
                ...(it.source.url ? { url: it.source.url } : {}),
              },
            }
          : {}),
        ...(it.source?.ref ? { sourceReference: it.source.ref } : {}),
        ...(it.source?.url ? { sameAs: it.source.url } : {}),
        ...(it.source?.licence ? { license: it.source.licence } : {}),
        ...(it.note ? { researchNote: it.note } : {}),
      };
    }),
  };
  return JSON.stringify(payload, null, 2);
}

function escapeBib(val: string): string {
  return val
    .replace(/\\/g, "\\textbackslash{}")
    .replace(/([{}%&#$_])/g, "\\$1")
    .replace(/\s+/g, " ")
    .trim();
}

function bibKey(id: string, idx: number): string {
  const clean = id.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "");
  return `verso_${clean || `item_${idx + 1}`}`;
}

export function buildBriefBibtex(brief: ExportableBrief, origin?: string): string {
  const today = new Date().toISOString().slice(0, 10);
  const header = [
    `% Verso Investigation Brief: ${brief.name.replace(/\s+/g, " ").trim()}`,
    `% Compiled by: ${brief.author || "Verso researcher"} (${today})`,
    ...(brief.permalink ? [`% Permalink: ${brief.permalink}`] : []),
    `% Note: ${brief.disclaimer || DEFAULT_BRIEF_DISCLAIMER}`,
    "",
  ];

  const entries = brief.items.map((it, idx) => {
    const key = bibKey(it.id, idx);
    const howpub = [it.source?.name, it.kind_label || it.kind, "Verso Provenance Atlas"]
      .filter(Boolean)
      .join(" — ");
    const noteParts = [
      `Verso ID: ${it.id}`,
      it.source?.ref ? `Ref: ${it.source.ref}` : "",
      it.place ? `Place: ${it.place}` : "",
      briefYearSpan(it.first, it.last) ? `Dates: ${briefYearSpan(it.first, it.last)}` : "",
      it.source?.licence ? `Rights: ${it.source.licence}` : "",
      it.note ? `Research note: ${it.note}` : "",
    ].filter(Boolean);
    const url = it.source?.url || absoluteUrl(fileUrl(it.id), origin);
    const fields: [string, string][] = [
      ["title", it.title || it.id],
      ...(it.artist ? ([["author", it.artist]] as [string, string][]) : []),
      ["howpublished", howpub],
      ...(it.first ? ([["year", String(it.first)]] as [string, string][]) : []),
      ["url", url],
      ["urldate", today],
      ["note", noteParts.join("; ")],
    ];
    const body = fields.map(([k, v]) => `  ${k} = {${escapeBib(v)}}`).join(",\n");
    return `@misc{${key},\n${body}\n}`;
  });

  return [...header, entries.join("\n\n"), ""].join("\n");
}

export function downloadBriefFile(content: string, filename: string, mimeType: string): void {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export function briefBaseFilename(brief: Pick<ExportableBrief, "slug" | "name">): string {
  return brief.slug ? `verso-brief-${brief.slug}` : `verso-case-${slugifyFile(brief.name)}`;
}

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/** Open a clean standalone archival print/PDF sheet for any local or synced Case. */
export function openPrintableBrief(brief: ExportableBrief): void {
  const win = window.open("", "_blank", "noopener,noreferrer");
  if (!win) {
    window.print();
    return;
  }
  const exported = new Date().toLocaleDateString("en-US", { year: "numeric", month: "long", day: "numeric" });
  const rowsHtml = brief.items
    .map((it, idx) => {
      const years = briefYearSpan(it.first, it.last);
      const meta = [it.artist, it.kind_label || it.kind, it.place, years, it.id].filter(Boolean).join(" · ");
      const sourceLine = [it.source?.name, it.source?.ref, it.source?.licence].filter(Boolean).join(" · ");
      return `
        <li class="item">
          <div class="num">${idx + 1}</div>
          <div class="body">
            <h3>${escapeHtml(it.title || it.id)}</h3>
            <p class="meta">${escapeHtml(meta)}</p>
            ${sourceLine ? `<p class="src">${escapeHtml(sourceLine)}${it.source?.url ? ` — ${escapeHtml(it.source.url)}` : ""}</p>` : ""}
            ${it.note ? `<blockquote>${escapeHtml(it.note)}</blockquote>` : ""}
          </div>
        </li>`;
    })
    .join("");

  win.document.write(`<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>${escapeHtml(brief.name)} · Verso Investigation Brief</title>
  <style>
    @page { margin: 18mm; }
    body { font-family: Georgia, "Times New Roman", serif; color: #191714; margin: 0; padding: 28px; max-width: 820px; }
    .kicker { font-family: -apple-system, BlinkMacSystemFont, sans-serif; font-size: 11px; letter-spacing: 0.08em; text-transform: uppercase; color: #6e675d; margin: 0 0 6px; }
    h1 { font-size: 26px; font-weight: 500; margin: 0 0 8px; }
    .sub { font-family: -apple-system, BlinkMacSystemFont, sans-serif; font-size: 13px; color: #544e46; margin: 0 0 14px; }
    .disclaimer { border-left: 2px solid #9a742b; padding: 8px 12px; background: #f7f5ef; font-family: -apple-system, BlinkMacSystemFont, sans-serif; font-size: 12px; color: #4a443c; margin: 0 0 20px; }
    ol { list-style: none; padding: 0; margin: 0; border-top: 1px solid #d8d2c6; }
    .item { display: flex; gap: 14px; padding: 14px 0; border-bottom: 1px solid #e6e1d7; break-inside: avoid; }
    .num { font-family: ui-monospace, monospace; font-size: 12px; color: #6e675d; min-width: 24px; padding-top: 2px; }
    .body h3 { font-size: 16px; font-weight: 600; margin: 0 0 4px; }
    .meta, .src { font-family: -apple-system, BlinkMacSystemFont, sans-serif; font-size: 12px; color: #544e46; margin: 2px 0; }
    blockquote { margin: 8px 0 0; padding: 6px 10px; border-left: 2px solid #b59a63; background: #faf8f3; font-size: 13px; line-height: 1.5; }
  </style>
</head>
<body>
  <p class="kicker">Verso · Art Provenance Investigation Brief</p>
  <h1>${escapeHtml(brief.name)}</h1>
  <p class="sub">${escapeHtml([brief.author ? `Compiled by ${brief.author}` : "", exported, `${brief.items.length} records`].filter(Boolean).join(" · "))}</p>
  ${brief.description ? `<p>${escapeHtml(brief.description)}</p>` : ""}
  <div class="disclaimer">${escapeHtml(brief.disclaimer || DEFAULT_BRIEF_DISCLAIMER)}</div>
  <ol>${rowsHtml}</ol>
  <script>window.onload = function() { window.print(); };</script>
</body>
</html>`);
  win.document.close();
}
