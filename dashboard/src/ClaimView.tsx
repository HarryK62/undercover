import { useState } from "react";
import type { Claim, ClaimHistory, Policy, Step } from "./api";
import { day, decisionLabels, label, money, when } from "./format";
import { PageHeader, Pending, Stale } from "./Page";
import { SignOff } from "./SignOff";
import { StatusBadge } from "./StatusBadge";
import { Steps } from "./Steps";
import { useResource } from "./useResource";

export const CLAIM_POLL_MS = 2000;
// A signed-off claim is paid within seconds, so the page looks more often.
export const PAYING_POLL_MS = 500;

function pollEvery(finished: boolean, paying: boolean): number | null {
  if (finished) return null;
  return paying ? PAYING_POLL_MS : CLAIM_POLL_MS;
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
  return (
    <SignOff
      claim={claim}
      message={
        held
          ? `The payout of ${payout} is over the approval limit. It is paid when a handler signs off.`
          : `The agent approved ${payout} but couldn't pay it, so the claim is left for a handler. It is paid when a handler signs off.`
      }
      onSignedOff={onChange}
    />
  );
}

function DecisionPanel({
  claim,
  onChange,
}: Readonly<{ claim: Claim; onChange: () => void }>) {
  const { decision, payment, sign_off: signOff } = claim;
  if (decision === null) {
    return <p className="muted">No decision yet.</p>;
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
      <p className="muted small">Policy section: {decision.policy_section}</p>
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
      {signOff && payment === null && (
        <p className="signed-off">
          Signed off by {signOff.handler_id} at {when(signOff.signed_off_at)}.
          The agent is paying it.
        </p>
      )}
      <SignOffPanel claim={claim} onChange={onChange} />
    </>
  );
}

function ReadPanel({ steps }: Readonly<{ steps: Step[] }>) {
  const reads = steps.filter((s) => s.kind === "read");
  if (reads.length === 0) {
    return <p className="muted">The agent hasn't looked anything up yet.</p>;
  }
  return (
    <ul className="reads">
      {reads.map((s) => (
        <li key={s.step_id}>{s.content}</li>
      ))}
    </ul>
  );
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
  // Once the agent has replied, or the check has flagged the claim, and the claim
  // has left the queue, nothing changes without a handler, so polling stops.
  const [finished, setFinished] = useState(false);
  const [paying, setPaying] = useState(false);
  const pollMs = pollEvery(finished, paying);
  const { data: claim, error, refresh } = useResource<Claim>(claimPath, pollMs);
  const { data: steps, error: stepsError } = useResource<Step[]>(
    `${claimPath}/steps`,
    pollMs,
  );
  const nowFinished =
    claim !== null &&
    !["waiting", "in_progress"].includes(claim.status) &&
    ["check", "reply", "error", "payment"].includes(steps?.at(-1)?.kind ?? "");
  if (nowFinished !== finished) setFinished(nowFinished);
  const nowPaying = claim?.sign_off != null && claim.payment === null;
  if (nowPaying !== paying) setPaying(nowPaying);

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
          </div>
          <div className="panel">
            <h2>What the agent read</h2>
            {steps === null ? (
              <Pending error={stepsError} />
            ) : (
              <ReadPanel steps={steps} />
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
