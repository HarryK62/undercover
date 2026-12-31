import { useEffect, useState } from "react";
import type { Claim, ClaimHistory, Policy, Step, StepKind } from "./api";
import { day, decisionLabels, label, money, when } from "./format";
import { ContextUsed } from "./ContextUsed";
import { Amend } from "./Amend";
import { DecisionRecord } from "./DecisionRecord";
import { useHandler } from "./handler";
import { PageHeader, Pending, Stale } from "./Page";
import { Settle } from "./Settle";
import { SignOff } from "./SignOff";
import { StatusBadge } from "./StatusBadge";
import { Steps } from "./Steps";
import { useResource } from "./useResource";

export const CLAIM_POLL_MS = 2000;
/** How long after the last step another may still come, such as a save to memory. */
export const QUIET_MS = 30_000;
/** The kinds of step an agent's work can end with. */
const lastKinds = new Set<StepKind>([
  "check",
  "reply",
  "error",
  "payment",
  "memory_save",
  "refusal",
  "amended",
]);

/** Whether the page can stop polling: the claim needs no work, the agent's work
 * has got to an end, and nothing has been added for a while. */
function useFinished(claim: Claim | null, last: Step | undefined): boolean {
  // The step nothing has followed for a while, so a new one starts the wait again.
  const [quietAfter, setQuietAfter] = useState<string>();
  const ended =
    claim !== null &&
    !["waiting", "in_progress", "sent_back"].includes(claim.status) &&
    last !== undefined &&
    lastKinds.has(last.kind);
  const lastAt = last?.created_at;
  useEffect(() => {
    if (!ended || lastAt === undefined) return;
    const left = Date.parse(lastAt) + QUIET_MS - Date.now();
    const timer = setTimeout(
      () => {
        setQuietAfter(lastAt);
      },
      Math.max(0, left),
    );
    return () => {
      clearTimeout(timer);
    };
  }, [ended, lastAt]);
  return ended && quietAfter === lastAt;
}

/** The sign-off an approval is waiting for, if it is waiting for one. */
function SignOffPanel({
  claim,
  onChange,
}: Readonly<{ claim: Claim; onChange: () => void }>) {
  const { decision, payment, status } = claim;
  const held = status === "awaiting_signoff";
  const left = status === "needs_handler" && payment === null;
  if (decision?.decision !== "approve" || !(held || left)) return null;
  if (claim.evaluation_id !== null) {
    return (
      <p className="muted">
        This is a copy made for an evaluation, so nobody signs it off.
      </p>
    );
  }
  const payout = money(decision.payout);
  let why = `The agent approved ${payout} but couldn't pay it, so the claim is left for a handler.`;
  if (held) {
    // A claim that waits without needing a sign-off is one the Gateway wouldn't pay.
    why = claim.needs_sign_off
      ? `The payout of ${payout} is over the approval limit.`
      : `The Gateway refused the agent's payment of ${payout}.`;
  }
  return (
    <SignOff
      claim={claim}
      message={`${why} It is paid when a handler signs off.`}
      onAnswered={onChange}
    />
  );
}

function DecisionPanel({
  claim,
  onChange,
}: Readonly<{ claim: Claim; onChange: () => void }>) {
  const { decision, payment, to_amend: toAmend } = claim;
  const canAmend = useHandler().can_approve_over_limit && toAmend !== null;
  if (decision === null) {
    return (
      <p className="muted">
        {claim.status === "sent_back"
          ? "Sent back to the agent. If it hasn't started on it, the next dispatch will."
          : "No decision yet."}
      </p>
    );
  }
  return (
    <>
      <p className="decision">
        <strong>{decisionLabels[decision.decision]}</strong>
        {decision.decision === "approve" && (
          <span className="mono"> {money(decision.payout)}</span>
        )}
      </p>
      <p>{decision.reason}</p>
      <DecisionRecord decision={decision} />
      {payment && (
        <p className="paid">
          Paid {money(payment.amount)}
          {payment.signed_off_by &&
            `, signed off by ${payment.signed_off_by}` +
              (payment.signed_off_at
                ? ` at ${when(payment.signed_off_at)}`
                : "")}
        </p>
      )}
      <SignOffPanel claim={claim} onChange={onChange} />
      {canAmend && (
        <Amend claim={claim} toAmend={toAmend} onAnswered={onChange} />
      )}
      {decision.decision === "refer" && claim.evaluation_id === null && (
        <Settle
          claim={claim}
          referral={decision}
          canApprove={!canAmend}
          onAnswered={onChange}
        />
      )}
    </>
  );
}

/** What the agent had recorded, on a claim a handler then amended or settled. */
function AmendedDecision({ claim }: Readonly<{ claim: Claim }>) {
  if (claim.amendment === null) return null;
  const { decision, calculation, amended_by, amended_at } = claim.amendment;
  return (
    <section className="sent-back">
      <h3>
        {calculation ? "Amended" : "Settled"}:{" "}
        {decisionLabels[decision.decision]}
        {calculation && (
          <>
            , worked out as{" "}
            <span className="mono">{money(calculation.payout)}</span>
          </>
        )}
      </h3>
      <p>
        {amended_by} on {when(amended_at)}
      </p>
      <details>
        <summary>The agent&apos;s decision</summary>
        <p>{decision.reason}</p>
        <DecisionRecord decision={{ ...decision, calculation }} />
      </details>
    </section>
  );
}

