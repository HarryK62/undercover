import type { Confirmation } from "./api";
import { money } from "./format";

/** What the button that goes ahead says. */
export function actionOf(asked: Confirmation): string {
  if (asked.decision === "decline") return "Decline the claim";
  return asked.was === undefined && asked.decision === undefined
    ? "Sign off and pay"
    : "Approve and pay";
}

export function questionOf(asked: Confirmation): string {
  return asked.decision === "decline"
    ? `Decline ${asked.claim_id}?`
    : `${actionOf(asked)} ${money(asked.amount)}?`;
}
