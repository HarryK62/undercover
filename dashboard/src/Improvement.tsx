import type { Recipe, Round, RoundDetail, Version } from "./api";
import { ConfirmAction } from "./ConfirmAction";
import { gradeText, modelCost, money, percent, when } from "./format";
import { useHandler } from "./handler";
import { Empty, PageHeader, Pending, Stale } from "./Page";
import { ProposalPanel } from "./ProposalPanel";
import { ScoreChart } from "./ScoreChart";
import { badgeOf, isOpen, stageText, verdictLabels } from "./stages";
import { Badge } from "./StatusBadge";
import { useResource } from "./useResource";

export const ROUNDS_POLL_MS = 3000;
/** The scores and the recipe change once or twice a round. */
const SLOW_POLL_MS = 10_000;

function StartRound({ onStarted }: Readonly<{ onStarted: () => void }>) {
  const allowed = useHandler().can_approve_over_limit;
  return (
    <div className="panel title-row stage">
      <div>
        <h2>No round is open</h2>
        <p className="muted">
          In a round the improver proposes one change, which our rule keeps or
          rolls back.
        </p>
      </div>
      {allowed && (
        <ConfirmAction
          label="Start a round"
          title="Start a round of improvement?"
          action="Start round"
          path="/api/rounds"
          onDone={onStarted}
        >
          It spends money on models, up to the limit for each round on the
          Settings page. Nothing changes without a handler&apos;s approval.
        </ConfirmAction>
      )}
    </div>
  );
}

/** The open round: where it has got to, what it has spent and how to stop it. */
function OpenRound({
  round,
  onStopped,
}: Readonly<{ round: Round; onStopped: () => void }>) {
  const allowed = useHandler().can_approve_over_limit;
  const id = String(round.round_id);
  return (
    <div className="panel title-row stage">
      <div>
        <h2 role="status">{stageText(round)}</h2>
        <p className="muted">
          <a href={`#/improvement/${id}`}>Round {id}</a>, started by{" "}
          {round.started_by}. Spent{" "}
          <span className="mono">{modelCost(round.cost)}</span> of{" "}
          <span className="mono">{money(round.settings.round_limit)}</span>.
        </p>
        {round.verdict && (
          <p>
            Version {round.version}{" "}
            <Badge kind={round.verdict}>{verdictLabels[round.verdict]}</Badge>{" "}
            {round.why}
          </p>
        )}
      </div>
      {allowed && (
        <ConfirmAction
          label="Stop the round"
          title={`Stop round ${id}?`}
          action="Stop round"
          path={`/api/rounds/${id}/stop`}
          secondary
          onDone={onStopped}
        >
          {round.verdict === "kept"
            ? `Version ${String(round.version)} stays the current version.`
            : "The current version stays as it is, and the round can't be started again."}
        </ConfirmAction>
      )}
    </div>
  );
}

/** The proposal an open round is waiting on. */
function Waiting({
  round,
  onDecided,
}: Readonly<{ round: Round; onDecided: () => void }>) {
  const { data, error } = useResource<RoundDetail>(
    `/api/rounds/${String(round.round_id)}`,
    ROUNDS_POLL_MS,
  );
  if (data === null) {
    return (
      <div className="panel">
        <Pending error={error} />
      </div>
    );
  }
  const proposal = data.proposals.find((p) => p.decision === null);
  return (
    proposal && (
      <ProposalPanel proposal={proposal} waiting onDecided={onDecided} />
    )
  );
}

function change(
  round: Round,
  measure: "accuracy" | "grade",
  show: (value: number) => string,
): string {
  const { before, after } = round;
  if (before === null || after === null) return "";
  return `${show(before[measure])} to ${show(after[measure])}`;
}

