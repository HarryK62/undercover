import type { DecisionKind, Evaluation, EvaluationClaim, Scores } from "./api";
import {
  claimsAtOnce,
  decisionLabels,
  duration,
  gradeText,
  modelCost,
  modelName,
  money,
  percent,
  runTime,
  setName,
  statusLabels,
  when,
} from "./format";
import { PageHeader, Pending, Stale } from "./Page";
import { SCOREBOARD_POLL_MS } from "./Scoreboard";
import { RunBadge } from "./StatusBadge";
import { useResource } from "./useResource";

function Measures({
  scores,
  evaluation,
}: Readonly<{ scores: Scores; evaluation: Evaluation }>) {
  const time = runTime(evaluation);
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
      <dt>Judge&apos;s average grade, 0 to 3</dt>
      <dd className="mono">
        {gradeText(scores.grade)}
        {scores.graded > 0 && scores.graded < evaluation.claim_count && (
          <span className="muted">
            {" "}
            ({scores.graded} of {evaluation.claim_count} claims graded)
          </span>
        )}
      </dd>
      <dt>Judge&apos;s cost</dt>
      <dd className="mono">{modelCost(evaluation.judge_cost)}</dd>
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

/** The judge's grade, and whether the agent gave the handler's grounds and section. */
function GradeCell({
  claim,
  finished,
}: Readonly<{ claim: EvaluationClaim; finished: boolean }>) {
  const { grade } = claim;
  if (grade === null) {
    return <span className="muted">{finished && "Not graded"}</span>;
  }
  const yes = (likely: number) => (likely >= 0.5 ? "yes" : "no");
  return (
    <>
      <strong>{grade.letter}</strong>{" "}
      <span className="mono">{grade.score.toFixed(2)}</span>
      <div className="muted small">
        Same grounds: {yes(grade.same_grounds)}
        <br />
        Same section: {yes(grade.same_section)}
      </div>
    </>
  );
}

function ClaimRow({
  claim,
  finished,
}: Readonly<{ claim: EvaluationClaim; finished: boolean }>) {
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
      <td className="grade">
        <GradeCell claim={claim} finished={finished} />
      </td>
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
      <Stale error={error} />
      <PageHeader
        title={`Evaluation ${String(evaluation.run_id)}`}
        aside={<RunBadge status={evaluation.status} />}
        back={{ href: "#/scoreboard", label: "the scoreboard" }}
      >
        {setName(evaluation)}, {claimsAtOnce(evaluation.agents)}, version{" "}
        {evaluation.version}, {modelName(evaluation)}. Started{" "}
        {when(evaluation.started_at)}.
      </PageHeader>
      {evaluation.stop_reason && <p>{evaluation.stop_reason}</p>}
      {scores && <Measures scores={scores} evaluation={evaluation} />}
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
              <th>Explanation</th>
              <th className="amount">Model cost</th>
              <th className="amount">Time</th>
            </tr>
          </thead>
          <tbody>
            {claims.map((c) => (
              <ClaimRow
                key={c.claim_id}
                claim={c}
                finished={evaluation.status === "finished"}
              />
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
