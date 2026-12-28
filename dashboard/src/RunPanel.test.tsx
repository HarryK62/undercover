import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { DispatchClaim } from "./api";
import { dispatch, serve } from "./fakeApi";
import { RunPanel } from "./RunPanel";

const LATEST = "GET /api/dispatches/latest";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function worked(overrides: Partial<DispatchClaim> = {}): DispatchClaim {
  return {
    claim_id: "CLM-1001",
    summary: "Flight home canceled",
    status: "decided",
    decision: "approve",
    payout: 420,
    cost: 0.0012,
    seconds: 9.42,
    ...overrides,
  };
}

it("shows each claim of the current dispatch and where it stands", async () => {
  serve({
    [LATEST]: dispatch({
      cost: 0.0012,
      claims: [
        worked(),
        worked({
          claim_id: "CLM-1002",
          status: "in_progress",
          decision: null,
          payout: null,
          cost: 0,
          seconds: 0,
        }),
      ],
    }),
  });
  render(<RunPanel pollMs={3000} />);
  const list = within(
    await screen.findByRole("list", { name: "The dispatch's claims" }),
  );
  expect(list.getAllByRole("listitem").map((li) => li.textContent)).toEqual([
    "CLM-1001 Decided$0.0012, 9.4 s",
    "CLM-1002 In progress$0.0000, 0.0 s",
  ]);
  expect(screen.getByText("Current dispatch")).toBeDefined();
  expect(
    screen.getByText(/3 at once, openai\/gpt-6-luna, low reasoning/),
  ).toBeDefined();
});

it("shows the summary, the cost and the time once it has finished", async () => {
  serve({
    [LATEST]: dispatch({
      status: "finished",
      agents: 1,
      model: "openrouter/free",
      reasoning_effort: "none",
      finished_at: "2026-12-28T10:02:05.400+00:00",
      cost: 0.0312,
      claims: [worked()],
      summary: {
        approved: 2,
        declined: 1,
        referred: 0,
        held: [{ claim_id: "CLM-1008", payout: 2240 }],
        left_for_handler: ["CLM-1009"],
        in_progress: ["CLM-1010"],
        waiting: [],
      },
    }),
  });
  render(<RunPanel pollMs={3000} />);
  expect(
    await screen.findByText("2 approved, 1 declined and 0 referred."),
  ).toBeDefined();
  expect(screen.getByText("Last dispatch")).toBeDefined();
  expect(screen.getByText("2 min 5 s")).toBeDefined();
  expect(screen.getByText("$0.0312")).toBeDefined();
  expect(
    screen.getByText(/1 claim at a time, openrouter\/free\./),
  ).toBeDefined();
  expect(screen.getByText("$2,240.00")).toBeDefined();
  expect(screen.getByText("CLM-1008").getAttribute("href")).toBe(
    "#/claims/CLM-1008",
  );
  expect(screen.getByText("Left for a handler")).toBeDefined();
  expect(screen.getByText("Still in progress")).toBeDefined();
  expect(screen.queryByText("Still waiting")).toBeNull();
});

it("says when a dispatch had nothing to work", async () => {
  serve({ [LATEST]: dispatch({ status: "stopped" }) });
  render(<RunPanel pollMs={3000} />);
  expect(
    await screen.findByText("There were no claims to work."),
  ).toBeDefined();
  expect(screen.getByText(/^Stopped\. Started/)).toBeDefined();
});

it("says when there has been no dispatch", async () => {
  serve({ [LATEST]: null });
  render(<RunPanel pollMs={3000} />);
  expect(
    await screen.findByText("The agent hasn't worked the queue yet."),
  ).toBeDefined();
});
