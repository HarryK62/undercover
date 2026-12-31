import type { SyntheticEvent } from "react";
import { useState } from "react";
import type { Amendable, Claim, Confirmation } from "./api";
import { post } from "./api";
import { ConfirmDialog } from "./ConfirmDialog";
import { errorText } from "./errors";
import { money } from "./format";
import { PayoutChanges } from "./PayoutChanges";

/** The most characters a reason may have, as the backend checks. */
const LONGEST_REASON = 1000;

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
  const [asked, setAsked] = useState<Confirmation | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const path = `/api/claims/${claim.claim_id}/amendment`;
  const shown = (line: number, amount: number) =>
    amounts[line] ?? String(amount);
  const change = (line: number, amount: string) => {
    setAmounts({ ...amounts, [line]: amount });
  };
  const body = {
    changes: toAmend.lines
      .map(({ line, amount }) => ({
        line,
        amount: Number(shown(line, amount)),
      }))
      .filter(({ amount }, i) => amount !== toAmend.lines[i].amount),
    reason: reason.trim(),
  };

  const send = (request: Promise<unknown>, after: (reply: unknown) => void) => {
    setBusy(true);
    setError(null);
    request
      .then(after, (failure: unknown) => {
        setAsked(null);
        setError(errorText(failure));
      })
      .finally(() => {
        setBusy(false);
      });
  };
  const check = (event: SyntheticEvent) => {
    event.preventDefault();
    send(post<Confirmation>(`${path}/check`, body), (reply) => {
      setAsked(reply as Confirmation);
    });
  };
  const approve = (confirmed: Confirmation) => {
    send(post<Claim>(path, { ...body, payout: confirmed.amount }), () => {
      setAsked(null);
      onAnswered();
    });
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
    <form className="amend" aria-label="Amend the payout" onSubmit={check}>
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
      <label className="field">
        Your reason, for the claim&apos;s record
        <textarea
          rows={3}
          required
          maxLength={LONGEST_REASON}
          value={reason}
          onChange={(event) => {
            setReason(event.target.value);
          }}
        />
      </label>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <div className="actions">
        <button
          type="button"
          className="secondary"
          onClick={() => {
            setOpen(false);
            setAmounts({});
            setError(null);
          }}
        >
          Cancel
        </button>
        <button type="submit" disabled={busy || reason.trim() === ""}>
          Work out the payout
        </button>
      </div>
      {asked && (
        <ConfirmDialog
          title={`Approve and pay ${money(asked.amount)}?`}
          action="Approve and pay"
          busy={busy}
          onConfirm={() => {
            approve(asked);
          }}
          onCancel={() => {
            setAsked(null);
          }}
        >
          <dl>
            <PayoutChanges asked={asked} />
            <dt>Reason</dt>
            <dd>{asked.reason}</dd>
          </dl>
        </ConfirmDialog>
      )}
    </form>
  );
}
