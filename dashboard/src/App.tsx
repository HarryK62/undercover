import { useEffect, useState } from "react";
import type { Handler } from "./api";
import { getMe } from "./api";
import { auth, signOut } from "./auth";
import { ClaimView } from "./ClaimView";
import { Copilot, CopilotTab } from "./Copilot";
import { Configuration, VersionView } from "./Configuration";
import { errorText } from "./errors";
import { EvaluationView } from "./EvaluationView";
import { SignedInHandler } from "./handler";
import { Improvement } from "./Improvement";
import { Pending } from "./Page";
import { Queue } from "./Queue";
import { RecipeView } from "./RecipeView";
import { readOpen, saveOpen } from "./remember";
import { RoundView } from "./RoundView";
import { Scoreboard } from "./Scoreboard";
import { SettingsPage } from "./SettingsPage";
import { SignIn } from "./SignIn";

const PAGES = [
  { hash: "#/", name: "Queue" },
  { hash: "#/scoreboard", name: "Scoreboard" },
  { hash: "#/improvement", name: "Improvement" },
  { hash: "#/configuration", name: "Configuration" },
  { hash: "#/settings", name: "Settings" },
];

/** The page in the menu that a hash belongs to. */
function menuPage(hash: string): string {
  if (hash === "#/settings") return hash;
  if (hash.startsWith("#/improvement")) return "#/improvement";
  if (hash.startsWith("#/configuration")) return "#/configuration";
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
  const round = /^#\/improvement\/(\d+)$/.exec(hash);
  if (round) return <RoundView key={round[1]} roundId={round[1]} />;
  const recipe = /^#\/improvement\/recipes\/(\d+)$/.exec(hash);
  if (recipe) return <RecipeView key={recipe[1]} version={recipe[1]} />;
  if (hash === "#/improvement") return <Improvement />;
  const version = /^#\/configuration\/(\d+)$/.exec(hash);
  if (version) return <VersionView key={version[1]} version={version[1]} />;
  if (hash === "#/configuration") return <Configuration />;
  if (hash === "#/settings") return <SettingsPage />;
  return <Queue />;
}

function useHash(): string {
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
  return hash;
}

/** The id of the signed-in user, null when nobody is, or undefined until we know. */
function useUser(): string | null | undefined {
  const [user, setUser] = useState<string | null>();
  useEffect(() => {
    const { data } = auth.onAuthStateChange((_, session) => {
      setUser(session?.user.id ?? null);
    });
    return () => {
      data.subscription.unsubscribe();
    };
  }, []);
  return user;
}

function SignOutButton() {
  return (
    <button
      type="button"
      className="secondary"
      onClick={() => {
        void signOut();
      }}
    >
      Sign out
    </button>
  );
}

function Dashboard({ handler }: Readonly<{ handler: Handler }>) {
  const hash = useHash();
  const [open, setOpen] = useState(readOpen);
  const change = (next: boolean) => {
    saveOpen(next);
    setOpen(next);
  };
  return (
    <SignedInHandler value={handler}>
      <div className={open ? "beside" : "beside closed"}>
        <div>
          <header className="header">
            <a className="brand" href="#/">
              UnderCover <span className="tagline">Claims</span>
            </a>
            <nav aria-label="Pages">
              {PAGES.map((page) => (
                <a
                  key={page.hash}
                  href={page.hash}
                  aria-current={
                    menuPage(hash) === page.hash ? "page" : undefined
                  }
                >
                  {page.name}
                </a>
              ))}
            </nav>
            <div className="who">
              <div>
                {handler.name}
                <div className="muted small">{handler.role}</div>
              </div>
              <SignOutButton />
            </div>
          </header>
          <main>
            <Page hash={hash} />
          </main>
        </div>
        {open ? (
          <Copilot
            onClose={() => {
              change(false);
            }}
          />
        ) : (
          <CopilotTab
            onOpen={() => {
              change(true);
            }}
          />
        )}
      </div>
    </SignedInHandler>
  );
}

/** Look up the handler behind a sign-in, then show the dashboard. */
function SignedIn() {
  const [handler, setHandler] = useState<Handler | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    getMe().then(setHandler, (reason: unknown) => {
      setError(errorText(reason));
    });
  }, []);
  if (handler) return <Dashboard handler={handler} />;
  return (
    <main className="sign-in">
      <div className="panel">
        <Pending error={error} />
        {error && <SignOutButton />}
      </div>
    </main>
  );
}

export function App() {
  const user = useUser();
  if (user === undefined) return null;
  return user === null ? <SignIn /> : <SignedIn key={user} />;
}
