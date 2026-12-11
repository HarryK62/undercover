import type { Text } from "./api";
import { useResource } from "./useResource";

function Part({ name, title }: Readonly<{ name: string; title: string }>) {
  const { data, error } = useResource<Text>(`/api/instructions/${name}`, null);
  return (
    <>
      <h2>{title}</h2>
      {data ? (
        <pre className="panel instructions">{data.text}</pre>
      ) : (
        <p className={error ? "error" : "muted"}>{error ?? "Loading…"}</p>
      )}
    </>
  );
}

export function Instructions() {
  return (
    <section>
      <h1>Agent instructions</h1>
      <p className="muted">
        What the UnderCover Agent is told when it runs the queue, and what each
        claim agent is told before it works a claim. Read only.
      </p>
      <Part name="queue" title="Running the queue" />
      <Part name="claim" title="Working a claim" />
    </section>
  );
}
