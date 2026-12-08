/** Shared page-layout primitives used by Verso's map/detail views. */
import type { ReactNode } from "react";
import { Pager, Rows, type RowData } from "./lists";
import { Skeleton } from "./ui";

export function PlaceLayout({ updating, heading, alt, sum, filterBar, groupsTitle, groups, groupsNote, near, nearFirst, children }: {
  updating?: boolean; heading: ReactNode; alt?: ReactNode; sum: ReactNode; filterBar: ReactNode; groupsTitle: string; groups: ReactNode; groupsNote?: ReactNode;
  near: { title: string; items: ReactNode }[];
  nearFirst?: boolean; children?: ReactNode;
}) {
  const others = near.map(n => <section key={n.title} aria-label={n.title}>
    <h2 className="at-h3">{n.title}</h2>
    <ul className="at-near">{n.items}</ul>
  </section>);
  return <article className={`at-view at-place2${updating ? " is-updating" : ""}`}>
    <header className="at-place2-head">
      <h1 className="at-title" tabIndex={-1}>{heading}</h1>
      {alt ? <p className="at-place2-alt">{alt}</p> : null}
      <p className="at-place2-sum">{sum}</p>
    </header>
    <div className="at-place2-filter">{filterBar}</div>
    {nearFirst && others}
    <section aria-label={groupsTitle}>
      <h2 className="at-h3">{groupsTitle}</h2>
      <ul className="at-groups">{groups}</ul>
      {groupsNote && <p className="at-place2-note">{groupsNote}</p>}
    </section>
    {!nearFirst && others}
    {children}
  </article>;
}

export function InViewList({ title = "Places in view", count, line, scope, empty, rows, onOpen, offset, total, onOffset, table, tools }: {
  title?: string; count: number | null; line: ReactNode; scope?: ReactNode; empty: string; rows: RowData[] | null; onOpen: (row: RowData) => void;
  offset: number; total: number; onOffset: (next: number) => void; table: () => (string | number | null | undefined)[][]; tools?: ReactNode;
}) {
  return <div className="at-view at-places2">
    <header className="at-list-head">
      <h1 className="at-list-title" tabIndex={-1}>{title}{count !== null ? <span className="at-muted"> · {count.toLocaleString()}</span> : null}</h1>
      <p className="at-muted">{line}{scope}</p>
      {tools}
    </header>
    {!rows ? <Skeleton rows={6} label="Loading places" /> : rows.length === 0
      ? <div className="at-empty"><p>{empty}</p></div>
      : <><Rows rows={rows} onOpen={onOpen} label="Places" ordered />
        <Pager offset={offset} shown={rows.length} total={total} label="Places" onOffset={onOffset} table={table} tableNote="Copies the whole ranking, tab-separated" /></>}
  </div>;
}

export function StartView({ tasks, holds, browse, version }: { tasks: ReactNode; holds: ReactNode; browse: ReactNode; version: string }) {
  return <div className="at-view at-start">
    <h1 className="at-start-title" tabIndex={-1}>What are you looking for?</h1>
    <ul className="at-start-tasks">{tasks}</ul>
    <p className="at-start-holds">{holds}</p>
    <nav className="at-start-browse" aria-label="Browse">
      <span className="at-muted">Browse</span>
      {browse}
    </nav>
    <p className="at-start-version">Graph version {version}</p>
  </div>;
}

export function Task({ icon, title, text, children }: { icon: ReactNode; title: string; text: string; children: ReactNode }) {
  return <li className="at-start-task">
    <span className="at-start-icon">{icon}</span>
    <div>
      <h2>{title}</h2>
      <p>{text}</p>
      <div className="at-start-exs">{children}</div>
    </div>
  </li>;
}
