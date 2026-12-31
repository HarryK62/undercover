import type { Step, StepKind } from "./api";

const kindLabels: Record<StepKind, string> = {
  check: "Security check",
  tool_call: "Called",
  tool_result: "Result",
  lookup: "Looked up",
  memory_search: "Searched memory",
  memory_save: "Saved to memory",
  refusal: "Refused",
  reply: "Reply",
  error: "Error",
  payment: "Paid",
  sent_back: "Sent back",
  amended: "Decided by a handler",
};

/** The kinds whose content is what a tool was sent or answered. */
const technical = new Set<StepKind>(["tool_call", "tool_result", "error"]);

export function Steps({ steps }: Readonly<{ steps: Step[] }>) {
  if (steps.length === 0) {
    return <p className="muted">The agent hasn't worked this claim yet.</p>;
  }
  return (
    <ol className="steps">
      {steps.map((step) => (
        <li key={step.step_id} className={`step step-${step.kind}`}>
          <span className="step-kind">{kindLabels[step.kind]}</span>
          <span className={technical.has(step.kind) ? "mono small" : ""}>
            {step.content}
            {step.sources.length > 0 && (
              <span className="muted small step-source">
                From{" "}
                {step.sources
                  .map((s) => `${s.system} (${s.file})`)
                  .join(" and ")}
              </span>
            )}
          </span>
        </li>
      ))}
    </ol>
  );
}
