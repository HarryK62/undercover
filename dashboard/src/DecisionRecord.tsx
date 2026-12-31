import type { Calculation, Decision } from "./api";
import { money, when } from "./format";

/** How the payout was worked out, line by line. Lines repeat, so they go by place. */
export function CalculationTable({
  calculation,
}: Readonly<{ calculation: Calculation }>) {
  return (
    <table className="calculation">
      <caption>Calculation</caption>
      <tbody>
        {calculation.lines.map((line, i) => (
          <tr key={`${String(i)} ${line.step}`}>
            <td>{line.step}</td>
            <td className="amount mono">{money(line.amount)}</td>
          </tr>
        ))}
      </tbody>
      <tfoot>
        <tr>
          <th>Payout</th>
          <td className="amount mono">{money(calculation.payout)}</td>
        </tr>
      </tfoot>
    </table>
  );
}

/** The rest of a decision's record, under its reason. */
export function DecisionRecord({ decision }: Readonly<{ decision: Decision }>) {
  return (
    <>
      {decision.calculation && (
        <CalculationTable calculation={decision.calculation} />
      )}
      <dl>
        <dt>Section</dt>
        <dd>{decision.section}</dd>
        <dt>Decided by</dt>
        <dd>{decision.decided_by}</dd>
        <dt>Decided on</dt>
        <dd>{when(decision.decided_at)}</dd>
        <dt>Claims manual</dt>
        <dd>Version {decision.manual_version}</dd>
      </dl>
    </>
  );
}
