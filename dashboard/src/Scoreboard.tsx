import { useState } from "react";
import type { ClaimSet, EvaluationSummary } from "./api";
import {
  duration,
  gradeText,
  modelCost,
  modelName,
  money,
  percent,
  runTime,
  setLabels,
  setName,
  when,
} from "./format";
import { Empty, PageHeader, Pending, Stale } from "./Page";
import { StartRun } from "./StartRun";
import { RunBadge } from "./StatusBadge";
import { useResource } from "./useResource";

export const SCOREBOARD_POLL_MS = 3000;

function StartEvaluation({
  running,
  onStarted,
}: Readonly<{ running: boolean; onStarted: () => void }>) {
  const [claimSet, setClaimSet] = useState<ClaimSet>("evaluation");
  const [tiny, setTiny] = useState(false);
  return (
    <div className="start-evaluation">
      <label>
        Set{" "}
        <select
          value={claimSet}
          onChange={(event) => {
            setClaimSet(event.target.value as ClaimSet);
          }}
        >
          <option value="evaluation">{setLabels.evaluation}</option>
          <option value="held_out">{setLabels.held_out}</option>
        </select>
      </label>
      <label>
        Claims{" "}
        <select
          value={tiny ? "tiny" : "all"}
          onChange={(event) => {
            setTiny(event.target.value === "tiny");
          }}
        >
          <option value="all">All 25</option>
          <option value="tiny">The 5 tiny ones</option>
        </select>
      </label>
      <StartRun
        path="/api/evaluations"
        body={{ claim_set: claimSet, tiny }}
        label="Start an evaluation"
        running={running}
        onStarted={onStarted}
      />
    </div>
  );
}

function Row({ evaluation }: Readonly<{ evaluation: EvaluationSummary }>) {
  const { run_id: id, scores } = evaluation;
  return (
    <tr>
      <td>
        <a href={`#/evaluations/${String(id)}`}>Evaluation {id}</a>
        <div className="muted small nowrap">{when(evaluation.started_at)}</div>
      </td>
      <td>
        {setName(evaluation)}
        <div className="muted small">
          Version {evaluation.version}, {evaluation.agents} at once
          <br />
          {modelName(evaluation)}
        </div>
      </td>
      <td>
        <RunBadge status={evaluation.status} />
      </td>
      <td className="amount">{scores && percent(scores.decision_accuracy)}</td>
      <td className="amount">{scores && percent(scores.accuracy)}</td>
      <td className="amount">{scores && money(scores.cost_of_mistakes)}</td>
      <td className="amount">{scores && percent(scores.straight_through)}</td>
      <td className="amount">{scores && gradeText(scores.grade)}</td>
      <td className="amount">{scores && modelCost(scores.cost_per_claim)}</td>
      <td className="amount">
        {scores && duration(scores.seconds_per_claim)}
        {scores && (
          <div className="muted small">
            model {duration(scores.model_seconds_per_claim)}
          </div>
        )}
      </td>
      <td className="amount">{runTime(evaluation)}</td>
    </tr>
  );
}

export function Scoreboard() {
  const {
    data: evaluations,
    error,
    refresh,
  } = useResource<EvaluationSummary[]>("/api/evaluations", SCOREBOARD_POLL_MS);

  if (evaluations === null) {
    return <Pending error={error} />;
  }

  return (
    <section>
      <Stale error={error} />
      <PageHeader title="Scoreboard">
        How often the agent agrees with our handlers. An evaluation works copies
        of the claims, so the queue stays as it is.
      </PageHeader>
      <div className="panel">
        <StartEvaluation
          key={evaluations[0]?.run_id}
          running={evaluations.some((e) => e.status === "running")}
          onStarted={refresh}
        />
      </div>
      <div className="panel">
        {evaluations.length === 0 ? (
          <Empty next="Start one above to see how the agent does.">
            There are no evaluations yet.
          </Empty>
        ) : (
          <table>
            <thead>
              <tr>
                <th>Evaluation</th>
                <th>Set</th>
                <th>Status</th>
                <th className="amount">Decision accuracy</th>
                <th className="amount">Accuracy</th>
                <th className="amount">Cost of mistakes</th>
                <th className="amount">Straight through</th>
                <th className="amount">Grade, 0 to 3</th>
                <th className="amount">Model cost per claim</th>
                <th className="amount">Time per claim</th>
                <th className="amount">Run time</th>
              </tr>
            </thead>
            <tbody>
              {evaluations.map((e) => (
                <Row key={e.run_id} evaluation={e} />
              ))}
            </tbody>
          </table>
        )}
      </div>
    </section>
  );
}
