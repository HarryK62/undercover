import type { ReactNode } from "react";
import { useEffect, useRef } from "react";

/** Asks before an action that changes the agent or a setting. */
export function ConfirmDialog({
  title,
  action,
  children,
  busy = false,
  onConfirm,
  onCancel,
}: Readonly<{
  title: string;
  /** What the button that goes ahead says. */
  action: string;
  children: ReactNode;
  busy?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}>) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (!dialog.current?.open) dialog.current?.showModal();
  }, []);
  return (
    <dialog ref={dialog} aria-label={title} onClose={onCancel}>
      <h2>{title}</h2>
      {children}
      <div className="actions">
        <button type="button" className="secondary" onClick={onCancel}>
          Cancel
        </button>
        <button type="button" disabled={busy} onClick={onConfirm}>
          {action}
        </button>
      </div>
    </dialog>
  );
}
