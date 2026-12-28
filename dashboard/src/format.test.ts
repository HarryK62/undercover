import { expect, it } from "vitest";
import { day, label, money, when } from "./format";

it("formats money in US dollars", () => {
  expect(money(1250)).toBe("$1,250.00");
  expect(money(0)).toBe("$0.00");
  expect(money(99.5)).toBe("$99.50");
});

it("turns codes into labels", () => {
  expect(label("trip_delay")).toBe("Trip delay");
  expect(label("pre_existing_waiver")).toBe("Pre existing waiver");
});

it("formats times in UTC", () => {
  expect(when("2026-12-09T03:12:00+00:00")).toBe("Dec 9, 2026, 3:12 AM UTC");
});

it("formats a date with no time", () => {
  expect(day("2026-06-24")).toBe("Jun 24, 2026");
});
