import { useId, useState } from "react";
import type { CopilotStep } from "./copilotApi";
import { duration } from "./format";
import { Icon } from "./Icon";

const NOT_DONE = { refused: "Refused", failed: "Failed" };

/** What a tool was asked, one input to a line. */
function inputs(asked: string): string {
  try {
    const given = JSON.parse(asked) as Record<string, unknown>;
    const lines = Object.entries(given).map(
      ([name, value]) =>
        `${name}: ${typeof value === "string" ? value : JSON.stringify(value)}`,
    );
    return lines.join("\n") || "Nothing";
  } catch {
    return asked;
  }
}

function State({ step }: Readonly<{ step: CopilotStep }>) {
  if (step.state === "working") {
    return (
      <span className="card-state">
        <span className="spinner" aria-hidden="true" />
        <span className="hidden">Working</span> {Math.floor(step.seconds)} s
      </span>
    );
  }
  if (step.state === "done") {
    return (
      <span className="card-state">
        <span className="hidden">Done in</span> {duration(step.seconds)}
      </span>
    );
  }
  return <span className="card-state">{NOT_DONE[step.state]}</span>;
}

/** One tool the Copilot called. It opens to show what was asked and what came back. */
export function StepCard({ step }: Readonly<{ step: CopilotStep }>) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const failed = step.state === "refused" || step.state === "failed";
  return (
    <li className={`card card-${step.kind} card-${step.state}`}>
      <button
        type="button"
        className="card-top"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => {
          setOpen(!open);
        }}
      >
        <span className="card-icon">
          <Icon name={step.kind} />
        </span>
        <span className="card-name mono">
          {step.tool} <span className="muted">{step.about}</span>
        </span>
        <State step={step} />
      </button>
      {failed && !open && <p className="card-why">{step.result}</p>}
      <div id={id} hidden={!open} className="card-more">
        <h4>Asked</h4>
        <pre>{inputs(step.asked)}</pre>
        <h4>Came back</h4>
        <pre>{step.result ?? "Nothing yet"}</pre>
        {step.sources.map((source) => (
          <p key={source.file} className="muted small">
            From {source.system} ({source.file}), owned by {source.owner}
          </p>
        ))}
      </div>
    </li>
  );
}
