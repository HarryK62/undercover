import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { EvaluationView } from "./EvaluationView";
import { evaluation, evaluationClaim, Reply, serve } from "./fakeApi";
import { Scoreboard } from "./Scoreboard";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function cells(row: HTMLElement) {
  return within(row)
    .getAllByRole("cell")
    .map((cell) => cell.textContent);
}

it("says why an evaluation stopped, in the list and on its page", async () => {
  const stopped = evaluation({
    status: "stopped",
    stop_reason: "The agent stopped answering.",
  });
  serve({
    "GET /api/evaluations": [stopped],
    "GET /api/evaluations/3": stopped,
  });
  render(<Scoreboard />);
  const [, row] = await screen.findAllByRole("row");
  expect(cells(row)[2]).toBe("StoppedThe agent stopped answering.");
  cleanup();
  render(<EvaluationView runId="3" />);
  expect(await screen.findByText("The agent stopped answering.")).toBeDefined();
});

it("lists the evaluations with every measure", async () => {
  serve({
    "GET /api/evaluations": [
      evaluation({ run_id: 5, status: "running", scores: null, tiny: true }),
      evaluation({ run_id: 4, status: "stopped", claim_set: "held_out" }),
      evaluation(),
    ],
  });
  render(<Scoreboard />);
  const rows = (await screen.findAllByRole("row")).slice(1);
  expect(rows).toHaveLength(3);
  expect(cells(rows[0]).slice(2)).toEqual([
    "Running",
    ...Array.from({ length: 8 }, () => ""),
  ]);
  expect(cells(rows[0])[1]).toContain("Evaluation set, tiny");
  // A stopped run's end isn't known, so neither is its time.
  expect(cells(rows[1])[1]).toContain("Held-out set");
  expect(cells(rows[1])[2]).toBe("Stopped");
  expect(cells(rows[1])[10]).toBe("");
  expect(cells(rows[2]).slice(2)).toEqual([
    "Finished",
    "84%",
    "76%",
    "$3,591.00",
    "80%",
    "1.92",
    "$0.0031",
    "21.5 smodel 13.4 s",
    "1 min 5 s",
  ]);
  expect(
    screen.getByRole("link", { name: "Evaluation 3" }).getAttribute("href"),
  ).toBe("#/evaluations/3");
  const start = screen.getByRole<HTMLButtonElement>("button");
  // The backend refuses a second evaluation, or stops one gone quiet.
  expect(start.disabled).toBe(false);
});

it("starts an evaluation with its set, its claims and N", async () => {
  const fetched = serve({
    "GET /api/evaluations": [],
    "POST /api/evaluations": new Reply(202, evaluation()),
  });
  render(<Scoreboard />);
  expect(
    await screen.findByText("There are no evaluations yet."),
  ).toBeDefined();
  fireEvent.change(screen.getByLabelText("Set"), {
    target: { value: "held_out" },
  });
  fireEvent.change(screen.getByLabelText("Claims"), {
    target: { value: "tiny" },
  });
  fireEvent.change(screen.getByLabelText("Claim agents at once"), {
    target: { value: "5" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Start an evaluation" }));
  expect(await screen.findByText("Starting…")).toBeDefined();
  const sent = fetched.mock.calls.find(([, init]) => init?.method === "POST");
  expect(sent?.[1]?.body).toBe(
    JSON.stringify({ claim_set: "held_out", tiny: true, agents: 5 }),
  );
});

it("says why the scoreboard didn't load", async () => {
  serve({});
  render(<Scoreboard />);
  expect(await screen.findByText("Not found")).toBeDefined();
});

it("marks an evaluation's misses in words", async () => {
  serve({
    "GET /api/evaluations/3": evaluation({
      claims: [
        evaluationClaim(),
        evaluationClaim({
          claim_id: "EV3-CLM-1002",
          copy_of: "CLM-1002",
          payout: 380,
          right: false,
          mistake_cost: 40,
        }),
        evaluationClaim({
          claim_id: "EV3-CLM-1003",
          copy_of: "CLM-1003",
          decision: "decline",
          payout: 0,
          right: false,
          mistake_cost: 1500,
        }),
        evaluationClaim({
          claim_id: "EV3-CLM-1004",
          copy_of: "CLM-1004",
          status: "needs_handler",
          decision: null,
          payout: null,
          reason: null,
          right: false,
          mistake_cost: 50,
          grade: null,
        }),
      ],
    }),
  });
  render(<EvaluationView runId="3" />);
  const rows = (await screen.findAllByRole("row")).slice(1);
  expect(rows.map((row) => cells(row)[3])).toEqual([
    "Right",
    "Miss: payout $40.00 out",
    "Miss: wrong decision, costs $1,500.00",
    "Miss: wrong decision, costs $50.00",
  ]);
  expect(rows.map((row) => row.className)).toEqual([
    "",
    "miss",
    "miss",
    "miss",
  ]);
  expect(cells(rows[1])[1]).toBe("Approved $420.00");
  expect(cells(rows[1])[2]).toBe("Approved $380.00Covered.");
  expect(cells(rows[3])[2]).toBe("Left for a handler, counted as referred");
  expect(screen.getByText("3 misses in 4 claims")).toBeDefined();
  expect(cells(rows[0])[4]).toBe("B 2.10Same grounds: yesSame section: no");
  expect(cells(rows[3])[4]).toBe("Not graded");
  expect(
    screen.getByRole("link", { name: "CLM-1002" }).getAttribute("href"),
  ).toBe("#/claims/EV3-CLM-1002");
  const measures = screen.getByLabelText("Measures");
  for (const value of [
    "84%",
    "76%",
    "$3,591.00",
    "80%",
    "$0.0011",
    "1 min 5 s",
  ]) {
    expect(within(measures).getByText(value)).toBeDefined();
  }
  expect(
    within(measures).getByText("(24 of 25 claims graded)", { exact: false }),
  ).toBeDefined();
});

it("scores nothing while a claim may still be decided", async () => {
  serve({
    "GET /api/evaluations/3": evaluation({
      status: "running",
      finished_at: null,
      scores: null,
      claims: [
        evaluationClaim({ right: false, mistake_cost: 40, payout: 380 }),
        evaluationClaim({
          claim_id: "EV3-CLM-1002",
          copy_of: "CLM-1002",
          status: "in_progress",
          decision: null,
          payout: null,
          reason: null,
          right: null,
          mistake_cost: null,
        }),
      ],
    }),
  });
  render(<EvaluationView runId="3" />);
  expect(await screen.findByText("Not decided yet")).toBeDefined();
  expect(screen.getByText("In progress")).toBeDefined();
  expect(screen.getByText("1 miss in 2 claims")).toBeDefined();
  expect(screen.queryByLabelText("Measures")).toBeNull();
});

it("says when there is no such evaluation", async () => {
  serve({});
  render(<EvaluationView runId="9" />);
  expect(await screen.findByText("Not found")).toBeDefined();
});