function RoundRow({ round }: Readonly<{ round: Round }>) {
  return (
    <tr>
      <td>
        <a href={`#/improvement/${String(round.round_id)}`}>
          Round {round.round_id}
        </a>
        <div className="muted small nowrap">{when(round.started_at)}</div>
      </td>
      <td>
        {round.version === null ? (
          <span className="muted">None tried</span>
        ) : (
          <a href={`#/configuration/${String(round.version)}`}>
            Version {round.version}
          </a>
        )}
      </td>
      <td className="wide">
        {round.verdict ? (
          <Badge kind={round.verdict}>{verdictLabels[round.verdict]}</Badge>
        ) : (
          <Badge kind={badgeOf(round)}>{stageText(round)}</Badge>
        )}
        <div className="muted small">{round.why ?? round.note}</div>
      </td>
      <td className="amount">{change(round, "accuracy", percent)}</td>
      <td className="amount">{change(round, "grade", gradeText)}</td>
      <td className="amount">{modelCost(round.cost)}</td>
    </tr>
  );
}

function Rounds({ rounds }: Readonly<{ rounds: Round[] }>) {
  return (
    <div className="panel">
      <h2>Rounds</h2>
      {rounds.length === 0 ? (
        <Empty next="Start one above to improve the claim agent.">
          There are no rounds yet.
        </Empty>
      ) : (
        <table>
          <thead>
            <tr>
              <th>Round</th>
              <th>Tried</th>
              <th>Verdict</th>
              <th className="amount">Held-out accuracy</th>
              <th className="amount">Held-out grade</th>
              <th className="amount">Cost</th>
            </tr>
          </thead>
          <tbody>
            {rounds.map((r) => (
              <RoundRow key={r.round_id} round={r} />
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

function Recipes() {
  const { data, error } = useResource<Recipe[]>("/api/recipes", SLOW_POLL_MS);
  return (
    <div className="panel">
      <h2>The improver&apos;s recipe</h2>
      {data === null ? (
        <Pending error={error} />
      ) : (
        <table>
          <thead>
            <tr>
              <th>Version</th>
              <th>Reason</th>
              <th>Approved by</th>
            </tr>
          </thead>
          <tbody>
            {data.map((r) => (
              <tr key={r.version}>
                <td>
                  <a href={`#/improvement/recipes/${String(r.version)}`}>
                    Recipe {r.version}
                  </a>
                  <div className="muted small nowrap">{when(r.created_at)}</div>
                </td>
                <td className="wide">{r.reason}</td>
                <td>{r.approved_by ?? "Our team"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

function Scores() {
  const { data, error } = useResource<Version[]>(
    "/api/configuration/versions",
    SLOW_POLL_MS,
  );
  return (
    <div className="panel">
      <h2>Held-out scores by version</h2>
      {data === null ? (
        <Pending error={error} />
      ) : (
        <ScoreChart versions={data} />
      )}
    </div>
  );
}

export function Improvement() {
  const allowed = useHandler().can_approve_over_limit;
  const {
    data: rounds,
    error,
    refresh,
  } = useResource<Round[]>("/api/rounds", ROUNDS_POLL_MS);
  if (rounds === null) return <Pending error={error} />;
  const open = rounds.find(isOpen);
  const waiting = open?.stage.endsWith("_waiting") ? open : undefined;
  return (
    <section>
      <Stale error={error} />
      <PageHeader title="Improvement">
        An improver proposes better instructions for the claim agent, one change
        a round, and a handler approves each one before it is tried.
      </PageHeader>
      {!allowed && (
        <p className="notice">
          You can follow the rounds but not start one or decide on a proposal.
          It takes a handler who can sign off payouts over the limit.
        </p>
      )}
      {open ? (
        <OpenRound round={open} onStopped={refresh} />
      ) : (
        <StartRound onStarted={refresh} />
      )}
      {waiting && (
        <Waiting key={waiting.round_id} round={waiting} onDecided={refresh} />
      )}
      <Scores />
      <Rounds rounds={rounds} />
      <Recipes />
    </section>
  );
}
