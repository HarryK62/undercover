import { Answer } from "./Answer";
import type { Confirmation } from "./api";
import { Asked } from "./Asked";
import { actionOf, questionOf } from "./confirmation";
import type { Turn } from "./copilotApi";
import { duration, modelCost, money } from "./format";
import { StepCard } from "./StepCard";

const STOPPED =
  "The Copilot stopped working on this. Send a new message to carry on.";

function Confirm({
  asked,
  busy,
  onAnswer,
}: Readonly<{
  asked: Confirmation;
  busy: boolean;
  onAnswer: (confirmed: boolean) => void;
}>) {
  const declines = asked.decision === "decline";
  return (
    <section
      className="confirm"
      aria-label={declines ? "Confirm the decline" : "Confirm the payment"}
    >
      <h3>{questionOf(asked)}</h3>
      <Asked asked={asked}>
        <dt>Claim</dt>
        <dd>
          <a className="mono" href={`#/claims/${asked.claim_id}`}>
            {asked.claim_id}
          </a>
        </dd>
        <dt>Customer</dt>
        <dd>{asked.customer_name}</dd>
        {!declines && (
          <>
            <dt>Amount</dt>
            <dd className="number">{money(asked.amount)}</dd>
          </>
        )}
      </Asked>
      <div className="actions">
        <button
          type="button"
          className="secondary"
          disabled={busy}
          onClick={() => {
            onAnswer(false);
          }}
        >
          Cancel
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => {
            onAnswer(true);
          }}
        >
          {actionOf(asked)}
        </button>
      </div>
    </section>
  );
}

function took(turn: Turn): string {
  const calls =
    turn.model_calls === 1
      ? "1 model call"
      : `${String(turn.model_calls)} model calls`;
  return `${calls}, ${modelCost(turn.cost)}, ${duration(turn.seconds)}`;
}

/** Whether the Copilot is thinking, with no card of its own to say so. */
function betweenSteps(turn: Turn): boolean {
  return (
    turn.state === "working" &&
    !turn.steps.some((step) => step.state === "working")
  );
}

/** What shows while the Copilot is thinking, with no card at work. */
function Thinking() {
  return (
    <p className="thinking">
      <span className="hidden">The Copilot is working</span>
      <i />
      <i />
      <i />
    </p>
  );
}

/** A message that our app hasn't saved yet. */
export function UnsavedTurn({ message }: Readonly<{ message: string }>) {
  return (
    <div className="turn">
      <p className="said">{message}</p>
      <Thinking />
    </div>
  );
}

/** A handler's message, and what the Copilot did and said about it. */
export function CopilotTurn({
  turn,
  busy,
  onAnswer,
}: Readonly<{
  turn: Turn;
  busy: boolean;
  onAnswer: (turnId: number, confirmed: boolean) => void;
}>) {
  const wrong = turn.state === "stopped" ? STOPPED : turn.error;
  return (
    <div className="turn">
      <p className="said">{turn.message}</p>
      {turn.steps.length > 0 && (
        <ol className="cards">
          {turn.steps.map((step) => (
            <StepCard key={step.step_id} step={step} />
          ))}
        </ol>
      )}
      {betweenSteps(turn) && <Thinking />}
      {turn.confirmation && (
        <Confirm
          asked={turn.confirmation}
          busy={busy}
          onAnswer={(confirmed) => {
            onAnswer(turn.turn_id, confirmed);
          }}
        />
      )}
      {turn.answer !== null && (
        <>
          <Answer text={turn.answer} />
          <p className="muted took">{took(turn)}</p>
        </>
      )}
      {wrong !== null && (
        <p className="error" role="alert">
          {wrong}
        </p>
      )}
    </div>
  );
}
