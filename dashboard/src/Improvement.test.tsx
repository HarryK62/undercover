import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { RoundDetail } from "./api";
import {
  averages,
  dana,
  improvementRoutes,
  marcus,
  proposal,
  renderAs,
  Reply,
  round,
  serve,
  version,
} from "./fakeApi";
import { Improvement, ROUNDS_POLL_MS } from "./Improvement";
import { RecipeView } from "./RecipeView";
import { RoundView } from "./RoundView";
import { ScoreChart } from "./ScoreChart";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function click(name: string) {
  fireEvent.click(screen.getByRole("button", { name }));
}

const three = (started: number) => ({ started, planned: 3 });

describe("where a round has got to", () => {
  it.each<[string, Partial<RoundDetail>]>([
    [
      "Evaluating the current version, 1 of 3",
      { stage: "first_evaluations", progress: three(0) },
    ],
    [
      "Evaluating the current version, 2 of 3",
      { stage: "first_evaluations", progress: three(2) },
    ],
    ["The improver is working", { stage: "improving" }],
    ["A change is waiting for approval", { stage: "change_waiting" }],
    [
      "Evaluating version 2, 3 of 3",
      { stage: "evaluations", version: 2, progress: three(3) },
    ],
    ["A recipe is waiting for approval", { stage: "recipe_waiting" }],
  ])("says %s", async (words, state) => {
    serve(improvementRoutes(round(state)));
    renderAs(dana, <Improvement />);
    expect((await screen.findByRole("status")).textContent).toBe(words);
    expect(
      screen.getByRole("button", { name: "Stop the round" }),
    ).toBeDefined();
    expect(screen.queryByRole("button", { name: "Start a round" })).toBeNull();
  });

  it("shows a round that has ended with its scores and cost", async () => {
    serve(
      improvementRoutes(
        round({
          stage: "finished",
          version: 2,
          verdict: "kept",
          why: "It improved by more than the noise: accuracy.",
          before: averages(),
          after: averages({ accuracy: 0.92, grade: 1.8 }),
        }),
      ),
    );
    renderAs(dana, <Improvement />);
    const row = (await screen.findByRole("link", { name: "Round 1" })).closest(
      "tr",
    );
    for (const text of ["Kept", "76% to 92%", "1.50 to 1.80", "$0.0912"]) {
      expect(row?.textContent).toContain(text);
    }
    expect(screen.getByText("No round is open")).toBeDefined();
  });
});

