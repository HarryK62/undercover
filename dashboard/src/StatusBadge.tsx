import type { ReactNode } from "react";
import type { RunStatus, Status } from "./api";
import { runLabels, statusLabels } from "./format";

/** A status in a word, with its color. */
export function Badge({
  kind,
  children,
}: Readonly<{ kind: string; children: ReactNode }>) {
  return <span className={`badge badge-${kind}`}>{children}</span>;
}

export function StatusBadge({ status }: Readonly<{ status: Status }>) {
  return <Badge kind={status}>{statusLabels[status]}</Badge>;
}

export function RunBadge({ status }: Readonly<{ status: RunStatus }>) {
  return <Badge kind={status}>{runLabels[status]}</Badge>;
}
