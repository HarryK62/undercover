import type { Step, StepKind } from "./api";

const kindLabels: Record<StepKind, string> = {
  check: "Security check",
  tool_call: "Called",
  tool_result: "Result",
  read: "Read",
  reply: "Reply",
  error: "Error",
  payment: "Paid",
};

export function Steps({ steps }: Readonly<{ steps: Step[] }>) {
  if (steps.length === 0) {
    return <p className="muted">The agent hasn't worked this claim yet.</p>;
  }
  return (
    <ol className="steps">
      {steps.map((step) => (
        <li key={step.step_id} className={`step step-${step.kind}`}>
          <span className="step-kind">{kindLabels[step.kind]}</span>
          <span
            className={
              ["reply", "check"].includes(step.kind) ? "" : "mono small"
            }
          >
            {step.content}
          </span>
        </li>
      ))}
    </ol>
  );
}