it("starts a round once it is confirmed, and says what is in the way", async () => {
  const routes = improvementRoutes(null);
  const busy = "A dispatch is already running. Try again when it has finished.";
  routes["POST /api/rounds"] = new Reply(409, { detail: busy });
  const fetched = serve(routes);
  renderAs(dana, <Improvement />);
  await screen.findByText("There are no rounds yet.");
  click("Start a round");
  expect(fetched).not.toHaveBeenCalledWith(
    "/api/rounds",
    expect.objectContaining({ method: "POST" }),
  );
  click("Start round");
  expect((await screen.findByRole("alert")).textContent).toBe(busy);
  routes["POST /api/rounds"] = null;
  routes["GET /api/rounds"] = [round()];
  click("Start round");
  expect((await screen.findByRole("status")).textContent).toBe(
    "The improver is working",
  );
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("approves a proposal once it is confirmed", async () => {
  const routes = improvementRoutes(
    round({ stage: "change_waiting", proposals: [proposal()] }),
  );
  routes["POST /api/proposals/4/approve"] = null;
  const fetched = serve(routes);
  renderAs(dana, <Improvement />);
  expect(await screen.findByText("Check every exclusion.")).toBeDefined();
  expect(screen.getByText("openai/gpt-6-luna, medium reasoning")).toBeDefined();
  click("Approve");
  const path = "/api/proposals/4/approve";
  expect(fetched).not.toHaveBeenCalledWith(path, expect.anything());
  click("Approve and evaluate");
  await vi.waitFor(() => {
    expect(fetched).toHaveBeenCalledWith(path, expect.anything());
  });
});

it("needs a reason for a rejection", async () => {
  const routes = improvementRoutes(
    round({ stage: "change_waiting", proposals: [proposal()] }),
  );
  routes["POST /api/proposals/4/reject"] = null;
  const fetched = serve(routes);
  renderAs(dana, <Improvement />);
  await screen.findByText("Check every exclusion.");
  click("Reject");
  const go = screen.getByRole<HTMLButtonElement>("button", {
    name: "Reject proposal",
  });
  expect(go.disabled).toBe(true);
  fireEvent.change(screen.getByLabelText("Reason for the improver"), {
    target: { value: "Too vague." },
  });
  expect(go.disabled).toBe(false);
  fireEvent.click(go);
  await vi.waitFor(() => {
    expect(fetched).toHaveBeenCalledWith(
      "/api/proposals/4/reject",
      expect.objectContaining({ body: '{"reason":"Too vague."}' }),
    );
  });
});

it("stops a round once it is confirmed", async () => {
  const routes = improvementRoutes(round());
  routes["POST /api/rounds/1/stop"] = null;
  const fetched = serve(routes);
  renderAs(dana, <Improvement />);
  await screen.findByRole("status");
  click("Stop the round");
  click("Stop round");
  await vi.waitFor(() => {
    expect(fetched).toHaveBeenCalledWith(
      "/api/rounds/1/stop",
      expect.anything(),
    );
  });
});

it("keeps the page and says so when it can't refresh", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const routes = improvementRoutes(round());
  serve(routes);
  renderAs(dana, <Improvement />);
  await screen.findAllByText("The improver is working");
  routes["GET /api/rounds"] = new Reply(500, { detail: "Down." });
  await vi.advanceTimersByTimeAsync(ROUNDS_POLL_MS);
  expect(await screen.findByText(/This page can't refresh/)).toBeDefined();
  expect(screen.getAllByText("The improver is working")).toHaveLength(2);
  vi.useRealTimers();
});

it("tells a handler who can't act why", async () => {
  serve(
    improvementRoutes(
      round({ stage: "change_waiting", proposals: [proposal()] }),
    ),
  );
  renderAs(marcus, <Improvement />);
  expect(await screen.findByText("Check every exclusion.")).toBeDefined();
  expect(screen.getByText(/It takes a handler who can sign off/)).toBeDefined();
  expect(screen.queryAllByRole("button")).toEqual([]);
});

describe("the chart", () => {
  it("shows each version tried, in words too", () => {
    const versions = [
      version({
        version: 2,
        state: "rolled_back",
        held_out: averages({ accuracy: 0.6, grade: 1.25 }),
      }),
      version(),
      version({ version: 3, held_out: null }),
    ];
    renderAs(dana, <ScoreChart versions={versions} />);
    const names = screen
      .getAllByRole("img")
      .map((chart) => chart.getAttribute("aria-label"));
    expect(names).toEqual([
      "Accuracy: version 1 76%, kept; version 2 60%, rolled back",
      "Judge's grade, 0 to 3: version 1 1.50, kept; version 2 1.25, rolled back",
    ]);
  });

  it("says when there is nothing to show", () => {
    renderAs(dana, <ScoreChart versions={[version({ held_out: null })]} />);
    expect(
      screen.getByText(/No version has held-out scores yet/),
    ).toBeDefined();
    expect(screen.queryByRole("img")).toBeNull();
  });
});

it("shows a round with what was decided, by whom and why", async () => {
  serve(
    improvementRoutes(
      round({
        stage: "finished",
        version: 2,
        verdict: "rolled_back",
        why: "Nothing improved by more than the noise.",
        before: averages(),
        after: averages({ accuracy: 0.8 }),
        finished_at: "2026-12-28T10:30:00.000+00:00",
        note: "The round spent its limit.",
        proposals: [
          proposal({
            decision: "rejected",
            decision_reason: "Too vague.",
            decided_by: "Dana Whitfield",
            decided_at: "2026-12-28T10:10:00+00:00",
          }),
          proposal({
            proposal_id: 5,
            kind: "recipe",
            before: null,
            after: null,
          }),
        ],
      }),
    ),
  );
  renderAs(dana, <RoundView roundId="1" />);
  expect(await screen.findByText("Finished")).toBeDefined();
  expect(
    screen.getByText(/Nothing improved by more than the noise/),
  ).toBeDefined();
  expect(screen.getByText("The round spent its limit.")).toBeDefined();
  expect(screen.getByText(/Too vague/).textContent).toContain(
    "Rejected by Dana Whitfield",
  );
  // The round is over, so the other can't be decided any more.
  expect(screen.getByText("Not decided.")).toBeDefined();
  expect(screen.queryByRole("button")).toBeNull();
  const accuracy = screen.getByRole("row", { name: /^Accuracy/ });
  expect(within(accuracy).getByText("76%")).toBeDefined();
  expect(within(accuracy).getByText("80%")).toBeDefined();
});

it("shows a recipe", async () => {
  serve(improvementRoutes(null));
  renderAs(dana, <RecipeView version="1" />);
  expect(await screen.findByText("1. Call read_results.")).toBeDefined();
});
