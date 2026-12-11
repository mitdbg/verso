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

interface BriefItem {
  record_id: string;
  title: string;
  artist: string;
  kind: string;
  note: string;
  added_at: string | null;
}

interface BriefAnswer {
  id: string;
  name: string;
  description: string;
  share_slug: string;
  author_name: string;
  updated_at: string | null;
  items: BriefItem[];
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
  useEffect(() => {
    document.title = data ? `${data.name} · Investigation Brief · Verso` : "Investigation Brief · Verso";
  }, [data]);

  const exportMarkdown = () => {
    if (!data) return;
    const lines = [
      `# ${data.name}`,
      "",
      ...(data.description ? [data.description, ""] : []),
      `Compiled by: ${data.author_name || "Verso researcher"}`,
      `Permalink: ${location.href}`,
      "",
      ...data.items.flatMap((it, idx) => [
        `## ${idx + 1}. ${it.title || it.record_id}`,
        `- **Record ID:** \`${it.record_id}\``,
        ...(it.artist ? [`- **Artist:** ${it.artist}`] : []),
        ...(it.kind ? [`- **Source kind:** ${it.kind}`] : []),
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

  const compareIds = (data?.items ?? []).map(i => i.record_id).slice(0, COMPARE_MAX);

  return (
    <div className="pv">
      <PvHeader current="none" />
      <main className="pv-main pv-page" id="pv-main">
        {load.error ? (
          <Problem what="this investigation brief" retry={load.retry} />
        ) : !data ? (
          <ListSkeleton />
        ) : (
          <>
            <ListHead
              title={data.name}
              line={[
                "Shared investigation brief",
                data.author_name ? `Curated by ${data.author_name}` : "",
                `${data.items.length} ${data.items.length === 1 ? "pinned record" : "pinned records"}`,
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
              {data.description && <p className="pv-brief-desc">{data.description}</p>}
              <div className="pv-lead" role="note">
                <b>Researcher-curated working brief</b>
                <span>
                  This brief collects archival records assembled by a Verso user for side-by-side inspection.
                  Citations link directly to underlying source dossiers; Verso does not adjudicate legal title.
                </span>
              </div>

              {data.items.length === 0 ? (
                <Empty title="No records pinned yet" text="This brief does not contain any records yet." actions={[]} />
              ) : (
                <ol className="pv-brief-list">
                  {data.items.map((it, idx) => (
                    <li key={it.record_id} className="pv-brief-item">
                      <span className="pv-brief-num">{idx + 1}</span>
                      <div className="pv-brief-copy">
                        <a className="pv-strong" href={fileUrl(it.record_id)}>{it.title || it.record_id}</a>
                        <p className="pv-meta">
                          {[it.artist, it.kind, it.record_id].filter(Boolean).join(" · ")}
                        </p>
                        {it.note && <blockquote className="pv-brief-note">{it.note}</blockquote>}
                      </div>
                      <a className="pv-btn" href={fileUrl(it.record_id)}>Open dossier</a>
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
