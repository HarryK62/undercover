"""The rule that keeps a new version of the claim agent or rolls it back, from our
team's lab (`labs/week2day5.ipynb`). It reads two versions' held-out scores and a
round's settings, and nothing else."""

from backend.models import Averages, Settings

# Compared as they're written: in floating point 0.7 + 0.1 is less than 0.8, which would
# count a gain of exactly the noise as more than it.
PLACES = 9


def more(new: float, old: float) -> bool:
    return round(new, PLACES) > round(old, PLACES)


def compare(
    new: Averages, old: Averages, rule: Settings
) -> tuple[list[str], list[str]]:
    """Which measures got better by more than the noise, and which got worse by more
    than the tolerance. Accuracy and the grade are compared as a difference, cost and
    the model's time as a share of the old value."""
    better, worse = [], []
    for name, now, then, noise, tolerance in (
        (
            "accuracy",
            new.accuracy,
            old.accuracy,
            rule.accuracy_noise,
            rule.accuracy_tolerance,
        ),
        ("the grade", new.grade, old.grade, rule.grade_noise, rule.grade_tolerance),
    ):
        if more(now, then + noise):
            better.append(name)
        if more(then - tolerance, now):
            worse.append(name)
    for name, now, then, noise, tolerance in (
        (
            "cost per claim",
            new.cost_per_claim,
            old.cost_per_claim,
            rule.cost_noise,
            rule.cost_tolerance,
        ),
        (
            "the model's time per claim",
            new.model_seconds_per_claim,
            old.model_seconds_per_claim,
            rule.time_noise,
            rule.time_tolerance,
        ),
    ):
        if more(then * (1 - noise), now):
            better.append(name)
        if more(now, then * (1 + tolerance)):
            worse.append(name)
    return better, worse


def keep_or_roll_back(new: Averages, old: Averages, rule: Settings) -> tuple[bool, str]:
    """Whether to keep a new version, from the averages of both versions' held-out
    evaluations, and why."""
    missed = [
        name
        for name, value, floor in (
            ("accuracy", new.accuracy, rule.accuracy_floor),
            ("the grade", new.grade, rule.grade_floor),
        )
        if more(floor, value)
    ]
    better, worse = compare(new, old, rule)
    if missed:
        return False, f"It missed the floor on {' and '.join(missed)}."
    if worse:
        return False, f"It got worse by more than the tolerance: {', '.join(worse)}."
    if not better:
        return False, "Nothing improved by more than the noise."
    return True, f"It improved by more than the noise: {', '.join(better)}."
