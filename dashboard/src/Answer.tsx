import type { ComponentProps } from "react";
import type { Components } from "react-markdown";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { claimLinks } from "./claimLinks";

/** An answer may repeat what a customer wrote, so only our own pages are linked. */
function Link({ href, children }: ComponentProps<"a">) {
  return href?.startsWith("#/") ? <a href={href}>{children}</a> : children;
}

function Table({ children }: ComponentProps<"table">) {
  return (
    <div className="answer-table">
      <table>{children}</table>
    </div>
  );
}

const components: Components = { a: Link, table: Table };
const plugins = [remarkGfm, claimLinks];

/** The Copilot's answer, formatted. Any HTML in it shows as text. A picture would be
 * fetched from wherever it says, so none is shown. */
export function Answer({ text }: Readonly<{ text: string }>) {
  return (
    <div className="answer">
      <Markdown
        remarkPlugins={plugins}
        components={components}
        disallowedElements={["img"]}
      >
        {text}
      </Markdown>
    </div>
  );
}
