import type { Proposal } from "./api";
import { SetupChange } from "./Configuration";
import { ConfirmAction } from "./ConfirmAction";
import { Diff } from "./Diff";
import { when } from "./format";
import { useHandler } from "./handler";
import { Badge } from "./StatusBadge";

const TITLES = {
  change: "A change to the claim agent",
  recipe: "A new recipe for the improver",
};

function Decision({ proposal }: Readonly<{ proposal: Proposal }>) {
  if (proposal.decision === null || proposal.decided_at === null) {
    return <p className="muted">Not decided.</p>;
  }
  const word = proposal.decision === "approved" ? "Approved" : "Rejected";
  return (
    <p>
      <Badge kind={proposal.decision}>{word}</Badge> by {proposal.decided_by} on{" "}
      {when(proposal.decided_at)}
      {proposal.decision_reason && `: ${proposal.decision_reason}`}
    </p>
  );
}

function Decide({
  proposal,
  onDecided,
}: Readonly<{ proposal: Proposal; onDecided: () => void }>) {
  const path = `/api/proposals/${String(proposal.proposal_id)}`;
  const change = proposal.kind === "change";
  return (
    <div className="actions">
      <ConfirmAction
        label="Reject"
        title="Reject this proposal?"
        action="Reject proposal"
        path={`${path}/reject`}
        ask="Reason for the improver"
        secondary
        onDone={onDecided}
      >
        The improver reads your reason and may propose again.
      </ConfirmAction>
      <ConfirmAction
        label="Approve"
        title="Approve this proposal?"
        action={change ? "Approve and evaluate" : "Approve recipe"}
        path={`${path}/approve`}
        onDone={onDecided}
      >
        {change
          ? "It is saved as a new version and evaluated three times. It only becomes the current version if our rule keeps it."
          : "It is saved as the recipe the next round follows."}
      </ConfirmAction>
    </div>
  );
}

/** One proposal: why, what it changes, and the decision or the buttons for it. */
export function ProposalPanel({
  proposal,
  waiting = false,
  onDecided,
}: Readonly<{
  proposal: Proposal;
  waiting?: boolean;
  onDecided: () => void;
}>) {
  const allowed = useHandler().can_approve_over_limit;
  const base = proposal.kind === "change" ? "version" : "recipe";
  return (
    <div className="panel">
      <h2>{TITLES[proposal.kind]}</h2>
      <p>{proposal.reason}</p>
      {proposal.after && (
        <SetupChange before={proposal.before} after={proposal.after} />
      )}
      <h3 className="diff-title">
        What it changes in {base} {proposal.based_on}
      </h3>
      <Diff lines={proposal.lines} />
      {waiting && allowed && (
        <Decide proposal={proposal} onDecided={onDecided} />
      )}
      {!waiting && <Decision proposal={proposal} />}
    </div>
  );
}
