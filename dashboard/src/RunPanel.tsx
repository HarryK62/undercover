import type { Run } from "./api";
import { todoLabels } from "./format";
import { useResource } from "./useResource";

function Heading({ run }: Readonly<{ run: Run }>) {
  const cap = run.cap === 0 ? "no cap" : `capped at ${String(run.cap)} claims`;
  return (
    <>
      <h2>{run.finished_at ? "Last run" : "Current run"}</h2>
      <p className="muted small">
        Started <span className="mono">{run.started_at}</span>, {cap}
        {run.finished_at && (
          <>
            , finished <span className="mono">{run.finished_at}</span>
          </>
        )}
      </p>
    </>
  );
}

/** The latest run of the queue: the agent's to-do list and its summary. */
export function RunPanel({ pollMs }: Readonly<{ pollMs: number }>) {
  const { data: run } = useResource<Run | null>("/api/runs/latest", pollMs);
  if (run === null) {
    return (
      <div className="panel">
        <p className="muted">The agent hasn't run the queue yet.</p>
      </div>
    );
  }
  return (
    <div className="panel">
      <Heading run={run} />
      {run.todos.length === 0 ? (
        <p className="muted">The agent is planning its work.</p>
      ) : (
        <ol className="todos" aria-label="To-do list">
          {run.todos.map((todo) => (
            <li
              key={todo.content}
              className={`todo todo-${todo.status}`}
              aria-label={`${todo.content}: ${todoLabels[todo.status]}`}
            >
              <span className="todo-status">{todoLabels[todo.status]}</span>
              <span className="todo-content">{todo.content}</span>
            </li>
          ))}
        </ol>
      )}
      {run.summary && <p className="summary">{run.summary}</p>}
    </div>
  );
}
