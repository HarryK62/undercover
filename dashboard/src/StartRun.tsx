import { useId, useState } from "react";
import { post } from "./api";
import { errorText } from "./errors";

const MOST_AGENTS = 25;

/** Choose N, the number of claim agents at once, and start a run. The backend refuses a
 * second one, or stops a first that the agent no longer speaks of, so this doesn't. */
export function StartRun({
  path,
  body,
  label,
  ready = true,
  onStarted,
}: Readonly<{
  path: string;
  body: object;
  label: string;
  ready?: boolean;
  onStarted: () => void;
}>) {
  const id = useId();
  const [agents, setAgents] = useState("3");
  const [note, setNote] = useState<{ text: string; failed: boolean } | null>(
    null,
  );
  const n = Number(agents);
  const valid = Number.isInteger(n) && n >= 1 && n <= MOST_AGENTS;

  const start = () => {
    setNote(null);
    post(path, { ...body, agents: n }).then(
      () => {
        setNote({ text: "Starting…", failed: false });
        onStarted();
      },
      (reason: unknown) => {
        setNote({ text: errorText(reason), failed: true });
      },
    );
  };

  return (
    <div className="start-run">
      <label htmlFor={id}>Claim agents at once</label>
      <input
        id={id}
        className="mono"
        type="number"
        min={1}
        max={MOST_AGENTS}
        value={agents}
        onChange={(event) => {
          setAgents(event.target.value);
        }}
      />
      <button type="button" disabled={!valid || !ready} onClick={start}>
        {label}
      </button>
      {!valid && <p className="error">Choose from 1 to 25.</p>}
      {valid && note && (
        <p className={note.failed ? "error" : "muted"} role="status">
          {note.text}
        </p>
      )}
    </div>
  );
}
