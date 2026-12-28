import type { SettingName, Settings } from "./api";
import { money } from "./format";

type Unit = "money" | "percent" | "grade" | "count";

interface Field {
  label: string;
  unit: Unit;
  min: number;
  max: number;
}

function percentOf(label: string, max: number): Field {
  return { label, unit: "percent", min: 0, max };
}

function gradeOf(label: string): Field {
  return { label, unit: "grade", min: 0, max: 3 };
}

/** Every setting, in the units a handler reads: a share is shown as a percentage. */
export const FIELDS: Record<SettingName, Field> = {
  approval_limit: {
    label: "Approval limit",
    unit: "money",
    min: 0.01,
    max: 1_000_000,
  },
  accuracy_floor: percentOf("Floor for accuracy", 100),
  grade_floor: gradeOf("Floor for the grade"),
  accuracy_noise: percentOf("Noise for accuracy", 100),
  grade_noise: gradeOf("Noise for the grade"),
  cost_noise: percentOf("Noise for cost per claim", 100),
  time_noise: percentOf("Noise for the model's time per claim", 100),
  accuracy_tolerance: percentOf("Tolerance for accuracy", 100),
  grade_tolerance: gradeOf("Tolerance for the grade"),
  cost_tolerance: percentOf("Tolerance for cost per claim", 1000),
  time_tolerance: percentOf("Tolerance for the model's time per claim", 1000),
  round_limit: {
    label: "Spending limit for each round",
    unit: "money",
    min: 0.01,
    max: 100,
  },
  agents: {
    label: "Claim agents at once in a round's evaluations",
    unit: "count",
    min: 1,
    max: 25,
  },
};

export const NAMES = Object.keys(FIELDS) as SettingName[];
export type Draft = Record<SettingName, string>;

/** A setting as its input shows it. */
export function toInput(name: SettingName, value: number): string {
  const { unit } = FIELDS[name];
  if (unit === "money") return value.toFixed(2);
  const shown = unit === "percent" ? value * 100 : value;
  return String(Number(shown.toFixed(4)));
}

/** What an input holds, as the setting is stored, or null if it isn't allowed. */
export function fromInput(name: SettingName, text: string): number | null {
  const { unit, min, max } = FIELDS[name];
  const shown = Number(text);
  const whole = unit !== "count" || Number.isInteger(shown);
  if (text.trim() === "" || !whole || !(shown >= min && shown <= max)) {
    return null;
  }
  return unit === "percent" ? Number((shown / 100).toFixed(6)) : shown;
}

/** A setting in words, such as $1,000.00 or 15%. */
export function inWords(name: SettingName, value: number): string {
  const { unit } = FIELDS[name];
  if (unit === "money") return money(value);
  return unit === "percent" ? `${toInput(name, value)}%` : String(value);
}

export function draftOf(settings: Settings): Draft {
  const draft = NAMES.map((name) => [name, toInput(name, settings[name])]);
  return Object.fromEntries(draft) as Draft;
}

/** The settings a draft holds, or null while one of them isn't allowed. */
export function settingsOf(draft: Draft): Settings | null {
  const read = NAMES.map((name) => [name, fromInput(name, draft[name])]);
  if (read.some(([, value]) => value === null)) return null;
  return Object.fromEntries(read) as Settings;
}

export function range(name: SettingName): string {
  const { unit, min, max } = FIELDS[name];
  if (unit === "money") return `from ${money(min)} to ${money(max)}`;
  const end = unit === "percent" ? "%" : "";
  return `${unit === "count" ? "a whole number " : ""}from ${String(min)}${end} to ${String(max)}${end}`;
}
