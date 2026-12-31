import { useState } from "react";
import { Icon } from "./Icon";

/** The most characters a message may have, as the backend checks. */
const LONGEST = 4000;

/** Where a handler writes: Enter sends, and Shift+Enter starts a new line. */
export function MessageBox({
  blocked,
  onSend,
}: Readonly<{
  /** Why nothing can be sent now, if it can't. */
  blocked: string | null;
  onSend: (message: string) => Promise<boolean>;
}>) {
  const [text, setText] = useState("");
  const send = () => {
    const message = text.trim();
    if (message === "" || blocked !== null) return;
    void onSend(message).then((taken) => {
      if (taken) setText("");
    });
  };
  return (
    <div className="message-box">
      <textarea
        aria-label="Ask the Copilot"
        placeholder={blocked ?? "Ask the Copilot"}
        rows={2}
        maxLength={LONGEST}
        disabled={blocked !== null}
        value={blocked === null ? text : ""}
        onChange={(event) => {
          setText(event.target.value);
        }}
        onKeyDown={(event) => {
          // Enter also ends a word in Japanese and other input methods.
          if (event.key !== "Enter" || event.nativeEvent.isComposing) return;
          if (event.shiftKey) return;
          event.preventDefault();
          send();
        }}
      />
      <button
        type="button"
        className="send"
        aria-label="Send"
        disabled={blocked !== null || text.trim() === ""}
        onClick={send}
      >
        <Icon name="send" />
      </button>
    </div>
  );
}
