import type { DiffLine } from "./api";

const MARKS = { added: "+", removed: "−", same: "", gap: "…" };
const WORDS = {
  added: "Added:",
  removed: "Removed:",
  same: "",
  gap: "Lines left out",
};

/** What changed between two texts, for a version, a recipe or a proposal. */
export function Diff({ lines }: Readonly<{ lines: DiffLine[] }>) {
  if (lines.length === 0) {
    return <p className="muted">The text didn&apos;t change.</p>;
  }
  return (
    <ol className="diff" aria-label="Changes">
      {lines.map((line, i) => (
        // Lines repeat, and a diff never changes, so its place is its key.
        <li key={i} className={`diff-${line.kind}`}>
          <span className="mark" aria-hidden="true">
            {MARKS[line.kind]}
          </span>
          <span className="hidden">{WORDS[line.kind]} </span>
          <span>{line.text}</span>
        </li>
      ))}
    </ol>
  );
}
