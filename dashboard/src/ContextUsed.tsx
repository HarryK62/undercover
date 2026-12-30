import type { Source, Step } from "./api";
import { day } from "./format";

interface Used {
  source: Source;
  lookups: Set<string>;
}

/** What was looked up in each file, once each, in the order the agent got to it. */
function byFile(steps: Step[]): Used[] {
  const files = new Map<string, Used>();
  for (const step of steps) {
    for (const source of step.sources) {
      const used = files.get(source.file) ?? { source, lookups: new Set() };
      used.lookups.add(step.content);
      files.set(source.file, used);
    }
  }
  return [...files.values()];
}

/** Everything the agent looked up in the context layer, with where it came from. */
export function ContextUsed({ steps }: Readonly<{ steps: Step[] }>) {
  const files = byFile(steps);
  if (files.length === 0) {
    return <p className="muted">The agent hasn't looked anything up yet.</p>;
  }
  return (
    <>
      {files.map(({ source, lookups }) => (
        <section key={source.file} className="context-file">
          <h3 className="mono">{source.file}</h3>
          <p className="muted small">
            {source.system}. Owner: {source.owner}. Reviewed{" "}
            {day(source.reviewed)}.
          </p>
          <ul className="lookups">
            {[...lookups].map((lookup) => (
              <li key={lookup}>{lookup}</li>
            ))}
          </ul>
        </section>
      ))}
    </>
  );
}
