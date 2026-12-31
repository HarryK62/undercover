import type { Confirmation } from "./api";
import { money } from "./format";

/** What an amendment changes, for a list that says what is being confirmed. */
export function PayoutChanges({ asked }: Readonly<{ asked: Confirmation }>) {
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
