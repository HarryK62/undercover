import type { ReactNode } from "react";

/** The top of every page: what it is, what it is for, and what you can do. */
export function PageHeader({
  title,
  children,
  aside,
  back,
}: Readonly<{
  title: ReactNode;
  /** What the page is for, in a sentence or two. */
  children?: ReactNode;
  aside?: ReactNode;
  back?: { href: string; label: string };
}>) {
  return (
    <div className="page-header">
      {back && (
        <a className="back" href={back.href}>
          Back to {back.label}
        </a>
      )}
      <div className="title-row">
        <h1>{title}</h1>
        {aside}
      </div>
      {children && <p className="muted">{children}</p>}
    </div>
  );
}

/** What a page or a panel shows until its data comes, or if it can't. */
export function Pending({ error }: Readonly<{ error: string | null }>) {
  if (error === null) return <p className="muted">Loading…</p>;
  return (
    <p className="error" role="alert">
      {error}
    </p>
  );
}

/** What a page or a panel says when there is nothing to show yet. */
export function Empty({ children }: Readonly<{ children: ReactNode }>) {
  return <p className="muted empty">{children}</p>;
}
