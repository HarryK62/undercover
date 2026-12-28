import type { Dispatch, DispatchSummary } from "./api";
import {
  claimsAtOnce,
  duration,
  modelCost,
  modelName,
  money,
  runLabels,
  secondsBetween,
  when,
} from "./format";
import { StartRun } from "./StartRun";
import { StatusBadge } from "./StatusBadge";
import { useResource } from "./useResource";

function ClaimLink({ id }: Readonly<{ id: string }>) {
  return (
    <a className="mono" href={`#/claims/${id}`}>
      {id}
    </a>
  );
}

function ClaimLinks({
  title,
  ids,
}: Readonly<{ title: string; ids: string[] }>) {
  if (ids.length === 0) return null;
  return (
    <>
      <dt>{title}</dt>
      <dd className="links">
        {ids.map((id) => (
          <ClaimLink key={id} id={id} />
        ))}
      </dd>
    </>
  );
}

function Summary({ summary }: Readonly<{ summary: DispatchSummary }>) {
  const { approved, declined, referred, held } = summary;
  return (
    <div className="summary">
      <p>
        {approved} approved, {declined} declined and {referred} referred.
      </p>
      <dl>
        {held.length > 0 && (
          <>
            <dt>Waiting for sign-off</dt>
            <dd className="links">
              {held.map((h) => (
                <span key={h.claim_id}>
                  <ClaimLink id={h.claim_id} />{" "}
                  <span className="mono">{money(h.payout)}</span>
                </span>
              ))}
            </dd>
          </>
        )}
        <ClaimLinks title="Left for a handler" ids={summary.left_for_handler} />
        <ClaimLinks title="Still in progress" ids={summary.in_progress} />
        <ClaimLinks title="Still waiting" ids={summary.waiting} />
      </dl>
    </div>
  );
}

function DispatchDetails({ dispatch }: Readonly<{ dispatch: Dispatch }>) {
  const { claims, finished_at: finished } = dispatch;
  return (
    <>
      <p className="muted small">
        {runLabels[dispatch.status]}. Started {when(dispatch.started_at)},{" "}
        {claimsAtOnce(dispatch.agents)}, {modelName(dispatch)}. Model cost{" "}
        <span className="mono">{modelCost(dispatch.cost)}</span>
        {finished && (
          <>
            , time{" "}
            <span className="mono">
              {duration(secondsBetween(dispatch.started_at, finished))}
            </span>
          </>
        )}
        .
      </p>
      {dispatch.summary && <Summary summary={dispatch.summary} />}
      {claims.length === 0 ? (
        <p className="muted">There were no claims to work.</p>
      ) : (
        <ul className="dispatch-claims" aria-label="The dispatch's claims">
          {claims.map((c) => (
            <li key={c.claim_id}>
              <ClaimLink id={c.claim_id} /> <StatusBadge status={c.status} />
              <span className="mono small muted">
                {modelCost(c.cost)}, {duration(c.seconds)}
              </span>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

/** The latest dispatch: its claims, where each stands, and its summary. */
export function RunPanel({ pollMs }: Readonly<{ pollMs: number }>) {
  const { data: dispatch, refresh } = useResource<Dispatch | null>(
    "/api/dispatches/latest",
    pollMs,
  );
  const running = dispatch?.status === "running";
  return (
    <div className="panel">
      <div className="title-row">
        <h2>{running ? "Current dispatch" : "Last dispatch"}</h2>
        <StartRun
          key={dispatch?.run_id}
          path="/api/dispatches"
          body={{}}
          label="Start a dispatch"
          running={running}
          onStarted={refresh}
        />
      </div>
      {dispatch ? (
        <DispatchDetails dispatch={dispatch} />
      ) : (
        <p className="muted">The agent hasn&apos;t worked the queue yet.</p>
      )}
    </div>
  );
}
