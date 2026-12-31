/** A part of an answer, as remark reads it. */
interface Part {
  type: string;
  value?: string;
  url?: string;
  children?: Part[];
}

/** The ids of claims with a page: those in our queue, and an evaluation's copies. A
 * customer's earlier claims, such as CLM-0412, have none. */
const CLAIM = /\b((?:EV\d+-)?CLM-1\d{3})\b/;

function link(claimId: string): Part {
  const children = [{ type: "text", value: claimId }];
  return { type: "link", url: `#/claims/${claimId}`, children };
}

function linked(part: Part): Part[] {
  if (part.type === "link") return [part];
  if (part.type === "text" || part.type === "inlineCode") {
    // Splitting on a group keeps what it matched, at every other place.
    const pieces = (part.value ?? "").split(new RegExp(CLAIM, "g"));
    return pieces.flatMap((piece, at) => {
      if (at % 2 === 1) return [link(piece)];
      return piece === "" ? [] : [{ ...part, value: piece }];
    });
  }
  if (part.children) part.children = part.children.flatMap(linked);
  return [part];
}

/** A remark plugin that makes each claim id a link to its page. */
export function claimLinks() {
  return (tree: Part) => {
    linked(tree);
  };
}
