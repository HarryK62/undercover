import { useState } from "react";
import type { Claim } from "./api";
import { post } from "./api";
import { ConfirmAction } from "./ConfirmAction";
import { errorText } from "./errors";
import { useHandler } from "./handler";

/** The most characters a note to the agent may have, as the backend checks. */
const LONGEST_NOTE = 1000;

/** The two answers to an approval that waits. One left for a handler after the agent
 * failed can only be signed off. */
export function SignOff({
  claim,
  message,
  onAnswered,
}: Readonly<{ claim: Claim; message: string; onAnswered: () => void }>) {
  const handler = useHandler();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const allowed = !claim.needs_sign_off || handler.can_approve_over_limit;

  const signOff = () => {
    setBusy(true);
    setError(null);
    post<Claim>(`/api/claims/${claim.claim_id}/sign-off`, {})
      .then(onAnswered, (reason: unknown) => {
        setError(errorText(reason));
      })
      .finally(() => {
        setBusy(false);
      });
  };

  return (
    <div className="sign-off">
      <p>{message}</p>
      {allowed ? (
        <div className="actions">
          {claim.status === "awaiting_signoff" && (
            <ConfirmAction
              label="Send back"
              title="Send this decision back?"
              action="Send back to the agent"
              path={`/api/claims/${claim.claim_id}/send-back`}
              ask="Note for the agent"
              field="note"
              longest={LONGEST_NOTE}
              secondary
              onDone={onAnswered}
            >
              The agent reads your note, checks it against the policy wording
              and decides the claim again.
            </ConfirmAction>
          )}
          <button type="button" disabled={busy} onClick={signOff}>
            Sign off
          </button>
        </div>
      ) : (
        <p>
          You can&apos;t sign it off or send it back, because your role
          doesn&apos;t approve payouts over the limit. Ask a senior handler to.
        </p>
      )}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
