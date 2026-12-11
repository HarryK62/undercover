import type { Text } from "./api";
import { useResource } from "./useResource";

export function Instructions() {
  const { data, error } = useResource<Text>("/api/instructions/claim", null);
  return (
    <section>
      <h1>Agent instructions</h1>
      <p className="muted">
        What the UnderCover Agent is told before it works a claim. Read only.
      </p>
      {data ? (
        <pre className="panel instructions">{data.text}</pre>
      ) : (
        <p className={error ? "error" : "muted"}>{error ?? "Loading…"}</p>
      )}
    </section>
  );
}
