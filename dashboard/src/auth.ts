import { createClient } from "@supabase/supabase-js";

/** Supabase Auth, which signs handlers in and keeps their session in the browser. */
export const auth = createClient(
  import.meta.env.VITE_SUPABASE_URL,
  import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY,
).auth;

/** Sign in, or return what went wrong and what to do about it. */
export async function signIn(
  email: string,
  password: string,
): Promise<string | null> {
  const { error } = await auth.signInWithPassword({ email, password });
  if (error === null) return null;
  return error.code === "invalid_credentials"
    ? "That email address and password don't match. Check both and try again."
    : "Sign-in isn't working at the moment. Try again in a minute.";
}

/** Longer than a turn of the Copilot's may take, in seconds. */
const RENEW_WITHIN = 20 * 60;

/** Renew a sign-in that could end while the Copilot is working with it. If it can't be
 * renewed now, it still has some time left, so it's used as it is. */
export async function renewSignIn(): Promise<void> {
  const { data } = await auth.getSession();
  const expires = data.session?.expires_at;
  if (expires !== undefined && expires - Date.now() / 1000 < RENEW_WITHIN) {
    await auth.refreshSession();
  }
}

/** Sign out in this browser only. */
export async function signOut(): Promise<void> {
  await auth.signOut({ scope: "local" });
}
