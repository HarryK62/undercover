import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { SettingsView } from "./api";
import { dana, marcus, renderAs, Reply, serve } from "./fakeApi";
import { SettingsPage } from "./SettingsPage";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

const view: SettingsView = {
  settings: {
    approval_limit: 1000,
    accuracy_floor: 0.6,
    grade_floor: 1,
    accuracy_noise: 0.1,
    grade_noise: 0.15,
    cost_noise: 0.15,
    time_noise: 0.15,
    accuracy_tolerance: 0.1,
    grade_tolerance: 0.15,
    cost_tolerance: 1,
    time_tolerance: 0.25,
    round_limit: 0.5,
    agents: 25,
  },
  changes: [],
  models: [
    {
      model: "openai/gpt-6-luna",
      reasoning_efforts: ["none", "low", "medium"],
      input_price: 0.1,
      output_price: 0.5,
    },
  ],
};

function type(name: string, value: string) {
  fireEvent.change(screen.getByLabelText(name), { target: { value } });
}

function save() {
  return screen.getByRole<HTMLButtonElement>("button", {
    name: "Save changes",
  });
}

it("changes settings once they are confirmed", async () => {
  const changed: SettingsView = {
    ...view,
    settings: { ...view.settings, approval_limit: 2000, cost_noise: 0.075 },
    changes: [
      {
        name: "approval_limit",
        old: 1000,
        new: 2000,
        changed_by: "Dana Whitfield",
        changed_at: "2026-12-28T10:00:00+00:00",
      },
    ],
  };
  const routes: Record<string, unknown> = { "GET /api/settings": view };
  const fetched = serve(routes);
  renderAs(dana, <SettingsPage />);
  expect(await screen.findByText("Settings")).toBeDefined();
  expect(save().disabled).toBe(true);
  expect(
    screen.getByLabelText<HTMLInputElement>("Tolerance for accuracy").value,
  ).toBe("10");

  type("Approval limit", "2000");
  type("Noise for cost per claim", "7.5");
  fireEvent.click(save());
  const dialog = screen.getByRole("dialog");
  expect(
    within(dialog)
      .getAllByRole("listitem")
      .map((li) => li.textContent),
  ).toEqual([
    "Approval limit: $1,000.00 to $2,000.00",
    "Noise for cost per claim: 15% to 7.5%",
  ]);
  const sent = () =>
    fetched.mock.calls.filter(([, init]) => init?.method === "PUT");
  expect(sent()).toEqual([]);
  fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
  expect(screen.queryByRole("dialog")).toBeNull();

  fireEvent.click(save());
  routes["PUT /api/settings"] = new Reply(503, { detail: "Try again." });
  fireEvent.click(screen.getByRole("button", { name: "Change settings" }));
  expect(await screen.findByText("Try again.")).toBeDefined();
  routes["PUT /api/settings"] = changed;
  routes["GET /api/settings"] = changed;
  fireEvent.click(screen.getByRole("button", { name: "Change settings" }));
  expect(await screen.findByText("Dana Whitfield")).toBeDefined();
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(JSON.parse(sent().at(-1)?.[1]?.body as string)).toEqual(
    changed.settings,
  );
});

it("says what a setting may be, and won't save one that isn't", async () => {
  serve({ "GET /api/settings": view });
  renderAs(dana, <SettingsPage />);
  await screen.findByText("Settings");
  type("Floor for accuracy", "120");
  type("Claim agents at once in a round's evaluations", "2.5");
  type("Spending limit for each round", "");
  expect(save().disabled).toBe(true);
  for (const message of [
    "Floor for accuracy must be from 0% to 100%.",
    "Claim agents at once in a round's evaluations must be a whole number from 1 to 25.",
    "Spending limit for each round must be from $0.01 to $100.00.",
  ]) {
    expect(screen.getByText(message)).toBeDefined();
  }
});

it("shows the settings read only to a handler who can't change them", async () => {
  serve({ "GET /api/settings": view });
  renderAs(marcus, <SettingsPage />);
  expect(
    await screen.findByText(/You can see these settings but not change them/),
  ).toBeDefined();
  expect(screen.queryByRole("button", { name: "Save changes" })).toBeNull();
  expect(
    screen.getByLabelText<HTMLInputElement>("Approval limit").readOnly,
  ).toBe(true);
  expect(screen.getByText("openai/gpt-6-luna")).toBeDefined();
});

it("remembers the appearance in the browser", async () => {
  serve({ "GET /api/settings": view });
  renderAs(marcus, <SettingsPage />);
  const dark = await screen.findByLabelText<HTMLInputElement>("Dark");
  expect(
    screen.getByLabelText<HTMLInputElement>("Same as the computer").checked,
  ).toBe(true);
  fireEvent.click(dark);
  expect(document.documentElement.dataset.theme).toBe("dark");
  cleanup();
  renderAs(marcus, <SettingsPage />);
  expect((await screen.findByLabelText<HTMLInputElement>("Dark")).checked).toBe(
    true,
  );
});
