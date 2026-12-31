import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { App } from "./App";
import { post } from "./api";
import { signIn, signOut } from "./auth";
import {
  claimRoutes,
  configurationRoutes,
  claim,
  dana,
  Reply,
  serve,
  session,
  SIGN_IN,
  summary,
} from "./fakeApi";

beforeEach(async () => {
  vi.spyOn(window, "scrollTo").mockImplementation(() => undefined);
  // Every page is behind a sign-in.
  serve({ [SIGN_IN]: session });
  await signIn("dana@example.com", "right");
});

afterEach(async () => {
  cleanup();
  await signOut();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  window.location.hash = "";
});

function go(hash: string) {
  act(() => {
    window.location.hash = hash;
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  });
}

it("shows the queue by default", async () => {
  serve({ "GET /api/me": dana, "GET /api/claims": [summary()] });
  render(<App />);
  expect(await screen.findByText("Claims queue")).toBeDefined();
  expect(
    screen.getByRole("link", { name: "Queue" }).getAttribute("aria-current"),
  ).toBe("page");
});

it("opens a claim and the configuration from the address", async () => {
  serve({
    "GET /api/me": dana,
    "GET /api/claims": [summary()],
    ...configurationRoutes(),
    ...claimRoutes(claim()),
  });
  render(<App />);
  await screen.findByText("Claims queue");

  go("#/claims/CLM-1001");
  expect(
    await screen.findByText("My flight home from Rome was canceled."),
  ).toBeDefined();

  go("#/configuration");
  expect(
    await screen.findByText("You are the UnderCover Agent."),
  ).toBeDefined();
  expect(
    screen
      .getByRole("link", { name: "Configuration" })
      .getAttribute("aria-current"),
  ).toBe("page");
});

it("shows an error when the configuration can't load", async () => {
  serve({ "GET /api/me": dana });
  window.location.hash = "#/configuration";
  render(<App />);
  expect(await screen.findByText("Not found")).toBeDefined();
});

function fillIn(password: string) {
  fireEvent.change(screen.getByLabelText("Email address"), {
    target: { value: "dana@example.com" },
  });
  fireEvent.change(screen.getByLabelText("Password"), {
    target: { value: password },
  });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
}

it("asks for a sign-in, says when one is wrong, and lets the handler out", async () => {
  await signOut();
  const routes: Record<string, unknown> = {
    "GET /api/me": dana,
    "GET /api/claims": [summary()],
    [SIGN_IN]: new Reply(400, {
      error_code: "invalid_credentials",
      msg: "Invalid login credentials",
    }),
  };
  const fetched = serve(routes);
  render(<App />);
  expect(await screen.findByRole("heading", { name: "Sign in" })).toBeDefined();
  expect(fetched).not.toHaveBeenCalled();

  fillIn("wrong");
  expect(await screen.findByText(/Check both and try again/)).toBeDefined();
  routes[SIGN_IN] = new Reply(500, { message: "Down" });
  fillIn("right");
  expect(await screen.findByText(/Try again in a minute/)).toBeDefined();

  routes[SIGN_IN] = session;
  fillIn("right");
  expect(await screen.findByText("Claims queue")).toBeDefined();
  expect(screen.getByText("Dana Whitfield")).toBeDefined();
  for (const read of ["/api/me", "/api/claims"]) {
    const call = fetched.mock.calls.find(([path]) => path === read);
    expect(new Headers(call?.[1]?.headers).get("Authorization")).toBe(
      "Bearer a-token",
    );
  }

  fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
  expect(await screen.findByLabelText("Password")).toBeDefined();
});

it("goes back to the sign-in page when an action's sign-in has expired", async () => {
  serve({
    "GET /api/me": dana,
    "GET /api/claims": [summary()],
    "POST /api/dispatches": new Reply(401, { detail: "Sign in again." }),
  });
  render(<App />);
  await screen.findByText("Claims queue");
  await act(() =>
    expect(post("/api/dispatches", {})).rejects.toThrow("Sign in again."),
  );
  expect(await screen.findByLabelText("Password")).toBeDefined();
});

it("says so when the handler can't be looked up", async () => {
  serve({
    "GET /api/me": new Reply(503, { detail: "Try again in a moment." }),
  });
  render(<App />);
  expect(await screen.findByText("Try again in a moment.")).toBeDefined();
  expect(screen.getByRole("button", { name: "Sign out" })).toBeDefined();
});

it("has the Copilot on every page, and remembers whether it's open", async () => {
  serve({
    "GET /api/me": dana,
    "GET /api/claims": [summary()],
    ...configurationRoutes(),
  });
  const first = render(<App />);
  expect(await screen.findByLabelText("Ask the Copilot")).toBeDefined();
  go("#/configuration");
  expect(
    await screen.findByText("You are the UnderCover Agent."),
  ).toBeDefined();
  expect(screen.getByLabelText("Ask the Copilot")).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Close the Copilot" }));
  expect(screen.queryByLabelText("Ask the Copilot")).toBeNull();

  first.unmount();
  render(<App />);
  fireEvent.click(
    await screen.findByRole("button", { name: "Open the Copilot" }),
  );
  expect(screen.getByLabelText("Ask the Copilot")).toBeDefined();
});
