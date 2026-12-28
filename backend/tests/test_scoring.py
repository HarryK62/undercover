import pytest

from backend.scoring import Answer, Scored, answer, is_right, mistake_cost, score

APPROVED = Answer("approve", 420)


@pytest.mark.parametrize(
    ("agent", "handler", "right", "cost"),
    [
        (Answer("approve", 420), APPROVED, True, 0),
        (Answer("approve", 419), APPROVED, True, 1),
        (Answer("approve", 380), APPROVED, False, 40),
        (Answer("approve", 419.10), Answer("approve", 418.10), True, 1),
        (Answer("decline", 0), APPROVED, False, 1500),
        (Answer("decline", 0), Answer("refer", 0), False, 1500),
        (Answer("approve", 2240), Answer("decline", 0), False, 2240),
        (Answer("approve", 90), Answer("refer", 0), False, 90),
        (Answer("refer", 0), APPROVED, False, 50),
        (Answer("refer", 0), Answer("refer", 0), True, 0),
        (Answer("decline", 0), Answer("decline", 0), True, 0),
        (answer(None, None), APPROVED, False, 50),
        (answer(None, None), Answer("refer", 0), True, 0),
    ],
)
def test_a_claims_score(agent, handler, right, cost):
    assert is_right(agent, handler) is right
    assert mistake_cost(agent, handler) == cost


def test_a_whole_evaluation_matches_one_worked_out_by_hand():
    declined = Answer("decline", 0)
    claims = [
        Scored(
            Answer("decline", 0),
            APPROVED,
            cost=0.001,
            seconds=10,
            model_seconds=1,
            grade=3,
        ),
        Scored(
            Answer("approve", 2240),
            declined,
            cost=0.002,
            seconds=20,
            model_seconds=2,
            grade=1,
        ),
        Scored(Answer("refer", 0), APPROVED, cost=0.003, seconds=30, model_seconds=3),
        Scored(
            Answer("approve", 380), APPROVED, cost=0.004, seconds=40, model_seconds=4
        ),
        Scored(
            Answer("approve", 419), APPROVED, cost=0.005, seconds=50, model_seconds=5
        ),
        Scored(answer(None, None), declined, cost=0, seconds=0, model_seconds=0),
        Scored(Answer("decline", 0), declined, cost=0.006, seconds=60, model_seconds=6),
        Scored(
            answer(None, None),
            Answer("refer", 0),
            cost=0.007,
            seconds=30,
            model_seconds=3,
        ),
    ]
    scores = score(claims)
    # Right decisions: 380, 419, the decline and the undecided referral.
    assert scores.decision_accuracy == 4 / 8
    assert scores.accuracy == 3 / 8
    assert scores.cost_of_mistakes == 1500 + 2240 + 50 + 40 + 1 + 50
    assert scores.straight_through == 5 / 8
    assert scores.cost_per_claim == pytest.approx(0.0035)
    assert scores.seconds_per_claim == 30
    assert scores.model_seconds_per_claim == 3
    # The claims not graded are left out.
    assert (scores.grade, scores.graded) == (2, 2)
    # The claims not graded are left out.
    assert (scores.grade, scores.graded) == (2, 2)
