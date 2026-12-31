import { afterEach, expect, it, vi } from "vitest";
import { auth, renewSignIn, signIn, signOut } from "./auth";
import { serve, session, SIGN_IN } from "./fakeApi";

const RENEW = SIGN_IN.replace("=password", "=refresh_token");

afterEach(async () => {
  await signOut();
  vi.unstubAllGlobals();
});

async function signedInFor(minutes: number) {
  const now = Math.floor(Date.now() / 1000);
  const lasts = { expires_in: minutes * 60, expires_at: now + minutes * 60 };
  const routes: Record<string, unknown> = {
    [SIGN_IN]: { ...session, ...lasts },
    [RENEW]: { ...session, access_token: "a-new-token" },
  };
  serve(routes);
  await signIn("dana@example.com", "right");
  return routes;
}

async function token() {
  return (await auth.getSession()).data.session?.access_token;
}

it("renews a sign-in with 19 minutes left", async () => {
  await signedInFor(19);
  await renewSignIn();
  expect(await token()).toBe("a-new-token");
});

it("leaves one with 21 minutes left", async () => {
  await signedInFor(21);
  await renewSignIn();
  expect(await token()).toBe("a-token");
});

it("does nothing when nobody is signed in", async () => {
  const fetched = serve({});
  await renewSignIn();
  expect(fetched).not.toHaveBeenCalled();
});
