import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { App } from "./App";
import { claimRoutes, claim, serve, summary } from "./fakeApi";

beforeEach(() => {
  vi.spyOn(window, "scrollTo").mockImplementation(() => undefined);
});

afterEach(() => {
  cleanup();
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
  serve({ "GET /api/claims": [summary()] });
  render(<App />);
  expect(await screen.findByText("Claims queue")).toBeDefined();
  expect(
    screen.getByRole("link", { name: "Queue" }).getAttribute("aria-current"),
  ).toBe("page");
});

it("opens a claim and the instructions from the address", async () => {
  serve({
    "GET /api/claims": [summary()],
    "GET /api/instructions/claim": { text: "You are the UnderCover Agent." },
    "GET /api/instructions/queue": { text: "You run the queue." },
    ...claimRoutes(claim()),
  });
  render(<App />);
  await screen.findByText("Claims queue");

  go("#/claims/CLM-1001");
  expect(
    await screen.findByText("My flight home from Rome was canceled."),
  ).toBeDefined();

  go("#/instructions");
  expect(
    await screen.findByText("You are the UnderCover Agent."),
  ).toBeDefined();
  expect(screen.getByText("You run the queue.")).toBeDefined();
  expect(
    screen.getByRole("heading", { name: "Running the queue" }),
  ).toBeDefined();
  expect(
    screen.getByRole("heading", { name: "Working a claim" }),
  ).toBeDefined();
  expect(
    screen
      .getByRole("link", { name: "Agent instructions" })
      .getAttribute("aria-current"),
  ).toBe("page");
});

it("shows an error when the instructions can't load", async () => {
  serve({});
  window.location.hash = "#/instructions";
  render(<App />);
  expect(await screen.findAllByText("Not found")).toHaveLength(2);
});
