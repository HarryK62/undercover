import type {
  ClaimSet,
  DecisionKind,
  EvaluationSummary,
  Run,
  RunStatus,
  Setup,
  Status,
  VersionState,
} from "./api";

const dollars = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
});

export function money(amount: number): string {
  return dollars.format(amount);
}

export const statusLabels: Record<Status, string> = {
  waiting: "Waiting",
  in_progress: "In progress",
  awaiting_signoff: "Waiting for sign-off",
  sent_back: "Sent back",
  decided: "Decided",
  needs_handler: "Left for a handler",
};

export const runLabels: Record<RunStatus, string> = {
  running: "Running",
  finished: "Finished",
  stopped: "Stopped",
};

export const versionLabels: Record<VersionState, string> = {
  under_test: "Under test",
  kept: "Kept",
  rolled_back: "Rolled back",
  stopped: "Stopped",
};

export const decisionLabels: Record<DecisionKind, string> = {
  approve: "Approved",
  decline: "Declined",
  refer: "Referred",
};

export const setLabels: Record<ClaimSet, string> = {
  evaluation: "Evaluation set",
  held_out: "Held-out set",
};

const smallDollars = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  minimumFractionDigits: 4,
});

/** What a model costs, which is a fraction of a cent for a claim. */
export function modelCost(amount: number): string {
  return smallDollars.format(amount);
}

/** A length of time, such as 9.4 s or 2 min 5 s. */
export function duration(seconds: number): string {
  if (seconds < 60) return `${seconds.toFixed(1)} s`;
  const whole = Math.round(seconds);
  return `${String(Math.floor(whole / 60))} min ${String(whole % 60)} s`;
}

export function secondsBetween(from: string, to: string): number {
  return (new Date(to).getTime() - new Date(from).getTime()) / 1000;
}

const times = new Intl.DateTimeFormat("en-US", {
  dateStyle: "medium",
  timeStyle: "short",
  timeZone: "UTC",
});

export function when(iso: string): string {
  return `${times.format(new Date(iso))} UTC`;
}

const days = new Intl.DateTimeFormat("en-US", {
  dateStyle: "medium",
  timeZone: "UTC",
});

/** A date with no time, such as Jun 24, 2026. */
export function day(iso: string): string {
  return days.format(new Date(iso));
}

export function label(code: string): string {
  const words = code.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export function claimsAtOnce(agents: number): string {
  return agents === 1 ? "1 claim at a time" : `${String(agents)} at once`;
}

/** A model with its reasoning effort, unless that is the model's own. */
export function modelName(run: Setup): string {
  return run.reasoning_effort === "default"
    ? run.model
    : `${run.model}, ${run.reasoning_effort} reasoning`;
}

export function setName(evaluation: EvaluationSummary): string {
  const set = setLabels[evaluation.claim_set];
  return evaluation.tiny ? `${set}, tiny` : set;
}

export function percent(share: number): string {
  return `${String(Math.round(share * 100))}%`;
}

/** How long a run took. A stopped one's end is only when we found out. */
export function runTime(run: Run): string {
  return run.status === "finished" && run.finished_at
    ? duration(secondsBetween(run.started_at, run.finished_at))
    : "";
}

/** The judge's average grade, out of 3. */
export function gradeText(grade: number | null): string {
  return grade === null ? "Not graded" : grade.toFixed(2);
}
