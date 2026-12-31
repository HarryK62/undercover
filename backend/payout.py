"""UnderCover's payout rules for an approved claim, from labs/week2day1_payout.py.

The rules come from section 10 of the policy wording, the plan limits in
context/plans.yaml and sections 6, 7 and 10 of the claims manual.
"""

from math import ceil, inf
from typing import Any

from backend.models import (
    AmendableLine,
    Benefit,
    Calculation,
    Line,
    Payout,
    PayoutStep,
)

CASH_LIMIT = 100.0
HOTEL_NIGHT_LIMIT = 350.0

# The deductions, as a calculation words them.
DEDUCTIBLE = "Less the deductible"
OVER_MAXIMUM = "Less the amount over the maximum of"

BENEFIT_MAXIMUM: dict[Benefit, str] = {
    "trip_cancellation": "trip_cancellation_max",
    "trip_interruption": "trip_cancellation_max",
    "trip_delay": "trip_delay_max",
    "baggage_delay": "baggage_delay_max",
    "baggage": "baggage_max",
    "passport": "passport_max",
    "emergency_medical": "emergency_medical_max",
}


class Rules:
    """What the rules read: the plans, add-ons, company settings and approval limit."""

    def __init__(
        self, plans: dict[str, Any], company: dict[str, Any], approval_limit: float
    ) -> None:
        self.plans = {plan["plan"]: plan for plan in plans["plans"]}
        add_ons = {add_on["add_on"]: add_on for add_on in plans["add_ons"]}
        self.electronics_plus_limit = add_ons["electronics_plus"][
            "electronics_per_item_limit"
        ]
        self.deductible_benefits = plans["deductible_applies_to"]
        self.approval_limit = approval_limit
        self.meal_allowance = company["meal_allowance_without_receipts"]["amount"]


def step(description: str, amount: float) -> PayoutStep:
    """Make one line of the calculation, rounded to the cent."""
    return PayoutStep(step=description, amount=round(amount, 2))


def limit_for(line: Line, policy: dict[str, Any], rules: Rules) -> float:
    """Return the most UnderCover pays for one line, or infinity for no limit."""
    plan = rules.plans[policy["plan"]]
    travelers = len(policy["travelers"])
    match line.kind:
        case "item":
            return plan["per_item_limit"] * line.quantity
        case "electronics":
            per_item = (
                rules.electronics_plus_limit
                if "electronics_plus" in policy["add_ons"]
                else plan["per_item_limit"]
            )
            return per_item * line.quantity
        case "hotel":
            return HOTEL_NIGHT_LIMIT * ceil(travelers / 2) * line.nights
        case "meals_without_receipts":
            return rules.meal_allowance * travelers * ceil(line.hours / 24)
        case _:
            return inf


def eligible_amount(line: Line, policy: dict[str, Any], rules: Rules) -> PayoutStep:
    """Return the amount claimed on one line, or its limit if that is lower."""
    limit = limit_for(line, policy, rules)
    if line.amount > limit:
        return step(f"{line.description}, limited to ${limit:,.2f}", limit)
    return step(line.description, line.amount)


def benefit_maximum(policy: dict[str, Any], benefit: Benefit, rules: Rules) -> float:
    """Return the plan's maximum for a benefit; for cancellation and interruption,
    no more than the trip cost."""
    maximum = rules.plans[policy["plan"]][BENEFIT_MAXIMUM[benefit]]
    if benefit in {"trip_cancellation", "trip_interruption"}:
        return min(maximum, policy["trip"]["trip_cost"])
    return maximum


def calculate(
    policy: dict[str, Any],
    benefit: Benefit,
    lines: list[Line],
    paid_by_others: float,
    rules: Rules,
) -> Payout:
    """Work out the payout on an approved claim, following section 10 of the wording."""
    calculation = [
        eligible_amount(line, policy, rules) for line in lines if line.kind != "cash"
    ]
    cash = sum(line.amount for line in lines if line.kind == "cash")
    if cash:
        calculation.append(
            step(f"Cash, up to ${CASH_LIMIT:,.0f} in all", min(cash, CASH_LIMIT))
        )
    total = sum(entry.amount for entry in calculation)

    if paid_by_others:
        calculation.append(
            step("Less what others have paid or refunded", -paid_by_others)
        )
        total -= paid_by_others

    if benefit in rules.deductible_benefits and total > 0:
        deductible = min(rules.plans[policy["plan"]]["deductible"], total)
        if deductible:
            calculation.append(step(DEDUCTIBLE, -deductible))
            total -= deductible

    maximum = benefit_maximum(policy, benefit, rules)
    if total > maximum:
        calculation.append(step(f"{OVER_MAXIMUM} ${maximum:,.0f}", maximum - total))
        total = maximum

    if total < 0:
        calculation.append(step("Nothing is left to pay", -total))
        total = 0.0

    payout = round(total, 2)
    return Payout(
        calculation=calculation,
        payout=payout,
        needs_sign_off=payout > rules.approval_limit,
    )


def amendable_lines(calculation: Calculation) -> list[AmendableLine]:
    """The amounts a calculation covers, numbered from 1. Only a deduction is below
    zero."""
    covered = [entry for entry in calculation.lines if entry.amount >= 0]
    return [
        AmendableLine(line=i, **entry.model_dump())
        for i, entry in enumerate(covered, start=1)
    ]


def amend(calculation: Calculation, amounts: dict[int, float]) -> Calculation:
    """Work out a calculation again with some of its lines lowered. Its lines already
    keep to their limits, so lower amounts do too. The deductions come off as before,
    and the maximum still holds."""
    lines: list[PayoutStep] = []
    for entry in amendable_lines(calculation):
        now = amounts.get(entry.line, entry.amount)
        said = entry.step
        if now == 0 < entry.amount:
            said += f", ${entry.amount:,.2f} left out"
        elif now < entry.amount:
            said += f", lowered from ${entry.amount:,.2f}"
        lines.append(step(said, now))
    total = sum(entry.amount for entry in lines)
    for entry in calculation.lines:
        if entry.amount >= 0:
            continue
        less = entry.amount
        if entry.step.startswith(OVER_MAXIMUM):
            # The maximum is what the calculation paid.
            less = min(calculation.payout - total, 0)
        if less:
            lines.append(step(entry.step, less))
            total += less
    return Calculation(lines=lines, payout=round(max(total, 0), 2))
