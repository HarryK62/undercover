import { useState } from "react";
import type { Claim, Confirmation } from "./api";
import { post } from "./api";
import { errorText } from "./errors";

/** A handler's decision, which our app checks and they confirm before it is made. What
 * is sent the second time is what was checked, with the payout they were shown. */
export function useConfirmed(path: string, onAnswered: () => void) {
  const [checked, setChecked] = useState<{
    body: object;
    asked: Confirmation;
  } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const send = async (work: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await work();
    } catch (failure) {
      setChecked(null);
      setError(errorText(failure));
    } finally {
      setBusy(false);
    }
  };

  return {
    asked: checked?.asked ?? null,
    error,
    busy,
    check: (body: object) =>
      void send(async () => {
        const asked = await post<Confirmation>(`${path}/check`, body);
        setChecked({ body, asked });
      }),
    confirm: () =>
      void send(async () => {
        if (checked === null) return;
        const { body, asked } = checked;
        await post<Claim>(path, { ...body, payout: asked.amount });
        setChecked(null);
        onAnswered();
      }),
    goBack: () => {
      setChecked(null);
    },
    clear: () => {
      setError(null);
    },
  };
}
