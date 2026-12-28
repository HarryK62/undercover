import type { DecisionKind, Evaluation, EvaluationClaim, Scores } from "./api";
import {
  claimsAtOnce,
  decisionLabels,
  duration,
  modelCost,
  modelName,
  money,
  percent,
  runLabels,
  runTime,
  setName,
  statusLabels,
  when,
} from "./format";
import { PageHeader, Pending } from "./Page";
import { SCOREBOARD_POLL_MS } from "./Scoreboard";
import { useResource } from "./useResource";

function Measures({
  scores,
  time,
}: Readonly<{ scores: Scores; time: string }>) {
  return (
    <dl className="panel" aria-label="Measures">
      <dt>Decision accuracy</dt>
      <dd className="mono">{percent(scores.decision_accuracy)}</dd>
      <dt>Accuracy, payout within a dollar</dt>
      <dd className="mono">{percent(scores.accuracy)}</dd>
      <dt>Cost of mistakes</dt>
      <dd className="mono">{money(scores.cost_of_mistakes)}</dd>
      <dt>Straight-through rate</dt>
      <dd className="mono">{percent(scores.straight_through)}</dd>
      <dt>Model cost per claim</dt>
      <dd className="mono">{modelCost(scores.cost_per_claim)}</dd>
      <dt>Time per claim</dt>
      <dd className="mono">{duration(scores.seconds_per_claim)}</dd>
      <dt>Model&apos;s time per claim</dt>
      <dd className="mono">{duration(scores.model_seconds_per_claim)}</dd>
      {time && (
        <>
          <dt>Time for the run</dt>
          <dd className="mono">{time}</dd>
        </>
      )}
    </dl>
  );
}

function Answer({
  decision,
  payout,
}: Readonly<{ decision: DecisionKind; payout: number }>) {
  return (
    <>
      {decisionLabels[decision]}
      {decision === "approve" && <span className="mono"> {money(payout)}</span>}
    </>
  );
}

function result(claim: EvaluationClaim): string {
  if (claim.right === null) return "Not decided yet";
  if (claim.right) return "Right";
  const cost = money(claim.mistake_cost ?? 0);
  return claim.decision === claim.handler_decision
    ? `Miss: payout ${cost} out`
    : `Miss: wrong decision, costs ${cost}`;
}

function ClaimRow({ claim }: Readonly<{ claim: EvaluationClaim }>) {
  return (
    <tr className={claim.right === false ? "miss" : undefined}>
      <td>
        <a className="mono" href={`#/claims/${claim.claim_id}`}>
          {claim.copy_of}
        </a>
        <div className="muted small">{claim.summary}</div>
      </td>
      <td>
        <Answer
          decision={claim.handler_decision}
          payout={claim.handler_payout}
        />
      </td>
      <td>
        {claim.decision ? (
          <Answer decision={claim.decision} payout={claim.payout ?? 0} />
        ) : (
          <span className="muted">
            {statusLabels[claim.status]}
            {claim.right !== null && ", counted as referred"}
          </span>
        )}
        <div className="muted small">{claim.reason}</div>
      </td>
      <td className="result">{result(claim)}</td>
      <td className="amount">{modelCost(claim.cost)}</td>
      <td className="amount">{duration(claim.seconds)}</td>
    </tr>
  );
}

export function EvaluationView({ runId }: Readonly<{ runId: string }>) {
  const { data: evaluation, error } = useResource<Evaluation>(
    `/api/evaluations/${runId}`,
    SCOREBOARD_POLL_MS,
  );
  if (evaluation === null) {
    return <Pending error={error} />;
  }
  const { claims, scores } = evaluation;
  const misses = claims.filter((c) => c.right === false).length;
  return (
    <section>
      <PageHeader
        title={`Evaluation ${String(evaluation.run_id)}`}
        back={{ href: "#/scoreboard", label: "the scoreboard" }}
      >
        {runLabels[evaluation.status]}. {setName(evaluation)},{" "}
        {claimsAtOnce(evaluation.agents)}, version {evaluation.version},{" "}
        {modelName(evaluation)}. Started {when(evaluation.started_at)}.
      </PageHeader>
      {scores && <Measures scores={scores} time={runTime(evaluation)} />}
      <div className="panel">
        <h2>
          {misses === 1 ? "1 miss" : `${String(misses)} misses`} in{" "}
          {claims.length} claims
        </h2>
        <table>
          <thead>
            <tr>
              <th>Claim</th>
              <th>Handler</th>
              <th>Agent</th>
              <th>Result</th>
              <th className="amount">Model cost</th>
              <th className="amount">Time</th>
            </tr>
          </thead>
          <tbody>
            {claims.map((c) => (
              <ClaimRow key={c.claim_id} claim={c} />
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
