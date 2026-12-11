import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Run } from "./api";
import { serve } from "./fakeApi";
import { RunPanel } from "./RunPanel";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function run(overrides: Partial<Run> = {}): Run {
  return {
    run_id: 1,
    cap: 5,
    todos: [],
    summary: null,
    started_at: "2026-12-11T10:00:00+00:00",
    finished_at: null,
    ...overrides,
  };
}

it("shows the to-do list of the current run", async () => {
  serve({
    "GET /api/runs/latest": run({
      todos: [
        { content: "Work CLM-1001", status: "completed" },
        { content: "Work CLM-1002", status: "left_for_handler" },
        { content: "Work CLM-1003", status: "in_progress" },
        { content: "Write the summary", status: "pending" },
      ],
    }),
  });
  render(<RunPanel pollMs={3000} />);
  const list = within(await screen.findByRole("list", { name: "To-do list" }));
  expect(list.getAllByRole("listitem").map((li) => li.textContent)).toEqual([
    "DoneWork CLM-1001",
    "Left for a handlerWork CLM-1002",
    "In progressWork CLM-1003",
    "To doWrite the summary",
  ]);
  expect(list.getByLabelText("Work CLM-1001: Done").className).toBe(
    "todo todo-completed",
  );
  expect(screen.getByText("Current run")).toBeDefined();
  expect(screen.getByText(/capped at 5 claims/)).toBeDefined();
});

it("shows a finished run with its summary", async () => {
  serve({
    "GET /api/runs/latest": run({
      cap: 0,
      todos: [{ content: "Work CLM-1001", status: "completed" }],
      summary: "Worked one claim: approved for $420.00.",
      finished_at: "2026-12-11T10:05:00+00:00",
    }),
  });
  render(<RunPanel pollMs={3000} />);
  expect(
    await screen.findByText("Worked one claim: approved for $420.00."),
  ).toBeDefined();
  expect(screen.getByText("Last run")).toBeDefined();
  expect(screen.getByText(/no cap/)).toBeDefined();
});

it("says when the agent is still planning", async () => {
  serve({ "GET /api/runs/latest": run() });
  render(<RunPanel pollMs={3000} />);
  expect(
    await screen.findByText("The agent is planning its work."),
  ).toBeDefined();
});

it("says when there has been no run", async () => {
  serve({ "GET /api/runs/latest": null });
  render(<RunPanel pollMs={3000} />);
  expect(
    await screen.findByText("The agent hasn't run the queue yet."),
  ).toBeDefined();
});
