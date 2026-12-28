import { useEffect, useState } from "react";
import { ClaimView } from "./ClaimView";
import { EvaluationView } from "./EvaluationView";
import { Instructions } from "./Instructions";
import { Queue } from "./Queue";
import { Scoreboard } from "./Scoreboard";

const PAGES = [
  { hash: "#/", name: "Queue" },
  { hash: "#/scoreboard", name: "Scoreboard" },
  { hash: "#/instructions", name: "Agent instructions" },
];

/** The page in the menu that a hash belongs to. */
function menuPage(hash: string): string {
  if (hash === "#/instructions") return hash;
  const scores = /^#\/(scoreboard|evaluations\/|claims\/EV)/.test(hash);
  return scores ? "#/scoreboard" : "#/";
}

function Page({ hash }: Readonly<{ hash: string }>) {
  const claim = /^#\/claims\/([\w-]+)$/.exec(hash);
  if (claim) return <ClaimView key={claim[1]} claimId={claim[1]} />;
  const evaluation = /^#\/evaluations\/(\d+)$/.exec(hash);
  if (evaluation) {
    return <EvaluationView key={evaluation[1]} runId={evaluation[1]} />;
  }
  if (hash === "#/scoreboard") return <Scoreboard />;
  if (hash === "#/instructions") return <Instructions />;
  return <Queue />;
}

export function App() {
  const [hash, setHash] = useState(window.location.hash);

  useEffect(() => {
    const onChange = () => {
      setHash(window.location.hash);
      window.scrollTo(0, 0);
    };
    window.addEventListener("hashchange", onChange);
    return () => {
      window.removeEventListener("hashchange", onChange);
    };
  }, []);

  return (
    <>
      <header className="header">
        <a className="brand" href="#/">
          UnderCover <span className="tagline">Claims</span>
        </a>
        <nav>
          {PAGES.map((page) => (
            <a
              key={page.hash}
              href={page.hash}
              aria-current={menuPage(hash) === page.hash ? "page" : undefined}
            >
              {page.name}
            </a>
          ))}
        </nav>
      </header>
      <main>
        <Page hash={hash} />
      </main>
    </>
  );
}
