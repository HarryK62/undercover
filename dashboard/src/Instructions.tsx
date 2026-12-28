import type { Text } from "./api";
import { PageHeader, Pending } from "./Page";
import { useResource } from "./useResource";

export function Instructions() {
  const { data, error } = useResource<Text>("/api/instructions", null);
  return (
    <section>
      <PageHeader title="Agent instructions">
        What the UnderCover Agent is told before it works a claim. Read only.
      </PageHeader>
      {data ? (
        <pre className="panel instructions">{data.text}</pre>
      ) : (
        <Pending error={error} />
      )}
    </section>
  );
}
