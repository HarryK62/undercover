import type { SyntheticEvent } from "react";
import { useState } from "react";
import { signIn } from "./auth";

/** The only page without a sign-in. */
export function SignIn() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = (event: SyntheticEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    void signIn(email, password).then((problem) => {
      setError(problem);
      setBusy(false);
    });
  };

  return (
    <main className="sign-in">
      <form className="panel" onSubmit={submit}>
        <p className="brand">
          UnderCover <span className="tagline">Claims</span>
        </p>
        <h1>Sign in</h1>
        <label>
          Email address
          <input
            type="email"
            autoComplete="username"
            required
            value={email}
            onChange={(event) => {
              setEmail(event.target.value);
            }}
          />
        </label>
        <label>
          Password
          <input
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(event) => {
              setPassword(event.target.value);
            }}
          />
        </label>
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <button type="submit" disabled={busy}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
        <p className="muted small">
          For UnderCover&apos;s claims handlers. If you can&apos;t sign in, ask
          IT to check your account.
        </p>
      </form>
    </main>
  );
}
