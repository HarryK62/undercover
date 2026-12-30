import type { ReactNode } from "react";
import { useState } from "react";
import { post } from "./api";
import { ConfirmDialog } from "./ConfirmDialog";
import { errorText } from "./errors";

/** A button for an action a handler takes, which asks before it goes ahead.
 * `ask` adds a field that must be filled in, sent as `field`. */
export function ConfirmAction({
  label,
  title,
  action,
  path,
  ask,
  field = "reason",
  longest,
  secondary = false,
  children,
  onDone,
}: Readonly<{
  label: string;
  title: string;
  /** What the button that goes ahead says. */
  action: string;
  path: string;
  ask?: string;
  field?: string;
  /** The most characters the field takes. */
  longest?: number;
  secondary?: boolean;
  children: ReactNode;
  onDone: () => void;
}>) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const missing = ask !== undefined && reason.trim() === "";

  const close = () => {
    setOpen(false);
    setError(null);
  };
  const goAhead = () => {
    setBusy(true);
    setError(null);
    post(path, ask === undefined ? {} : { [field]: reason.trim() })
      .then(
        () => {
          close();
          onDone();
        },
        (failure: unknown) => {
          setError(errorText(failure));
        },
      )
      .finally(() => {
        setBusy(false);
      });
  };

  return (
    <>
      <button
        type="button"
        className={secondary ? "secondary" : undefined}
        onClick={() => {
          setOpen(true);
        }}
      >
        {label}
      </button>
      {open && (
        <ConfirmDialog
          title={title}
          action={action}
          busy={busy || missing}
          onConfirm={goAhead}
          onCancel={close}
        >
          <p>{children}</p>
          {ask !== undefined && (
            <label className="field">
              {ask}
              <textarea
                rows={4}
                maxLength={longest}
                value={reason}
                onChange={(event) => {
                  setReason(event.target.value);
                }}
              />
            </label>
          )}
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
        </ConfirmDialog>
      )}
    </>
  );
}
