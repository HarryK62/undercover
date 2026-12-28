import pytest

from backend.tests.test_write import decide, pay, started
from backend.tests.tokens import DANA, MARCUS

# The lab's values, and the approval limit from company.json.
FIRST = {
    "approval_limit": 1000,
    "accuracy_floor": 0.6,
    "grade_floor": 1,
    "accuracy_noise": 0.1,
    "grade_noise": 0.15,
    "cost_noise": 0.15,
    "time_noise": 0.15,
    "accuracy_tolerance": 0.1,
    "grade_tolerance": 0.15,
    "cost_tolerance": 1,
    "time_tolerance": 0.25,
    "round_limit": 0.5,
    "agents": 25,
}


def change(client, headers=DANA, **changes):
    return client.put("/api/settings", json=FIRST | changes, headers=headers)


def test_the_settings_start_with_the_labs_values(client):
    view = client.get("/api/settings", headers=DANA).json()
    assert (view["settings"], view["changes"]) == (FIRST, [])


def test_a_change_records_who_made_it_and_when(client):
    changed = change(client, round_limit=0.75, agents=10).json()
    assert changed["settings"] == FIRST | {"round_limit": 0.75, "agents": 10}
    assert changed == client.get("/api/settings", headers=DANA).json()
    assert {(c["name"], c["old"], c["new"]) for c in changed["changes"]} == {
        ("round_limit", 0.5, 0.75),
        ("agents", 25, 10),
    }
    assert {c["changed_by"] for c in changed["changes"]} == {"Dana Whitfield"}
    assert all(c["changed_at"] for c in changed["changes"])
    # Saving the same settings again changes nothing.
    again = change(client, round_limit=0.75, agents=10).json()
    assert again == changed


def test_only_a_senior_handler_changes_a_setting(client):
    refused = change(client, headers=MARCUS, agents=10)
    assert refused.status_code == 403
    assert "Marcus Oyelaran can't do this" in refused.json()["detail"]
    assert client.get("/api/settings", headers=DANA).json()["settings"] == FIRST


@pytest.mark.parametrize(
    "wrong",
    [
        {"accuracy_floor": 1.2},
        {"grade_floor": 3.1},
        {"cost_noise": -0.1},
        {"agents": 0},
        {"agents": 26},
        {"agents": 2.5},
        {"round_limit": 0},
        {"approval_limit": -1},
    ],
)
def test_a_setting_out_of_range_is_refused(client, wrong):
    assert change(client, **wrong).status_code == 422


def test_a_new_limit_applies_to_the_next_decision(client):
    first = started(client, "CLM-1001")
    held = decide(client, first, "approve", 1500).json()
    assert (held["status"], held["needs_sign_off"]) == ("awaiting_signoff", True)
    change(client, approval_limit=2000)
    assert client.get(f"/api/claims/{first}").json() == held
    # Under the new limit, but it was decided under the old one.
    still = pay(client, first, 1500)
    assert (still.status_code, "$1,000.00" in still.text) == (409, True)

    second = started(client, "CLM-1002")
    decided = decide(client, second, "approve", 1500).json()
    assert (decided["status"], decided["needs_sign_off"]) == ("in_progress", False)
    assert pay(client, second, 1500).json()["status"] == "decided"
    # No payment is over today's limit, even one approved before it was lowered.
    third = started(client, "CLM-1003")
    decide(client, third, "approve", 1500)
    change(client, approval_limit=500)
    over = pay(client, third, 1500)
    assert (over.status_code, "$500.00" in over.text) == (403, True)
