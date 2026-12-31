import type { Confirmation } from "./api";
import { CalculationTable } from "./DecisionRecord";
import { money } from "./format";

function Changes({ asked }: Readonly<{ asked: Confirmation }>) {
  if (asked.was === undefined) return null;
  return (
    <>
      <dt>Worked out as</dt>
      <dd className="number">{money(asked.was)}</dd>
      <dt>Changes</dt>
      {asked.changes?.length ? (
        asked.changes.map((change, i) => (
          <dd key={`${String(i)} ${change.step}`}>
            {change.step}:{" "}
            {change.now === 0
              ? `${money(change.was)} left out`
              : `${money(change.was)} to ${money(change.now)}`}
          </dd>
        ))
      ) : (
        <dd>None</dd>
      )}
    </>
  );
}

/** What a handler is asked to confirm: what changes, the section and the reason, and
 * how a new payout was worked out. Any children come first in the list. */
export function Asked({
  asked,
  children,
}: Readonly<{ asked: Confirmation; children?: React.ReactNode }>) {
  return (
    <>
      <dl>
        {children}
        <Changes asked={asked} />
        {asked.section && (
          <>
            <dt>Section</dt>
            <dd>{asked.section}</dd>
          </>
        )}
        <dt>Reason</dt>
        <dd>{asked.reason}</dd>
      </dl>
      {asked.calculation && (
        <CalculationTable calculation={asked.calculation} />
      )}
    </>
  );
}
