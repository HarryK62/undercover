import { useState } from "react";
import type { Claim, Handler } from "./api";
import { post } from "./api";
import { money } from "./format";
import { useResource } from "./useResource";

export function SignOff({
  claimId,
  payout,
  onSignedOff,
}: Readonly<{ claimId: string; payout: number; onSignedOff: () => void }>) {
  const { data: handlers } = useResource<Handler[]>("/api/handlers", null);
  const [handlerId, setHandlerId] = useState("");
  const [error, setError] = useState<string | null>(null);

  const signOff = () => {
    post<Claim>(`/api/claims/${claimId}/sign-off`, {
      handler_id: handlerId,
    }).then(onSignedOff, (reason: unknown) => {
      setError(reason instanceof Error ? reason.message : String(reason));
    });
  };

  return (
    <div className="sign-off">
      <p>
        The payout of {money(payout)} is over the approval limit. It is paid
        when a handler signs off.
      </p>
      <label>
        Handler{" "}
        <select
          value={handlerId}
          onChange={(event) => {
            setHandlerId(event.target.value);
          }}
        >
          <option value="">Choose a handler</option>
          {(handlers ?? [])
            .filter((h) => h.can_approve_over_limit)
            .map((h) => (
              <option key={h.handler_id} value={h.handler_id}>
                {h.name}
              </option>
            ))}
        </select>
      </label>{" "}
      <button type="button" disabled={handlerId === ""} onClick={signOff}>
        Sign off
      </button>
      {error && <p className="error">{error}</p>}
    </div>
  );
}
