import type { APIRequestContext } from "@playwright/test";
import { expect } from "@playwright/test";

export interface Asked {
  decision: string;
  payout: number;
  reason: string;
  section: string;
}

interface Worked {
  payout: number;
}

/** More than any deductible, and well within each plan's maximum. */
const PLENTY = 10_000;

async function calculate(
  request: APIRequestContext,
  claim: string,
  amount: number,
): Promise<number> {
  const line = {
    description: "What is covered",
    amount,
    quantity: 1,
    kind: "expense",
    nights: 0,
    hours: 0,
  };
  const reply = await request.post(`${claim}/payout`, {
    data: { benefit: "emergency_medical", lines: [line], paid_by_others: 0 },
  });
  return ((await reply.json()) as Worked).payout;
}

/** Record a decision as the agent does. An approval needs a calculation with its
 * payout: a medical bill for the payout and the plan's deductible gives any. */
export async function decide(
  request: APIRequestContext,
  claim: string,
  asked: Asked,
) {
  if (asked.decision === "approve") {
    const deductible = PLENTY - (await calculate(request, claim, PLENTY));
    await calculate(request, claim, asked.payout + deductible);
  }
  const decided = await request.post(`${claim}/decision`, {
    data: { ...asked, decided_by: "UnderCover Agent, version 1" },
  });
  expect(decided.ok(), await decided.text()).toBe(true);
}
