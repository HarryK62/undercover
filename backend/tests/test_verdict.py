import pytest

from backend.models import Averages, Settings
from backend.verdict import keep_or_roll_back

# Our team's rule, as the round's settings hold it.
RULE = Settings(
    approval_limit=1000,
    accuracy_floor=0.6,
    grade_floor=1.0,
    accuracy_noise=0.1,
    grade_noise=0.15,
    cost_noise=0.15,
    time_noise=0.15,
    accuracy_tolerance=0.1,
    grade_tolerance=0.15,
    cost_tolerance=1.0,
    time_tolerance=0.25,
    round_limit=0.5,
    agents=25,
)


def scores(accuracy=0.7, grade=1.5, cost=0.001, seconds=10.0):
    return Averages(
        runs=2,
        decision_accuracy=accuracy,
        accuracy=accuracy,
        cost_of_mistakes=0,
        straight_through=1,
        grade=grade,
        cost_per_claim=cost,
        # The whole time, which the rule leaves alone.
        seconds_per_claim=500,
        model_seconds_per_claim=seconds,
    )


@pytest.mark.parametrize(
    ("new", "kept", "why"),
    [
        (
            scores(accuracy=0.84),
            True,
            "It improved by more than the noise: accuracy.",
        ),
        (
            scores(cost=0.0008),
            True,
            "It improved by more than the noise: cost per claim.",
        ),
        (
            scores(grade=1.7, seconds=8),
            True,
            "It improved by more than the noise: the grade, the model's time per "
            "claim.",
        ),
        # In floating point 0.8 is more than 0.7 + 0.1.
        (scores(accuracy=0.8), False, "Nothing improved by more than the noise."),
        (scores(cost=0.00085), False, "Nothing improved by more than the noise."),
        (scores(), False, "Nothing improved by more than the noise."),
        (
            scores(accuracy=0.59, cost=0.0001),
            False,
            "It missed the floor on accuracy.",
        ),
        (
            scores(accuracy=0.5, grade=0.9),
            False,
            "It missed the floor on accuracy and the grade.",
        ),
        # 25% slower is within the tolerance, and a little more isn't.
        (
            scores(accuracy=0.84, seconds=12.5),
            True,
            "It improved by more than the noise: accuracy.",
        ),
        (
            scores(accuracy=0.84, seconds=12.6),
            False,
            "It got worse by more than the tolerance: the model's time per claim.",
        ),
        (
            scores(accuracy=0.84, grade=1.3, cost=0.0021),
            False,
            "It got worse by more than the tolerance: the grade, cost per claim.",
        ),
        # Exactly the tolerance worse is within it.
        (
            scores(accuracy=0.6, cost=0.0005),
            True,
            "It improved by more than the noise: cost per claim.",
        ),
    ],
)
def test_the_rule(new, kept, why):
    assert keep_or_roll_back(new, scores(), RULE) == (kept, why)
