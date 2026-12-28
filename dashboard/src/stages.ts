import type { Round, RoundVerdict } from "./api";

export const verdictLabels: Record<RoundVerdict, string> = {
  kept: "Kept",
  rolled_back: "Rolled back",
  stopped: "Stopped",
};

export function isOpen(round: Round): boolean {
  return round.stage !== "finished" && round.stage !== "stopped";
}

/** How far the evaluations have got, such as "2 of 3". */
function count({ progress }: Round): string {
  if (progress === null) return "";
  // Before the first has started, it is the one about to.
  const at = Math.max(progress.started, 1);
  return `, ${String(at)} of ${String(progress.planned)}`;
}

/** Where a round has got to, in words. */
export function stageText(round: Round): string {
  switch (round.stage) {
    case "first_evaluations":
      return `Evaluating the current version${count(round)}`;
    case "improving":
      return "The improver is working";
    case "change_waiting":
      return "A change is waiting for approval";
    case "evaluations":
      return `Evaluating version ${String(round.version)}${count(round)}`;
    case "recipe_waiting":
      return "A recipe is waiting for approval";
    case "finished":
      return "Finished";
    case "stopped":
      return "Stopped";
  }
}

/** The color of a round's stage: ended, waiting for a handler, or working. */
export function badgeOf(round: Round): string {
  if (!isOpen(round)) return round.stage;
  return round.stage.endsWith("_waiting") ? "awaiting_signoff" : "running";
}
