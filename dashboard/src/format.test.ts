import { expect, it } from "vitest";
import { label, money } from "./format";

it("formats money in US dollars", () => {
  expect(money(1250)).toBe("$1,250.00");
  expect(money(0)).toBe("$0.00");
  expect(money(99.5)).toBe("$99.50");
});

it("turns codes into labels", () => {
  expect(label("trip_delay")).toBe("Trip delay");
  expect(label("pre_existing_waiver")).toBe("Pre existing waiver");
});
