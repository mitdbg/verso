/**
 * Public read-only Shareable Investigation Brief (/provenance/brief/:slug).
 * Accessible without login so provenance researchers can share curated cases,
 * notes, and side-by-side record comparisons with colleagues or restitution boards.
 */
import { useEffect } from "react";
import { useLoad } from "../useLoad";
import { compareUrl, COMPARE_MAX } from "./compareModel";
import { fileUrl } from "./recordModel";
import { Empty, ListHead, ListSkeleton, Problem } from "./parts";
import { PvHeader } from "./PvHeader";
import "./find.css";

const thumbUrl = (file: string) => `/api/atlas/provenance/images/${encodeURIComponent(file)}`;

interface BriefItem {
  id: string;
  title: string;
  artist: string;
  kind: string;
  kind_label: string;
  note: string;
  picture: string | null;
  place: string | null;
  first: number | null;
  last: number | null;
  added_at: string | null;
}

interface BriefAnswer {
  brief: {
    slug: string;
    name: string;
    description: string;
    author: string;
    updated_at: string | null;
    item_count: number;
  };
  items: BriefItem[];
  disclaimer?: string;
}

export function BriefPage({ slug }: { slug: string }) {
  const load = useLoad<BriefAnswer>(`prov-brief|${slug}`, async signal => {
    const res = await fetch(`/api/atlas/provenance/briefs/${encodeURIComponent(slug)}`, {
      headers: { Accept: "application/json" },
      signal,
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return (await res.json()) as BriefAnswer;
  });

  const data = load.data;
  const brief = data?.brief;
  const items = data?.items ?? [];

  useEffect(() => {
    document.title = brief ? `${brief.name} · Investigation Brief · Verso` : "Investigation Brief · Verso";
  }, [brief]);

  const exportMarkdown = () => {
    if (!brief) return;
    const lines = [
      `# ${brief.name}`,
      "",
      ...(brief.description ? [brief.description, ""] : []),
      `Compiled by: ${brief.author || "Verso researcher"}`,
      `Permalink: ${location.href}`,
      "",
      ...items.flatMap((it, idx) => [
        `## ${idx + 1}. ${it.title || it.id}`,
        `- **Record ID:** \`${it.id}\``,
        ...(it.artist ? [`- **Artist:** ${it.artist}`] : []),
        ...(it.kind_label || it.kind ? [`- **Source kind:** ${it.kind_label || it.kind}`] : []),
        ...(it.place ? [`- **Place:** ${it.place}`] : []),
        ...(it.note ? [`- **Research note:** ${it.note}`] : []),
        "",
      ]),
    ];
    const blob = new Blob([lines.join("\n")], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `verso-brief-${slug}.md`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const compareIds = items.map(i => i.id).filter(Boolean).slice(0, COMPARE_MAX);

  return (
    <div className="pv">
      <PvHeader current="none" />
      <main className="pv-main pv-page" id="pv-main">
        {load.error ? (
          <Problem what="this investigation brief" retry={load.retry} />
        ) : !brief ? (
          <ListSkeleton />
        ) : (
          <>
            <ListHead
              title={brief.name}
              line={[
                "Shared investigation brief",
                brief.author ? `Curated by ${brief.author}` : "",
                `${items.length} ${items.length === 1 ? "pinned record" : "pinned records"}`,
              ].filter(Boolean).join(" · ")}
            >
              {compareIds.length >= 2 && (
                <a className="pv-btn is-primary" href={compareUrl({ ids: compareIds, view: "fields", differ: false })}>
                  Compare {compareIds.length} records
                </a>
              )}
              <button type="button" className="pv-btn" onClick={exportMarkdown}>Export Markdown</button>
              <button type="button" className="pv-btn" onClick={() => window.print()}>Print / PDF</button>
            </ListHead>

            <div className="pv-read-page pv-brief-page">
              {brief.description && <p className="pv-brief-desc">{brief.description}</p>}
              <div className="pv-lead" role="note">
                <b>Researcher-curated working brief</b>
                <span>
                  {data.disclaimer || "This brief collects archival records assembled by a Verso user for side-by-side inspection. Citations link directly to underlying source dossiers; Verso does not adjudicate legal title."}
                </span>
              </div>

              {items.length === 0 ? (
                <Empty title="No records pinned yet" text="This brief does not contain any records yet." actions={[]} />
              ) : (
                <ol className="pv-brief-list">
                  {items.map((it, idx) => (
                    <li key={it.id} className="pv-brief-item">
                      <span className="pv-brief-num">{idx + 1}</span>
                      <div className="pv-brief-copy">
                        <div style={{ display: "flex", gap: 12, alignItems: "flex-start" }}>
                          {it.picture && (
                            <img
                              src={thumbUrl(it.picture)}
                              alt={it.title || it.id}
                              style={{ width: 56, height: 56, objectFit: "cover", borderRadius: 4, border: "1px solid var(--pv-line)", flexShrink: 0 }}
                              loading="lazy"
                            />
                          )}
                          <div style={{ minWidth: 0 }}>
                            <a className="pv-strong" href={fileUrl(it.id)}>{it.title || it.id}</a>
                            <p className="pv-meta">
                              {[it.artist, it.kind_label || it.kind, it.place, it.id].filter(Boolean).join(" · ")}
                            </p>
                          </div>
                        </div>
                        {it.note && <blockquote className="pv-brief-note">{it.note}</blockquote>}
                      </div>
                      <a className="pv-btn" href={fileUrl(it.id)}>Open dossier</a>
                    </li>
                  ))}
                </ol>
              )}
            </div>
          </>
        )}
      </main>
    </div>
  );
}
