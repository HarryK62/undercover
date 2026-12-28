import type { Averages, RoundDetail } from "./api";
import { duration, gradeText, modelCost, money, percent, when } from "./format";
import { PageHeader, Pending, Stale } from "./Page";
import { ProposalPanel } from "./ProposalPanel";
import { FIELDS, inWords, NAMES } from "./settingFields";
import { badgeOf, isOpen, stageText, verdictLabels } from "./stages";
import { Badge } from "./StatusBadge";
import { useResource } from "./useResource";

const ROUND_POLL_MS = 3000;

const MEASURES: [string, (scores: Averages) => string][] = [
  ["Accuracy", (s) => percent(s.accuracy)],
  ["Judge's grade, 0 to 3", (s) => gradeText(s.grade)],
  ["Cost per claim", (s) => modelCost(s.cost_per_claim)],
  ["Model's time per claim", (s) => duration(s.model_seconds_per_claim)],
  ["Whole time per claim", (s) => duration(s.seconds_per_claim)],
  ["Decision accuracy", (s) => percent(s.decision_accuracy)],
  ["Cost of mistakes", (s) => money(s.cost_of_mistakes)],
  ["Straight through", (s) => percent(s.straight_through)],
];

/** The held-out scores that decided a round. Our rule compares the first four. */
function BeforeAndAfter({ round }: Readonly<{ round: RoundDetail }>) {
  const { before, after } = round;
  if (before === null || after === null) return null;
  return (
    <div className="panel">
      <h2>Held-out scores</h2>
      <p className="muted">
        Averages of two evaluations of each version. Our rule compares the first
        four.
      </p>
      <table>
        <thead>
          <tr>
            <th>Measure</th>
            <th className="amount">Version {round.base_version}</th>
            <th className="amount">Version {round.version}</th>
          </tr>
        </thead>
        <tbody>
          {MEASURES.map(([name, show]) => (
            <tr key={name}>
              <td>{name}</td>
              <td className="amount">{show(before)}</td>
              <td className="amount">{show(after)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Facts({ round }: Readonly<{ round: RoundDetail }>) {
  return (
    <div className="panel">
      <h2>Summary</h2>
      <dl>
        {round.verdict && (
          <>
            <dt>Verdict</dt>
            <dd>
              Version {round.version}{" "}
              <Badge kind={round.verdict}>{verdictLabels[round.verdict]}</Badge>{" "}
              {round.why}
            </dd>
          </>
        )}
        {round.note && (
          <>
            <dt>Note</dt>
            <dd>{round.note}</dd>
          </>
        )}
        <dt>Started</dt>
        <dd>
          By {round.started_by} on {when(round.started_at)}
        </dd>
        {round.finished_at && (
          <>
            <dt>Ended</dt>
            <dd>{when(round.finished_at)}</dd>
          </>
        )}
        <dt>Improved from</dt>
        <dd>
          <a href={`#/configuration/${String(round.base_version)}`}>
            Version {round.base_version}
          </a>
        </dd>
        <dt>Recipe followed</dt>
        <dd>
          <a href={`#/improvement/recipes/${String(round.recipe_version)}`}>
            Recipe {round.recipe_version}
          </a>
        </dd>
        <dt>Cost</dt>
        <dd>
          <span className="mono">{modelCost(round.cost)}</span> of{" "}
          <span className="mono">{money(round.settings.round_limit)}</span>
        </dd>
      </dl>
    </div>
  );
}

function RoundSettings({ round }: Readonly<{ round: RoundDetail }>) {
  return (
    <div className="panel">
      <h2>Settings it works to</h2>
      <dl>
        {NAMES.filter((name) => name !== "approval_limit").map((name) => (
          <div key={name} className="pair">
            <dt>{FIELDS[name].label}</dt>
            <dd className="mono">{inWords(name, round.settings[name])}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

/** One round: what it proposed, what our handlers decided and what it changed. */
export function RoundView({ roundId }: Readonly<{ roundId: string }>) {
  const {
    data: round,
    error,
    refresh,
  } = useResource<RoundDetail>(`/api/rounds/${roundId}`, ROUND_POLL_MS);
  if (round === null) return <Pending error={error} />;
  return (
    <section>
      <Stale error={error} />
      <PageHeader
        title={`Round ${roundId}`}
        aside={<Badge kind={badgeOf(round)}>{stageText(round)}</Badge>}
        back={{ href: "#/improvement", label: "improvement" }}
      >
        What the improver proposed in this round, and whether our rule kept it.
      </PageHeader>
      <Facts round={round} />
      <BeforeAndAfter round={round} />
      {round.proposals.map((p) => (
        <ProposalPanel
          key={p.proposal_id}
          proposal={p}
          waiting={isOpen(round) && p.decision === null}
          onDecided={refresh}
        />
      ))}
      <RoundSettings round={round} />
    </section>
  );
}
