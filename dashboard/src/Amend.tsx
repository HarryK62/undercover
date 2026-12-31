import { useState } from "react";
import type { Amendable, Claim } from "./api";
import { DecisionForm } from "./DecisionForm";
import { useConfirmed } from "./useConfirmed";

/** A senior handler's own say on a payout: lines of its calculation lowered or left
 * out, and a reason. Our app works out what is left, which they confirm. */
export function Amend({
  claim,
  toAmend,
  onAnswered,
}: Readonly<{ claim: Claim; toAmend: Amendable; onAnswered: () => void }>) {
  const [open, setOpen] = useState(false);
  const [amounts, setAmounts] = useState<Record<number, string>>({});
  const [reason, setReason] = useState("");
  const decision = useConfirmed(
    `/api/claims/${claim.claim_id}/amendment`,
    onAnswered,
  );

  const shown = (line: number, amount: number) =>
    amounts[line] ?? String(amount);
  const change = (line: number, amount: string) => {
    setAmounts({ ...amounts, [line]: amount });
  };
  const check = () => {
    const changes = toAmend.lines
      .map(({ line, amount }) => ({
        line,
        amount: Number(shown(line, amount)),
      }))
      .filter(({ amount }, i) => amount !== toAmend.lines[i].amount);
    decision.check({ changes, reason: reason.trim() });
  };

  if (!open) {
    return (
      <div className="actions">
        <button
          type="button"
          className="secondary"
          onClick={() => {
            setOpen(true);
          }}
        >
          Amend and approve
        </button>
      </div>
    );
  }
  return (
    <DecisionForm
      name="Amend the payout"
      action="Work out the payout"
      reason={reason}
      onReason={setReason}
      onCheck={check}
      onCancel={() => {
        setOpen(false);
        setAmounts({});
        decision.clear();
      }}
      decision={decision}
    >
      <p>
        Lower a line or leave it out. The deductions come off what is left, and
        the agent&apos;s decision stays on the claim.
      </p>
      {toAmend.lines.map(({ line, step, amount }) => (
        <div key={line} className="amend-line">
          <label htmlFor={`amend-${String(line)}`}>{step}</label>
          <input
            id={`amend-${String(line)}`}
            type="number"
            min={0}
            max={amount}
            step="0.01"
            required
            value={shown(line, amount)}
            onChange={(event) => {
              change(line, event.target.value);
            }}
          />
          <button
            type="button"
            className="secondary"
            aria-label={`Leave out ${step}`}
            onClick={() => {
              change(line, "0");
            }}
          >
            Leave out
          </button>
        </div>
      ))}
    </DecisionForm>
  );
}
