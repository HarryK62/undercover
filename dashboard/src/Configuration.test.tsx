import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Configuration, VersionView } from "./Configuration";
import { configurationRoutes, serve } from "./fakeApi";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("lists every version, with the current one's instructions", async () => {
  serve(configurationRoutes());
  render(<Configuration />);
  const rows = (await screen.findAllByRole("row")).slice(1);
  expect(within(rows[0]).getByText("Rolled back")).toBeDefined();
  expect(within(rows[0]).getByText("Dana Whitfield")).toBeDefined();
  expect(within(rows[1]).getByText("Current")).toBeDefined();
  expect(
    await screen.findByText("You are the UnderCover Agent."),
  ).toBeDefined();
  expect(
    screen.getByRole("link", { name: "Version 2" }).getAttribute("href"),
  ).toBe("#/configuration/2");
});

it("shows what a version changed, and from which", async () => {
  serve(configurationRoutes());
  render(<VersionView version="2" />);
  expect(
    await screen.findByText("What changed from version 1 to version 2"),
  ).toBeDefined();
  expect(screen.getByText("Adds a rule for repeat claims.")).toBeDefined();
  expect(
    screen.getAllByText("openai/gpt-6-luna, medium reasoning"),
  ).toBeDefined();
  const lines = within(screen.getByRole("list", { name: "Changes" }))
    .getAllByRole("listitem")
    .map((li) => [li.className, li.textContent]);
  expect(lines).toEqual([
    ["diff-removed", "−Removed: You are the UnderCover Agent."],
    ["diff-added", "+Added: The new text."],
    ["diff-gap", "…Lines left out "],
    ["diff-same", " The end."],
  ]);
});

it("says when there is no such version", async () => {
  serve({});
  render(<VersionView version="9" />);
  expect(await screen.findByText("Not found")).toBeDefined();
});
