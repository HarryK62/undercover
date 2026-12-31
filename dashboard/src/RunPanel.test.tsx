import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { DispatchClaim } from "./api";
import { dispatch, Reply, serve } from "./fakeApi";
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
    screen.getByText(/3 at once, version 1, openai\/gpt-6-luna, low reasoning/),
  ).toBeDefined();
});

it("shows the summary, the cost and the time once it has finished", async () => {
  serve({
    [LATEST]: dispatch({
      status: "finished",
      agents: 1,
      model: "openrouter/free",
      reasoning_effort: "default",
      finished_at: "2026-12-28T10:02:05.400+00:00",
      cost: 0.0312,
      claims: [worked()],
      summary: {
        approved: 2,
        declined: 1,
        referred: 0,
        held: [{ claim_id: "CLM-1008", payout: 2240 }],
        sent_back: [],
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
    screen.getByText(/1 claim at a time, version 1, openrouter\/free\./),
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

it("says why a dispatch stopped", async () => {
  const reason = "The agent stopped answering.";
  serve({ [LATEST]: dispatch({ status: "stopped", stop_reason: reason }) });
  render(<RunPanel pollMs={3000} />);
  expect(await screen.findByText(reason)).toBeDefined();
  expect(startButton().disabled).toBe(false);
});

it("says when there has been no dispatch", async () => {
  serve({ [LATEST]: null });
  render(<RunPanel pollMs={3000} />);
  expect(
    await screen.findByText("The agent hasn't worked the queue yet."),
  ).toBeDefined();
});

it("doesn't call a failed request an empty queue", async () => {
  serve({ [LATEST]: new Reply(500, { detail: "The database is down." }) });
  render(<RunPanel pollMs={3000} />);
  expect((await screen.findByRole("alert")).textContent).toBe(
    "The database is down.",
  );
  expect(screen.getByText("Reload the page to try again.")).toBeDefined();
  expect(screen.queryByText(/hasn't worked the queue/)).toBeNull();
  expect(startButton().disabled).toBe(true);
});

async function agentsAtOnce() {
  return screen.findByLabelText<HTMLInputElement>("Claim agents at once");
}

function startButton() {
  return screen.getByRole<HTMLButtonElement>("button", {
    name: "Start a dispatch",
  });
}

it("starts a dispatch with N claim agents, 3 to start with", async () => {
  const fetched = serve({
    [LATEST]: null,
    "POST /api/dispatches": new Reply(202, dispatch({ agents: 5 })),
  });
  render(<RunPanel pollMs={3000} />);
  const agents = await agentsAtOnce();
  expect(agents.value).toBe("3");
  for (const wrong of ["0", "26", "2.5", ""]) {
    fireEvent.change(agents, { target: { value: wrong } });
    expect(startButton().disabled).toBe(true);
    expect(screen.getByText("Choose from 1 to 25.")).toBeDefined();
  }
  fireEvent.change(agents, { target: { value: "5" } });
  fireEvent.click(startButton());
  expect(await screen.findByText("Starting…")).toBeDefined();
  const sent = fetched.mock.calls.find(([, init]) => init?.method === "POST");
  expect(sent?.[1]?.body).toBe(JSON.stringify({ agents: 5 }));
});

it("says why a dispatch didn't start", async () => {
  serve({
    [LATEST]: null,
    "POST /api/dispatches": new Reply(503, {
      detail:
        "The agent couldn't take this. Check that it's running, then try again.",
    }),
  });
  render(<RunPanel pollMs={3000} />);
  await agentsAtOnce();
  fireEvent.click(startButton());
  expect(await screen.findByText(/The agent couldn't take this/)).toBeDefined();
});

it("shows the refusal of a second dispatch while one is running", async () => {
  const detail =
    "A dispatch is already running. Try again when it has finished.";
  serve({
    [LATEST]: dispatch(),
    "POST /api/dispatches": new Reply(409, { detail }),
  });
  render(<RunPanel pollMs={3000} />);
  await screen.findByText("Current dispatch");
  fireEvent.click(startButton());
  expect(await screen.findByText(detail)).toBeDefined();
});
