import { useState } from "react";
import type { Claim } from "./api";
import { post } from "./api";
import { errorText } from "./errors";
import { useHandler } from "./handler";

export function SignOff({
  claim,
  message,
  onSignedOff,
}: Readonly<{ claim: Claim; message: string; onSignedOff: () => void }>) {
  const handler = useHandler();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const allowed = !claim.needs_sign_off || handler.can_approve_over_limit;

  const signOff = () => {
    setBusy(true);
    setError(null);
    post<Claim>(`/api/claims/${claim.claim_id}/sign-off`, {})
      .then(onSignedOff, (reason: unknown) => {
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
        <button type="button" disabled={busy} onClick={signOff}>
          Sign off
        </button>
      ) : (
        <p>
          You can&apos;t sign it off, because your role doesn&apos;t approve
          payouts over the limit. Ask a senior handler to.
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
