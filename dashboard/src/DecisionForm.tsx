import type { ReactNode } from "react";
import { Asked } from "./Asked";
import { actionOf, questionOf } from "./confirmation";
import { ConfirmDialog } from "./ConfirmDialog";
import type { useConfirmed } from "./useConfirmed";

/** The most characters a reason may have, as the backend checks. */
const LONGEST_REASON = 1000;

/** A handler's own decision on a claim: what it changes, their reason, and the
 * confirmation once our app has checked it. */
export function DecisionForm({
  name,
  action,
  children,
  reason,
  onReason,
  onCheck,
  onCancel,
  decision,
}: Readonly<{
  name: string;
  /** What the button that has our app check it says. */
  action: string;
  children: ReactNode;
  reason: string;
  onReason: (reason: string) => void;
  onCheck: () => void;
  onCancel: () => void;
  decision: ReturnType<typeof useConfirmed>;
}>) {
  const { asked, error, busy } = decision;
  return (
    <form
      className="amend"
      aria-label={name}
      onSubmit={(event) => {
        event.preventDefault();
        onCheck();
      }}
    >
      {children}
      <label className="field">
        Your reason, for the claim&apos;s record
        <textarea
          rows={3}
          required
          maxLength={LONGEST_REASON}
          value={reason}
          onChange={(event) => {
            onReason(event.target.value);
          }}
        />
      </label>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <div className="actions">
        <button type="button" className="secondary" onClick={onCancel}>
          Cancel
        </button>
        <button type="submit" disabled={busy || reason.trim() === ""}>
          {action}
        </button>
      </div>
      {asked && (
        <ConfirmDialog
          title={questionOf(asked)}
          action={actionOf(asked)}
          busy={busy}
          onConfirm={decision.confirm}
          onCancel={decision.goBack}
        >
          <Asked asked={asked} />
        </ConfirmDialog>
      )}
    </form>
  );
}