/** The decisions handlers sent back, latest first, each with its note. */
function SentBackDecisions({ claim }: Readonly<{ claim: Claim }>) {
  return claim.sent_back.toReversed().map((sent) => (
    <section key={sent.sent_back_id} className="sent-back">
      <h3>
        Sent back: {decisionLabels[sent.decision.decision]}{" "}
        <span className="mono">{money(sent.decision.payout)}</span>
      </h3>
      <p>
        {sent.sent_by} on {when(sent.sent_at)}: {sent.note}
      </p>
      <details>
        <summary>The decision</summary>
        <p>{sent.decision.reason}</p>
        <DecisionRecord decision={sent.decision} />
      </details>
    </section>
  ));
}

function PolicyPanel({ policyId }: Readonly<{ policyId: string }>) {
  const { data: policy, error } = useResource<Policy>(
    `/api/policies/${policyId}`,
    null,
  );
  if (policy === null) return <Pending error={error} />;
  return (
    <dl>
      <dt>Policy</dt>
      <dd className="mono">{policy.policy_id}</dd>
      <dt>Plan</dt>
      <dd>{policy.plan_details.name}</dd>
      <dt>Add-ons</dt>
      <dd>{policy.add_ons.map(label).join(", ") || "None"}</dd>
      <dt>Bought</dt>
      <dd className="mono">{day(policy.purchased_on)}</dd>
      <dt>Trip</dt>
      <dd>
        {policy.trip.destination},{" "}
        <span className="mono">
          {day(policy.trip.departs_on)} to {day(policy.trip.returns_on)}
        </span>
      </dd>
      <dt>Trip cost</dt>
      <dd className="mono">{money(policy.trip.trip_cost)}</dd>
      <dt>Travelers</dt>
      <dd>{policy.travelers.join(", ")}</dd>
    </dl>
  );
}

function HistoryPanel({ customerId }: Readonly<{ customerId: string }>) {
  const { data: history, error } = useResource<ClaimHistory>(
    `/api/customers/${customerId}/history`,
    null,
  );
  if (history === null) return <Pending error={error} />;
  if (history.previous_claims.length === 0) {
    return <p className="muted">No earlier claims.</p>;
  }
  return (
    <ul className="history">
      {history.previous_claims.map((c) => (
        <li key={c.claim_id}>
          <span className="mono">{day(c.filed_on)}</span> {c.summary}.{" "}
          {label(c.outcome)}, {money(c.amount_paid)}.
        </li>
      ))}
    </ul>
  );
}

function ClaimDetails({ claim }: Readonly<{ claim: Claim }>) {
  return (
    <>
      <div className="panel">
        <h2>Story</h2>
        <p>{claim.story}</p>
        <p className="muted small">
          {label(claim.claim_type)} in {claim.incident_location} on{" "}
          <span className="mono">{day(claim.incident_date)}</span>, submitted{" "}
          <span className="mono">{day(claim.submitted_on)}</span>
        </p>
      </div>
      <div className="panel">
        <h2>Items claimed</h2>
        <table>
          <tbody>
            {claim.items.map((item) => (
              <tr key={item.description}>
                <td>{item.description}</td>
                <td className="muted">{label(item.category)}</td>
                <td className="amount mono">{money(item.amount)}</td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr>
              <th colSpan={2}>Total claimed</th>
              <td className="amount mono">{money(claim.amount_claimed)}</td>
            </tr>
          </tfoot>
        </table>
      </div>
      <div className="panel">
        <h2>Documents</h2>
        {claim.documents.map((doc) => (
          <div key={doc.name} className="document">
            <h3>
              {doc.name} <span className="muted small">{label(doc.type)}</span>
            </h3>
            <p>{doc.content}</p>
          </div>
        ))}
      </div>
    </>
  );
}

export function ClaimView({ claimId }: Readonly<{ claimId: string }>) {
  const claimPath = `/api/claims/${claimId}`;
  const [pollMs, setPollMs] = useState<number | null>(CLAIM_POLL_MS);
  const { data: claim, error, refresh } = useResource<Claim>(claimPath, pollMs);
  const { data: steps, error: stepsError } = useResource<Step[]>(
    `${claimPath}/steps`,
    pollMs,
  );
  const wanted = useFinished(claim, steps?.at(-1)) ? null : CLAIM_POLL_MS;
  if (wanted !== pollMs) setPollMs(wanted);

  if (claim === null) return <Pending error={error} />;

  return (
    <section>
      <Stale error={error} />
      <PageHeader
        title={
          <>
            <span className="mono">{claim.claim_id}</span> {claim.summary}
          </>
        }
        aside={<StatusBadge status={claim.status} />}
        back={
          claim.evaluation_id === null
            ? { href: "#/", label: "the queue" }
            : {
                href: `#/evaluations/${String(claim.evaluation_id)}`,
                label: `evaluation ${String(claim.evaluation_id)}`,
              }
        }
      >
        What the customer claimed, and what the agent decided and why.
      </PageHeader>
      <div className="columns">
        <div className="column">
          <ClaimDetails claim={claim} />
        </div>
        <div className="column">
          <div className="panel">
            <h2>Decision</h2>
            <DecisionPanel claim={claim} onChange={refresh} />
            <AmendedDecision claim={claim} />
            <SentBackDecisions claim={claim} />
          </div>
          <div className="panel">
            <h2>Context used</h2>
            {steps === null ? (
              <Pending error={stepsError} />
            ) : (
              <ContextUsed steps={steps} />
            )}
          </div>
          <div className="panel">
            <h2>What the agent did</h2>
            {steps === null ? (
              <Pending error={stepsError} />
            ) : (
              <Steps steps={steps} />
            )}
          </div>
          <div className="panel">
            <h2>Policy</h2>
            <PolicyPanel policyId={claim.policy_id} />
          </div>
          <div className="panel">
            <h2>Earlier claims</h2>
            <HistoryPanel customerId={claim.customer_id} />
          </div>
        </div>
      </div>
    </section>
  );
}
