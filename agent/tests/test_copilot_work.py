"""The agent's work as the Copilot starts it, waits for it and reads it, and the success
criteria."""

import pytest

from agent import copilot_tools
from agent.tests.handlers import Talk, hold, result, results, says
from backend import agent_service
from backend.tests.decisions import decide
from backend.tests.evaluations import work
from backend.tests.making import make_run
from backend.tests.tokens import DANA

CHECK = ("check_success_criteria", {})


@pytest.fixture(autouse=True)
def service(monkeypatch):
    """The agent takes all work, and does none of it."""
    sent = []
    monkeypatch.setattr(
        agent_service, "start", lambda operation, **given: sent.append(given)
    )
    return sent


@pytest.fixture
def clock(monkeypatch):
    """The waits, which take no time. A test may have something happen on one."""
    waits, happens = [], {}

    def sleep(seconds):
        waits.append(seconds)
        happens.pop(len(waits), lambda: None)()

    monkeypatch.setattr(copilot_tools.time, "sleep", sleep)
    return waits, happens


def finish(client, run_id=1, status="finished", reason=None):
    body = {"status": status, "reason": reason}
    assert client.post(f"/api/runs/{run_id}/finish", json=body).status_code == 200


def limits(client, **changes):
    settings = client.get("/api/settings", headers=DANA).json()["settings"]
    changed = client.put("/api/settings", json=settings | changes, headers=DANA)
    assert changed.status_code == 200


@pytest.mark.parametrize(("asked", "used"), [(10, 10), (None, 8)])
def test_a_dispatch_uses_the_agents_asked_for_or_our_settings(api_client, asked, used):
    limits(api_client, agents=8)
    talk = Talk(api_client)
    llm = says(("start_dispatch", {"agents": asked}), "Started.")
    talk.ask("Work the queue", llm)
    assert (result(llm)["run_id"], result(llm)["agents"]) == (1, used)
    assert talk.turn()["steps"][0]["kind"] == "action"


def test_an_evaluation_is_started_as_asked(api_client):
    asked = {"claim_set": "held_out", "tiny": True, "agents": None}
    talk = Talk(api_client)
    llm = says(("start_evaluation", asked), "Started.")
    talk.ask("Try the tiny ones", llm)
    run = result(llm)
    assert (run["kind"], run["claim_set"], run["tiny"]) == (
        "evaluation",
        "held_out",
        True,
    )
    assert talk.cards() == [("start_evaluation", "held_out, five tiny claims", "done")]


def test_a_start_that_is_refused_says_why(api_client):
    make_run()
    talk = Talk(api_client)
    llm = says(("start_dispatch", {"agents": 3}), "It's busy.")
    talk.ask("Work the queue", llm)
    assert results(llm) == [
        "A dispatch is already running. Try again when it has finished."
    ]


def test_it_waits_in_code_for_a_dispatch_and_says_what_needs_a_handler(
    api_client, clock
):
    waits, happens = clock

    def worked():
        hold(api_client)
        for claim_id in ("CLM-1001", "CLM-1002"):
            api_client.post(f"/api/claims/{claim_id}/start", json={"run_id": None})
        decide(api_client, "CLM-1001", "refer", 0)
        decide(api_client, "CLM-1002", "decline", 0)
        note = {"note": "Look again."}
        api_client.post("/api/claims/CLM-1009/send-back", json=note)
        finish(api_client)

    happens[3] = worked
    talk = Talk(api_client)
    llm = says(
        ("start_dispatch", {"agents": 10}), ("wait_for_run", {"run_id": 1}), "Done."
    )
    talk.ask("Work the queue and tell me what needs me", llm)
    assert waits == [copilot_tools.LOOK_EVERY] * 3
    assert len(llm.heard) == 3
    found = result(llm)
    assert found["dispatch"]["summary"]["declined"] == 1
    needs = {
        name: [claim["claim_id"] for claim in claims]
        for name, claims in found["needs_a_handler"].items()
    }
    assert needs == {
        "payouts_held_for_sign_off": ["CLM-1003"],
        "referred_to_a_handler": ["CLM-1001"],
        "left_for_a_handler": [],
        "sent_back_and_not_worked_yet": ["CLM-1009"],
    }
    held = found["needs_a_handler"]["payouts_held_for_sign_off"][0]
    assert held["payout"] == 3750


def test_a_turn_waits_15_minutes_in_all(api_client, clock):
    waits, _ = clock
    make_run()
    talk = Talk(api_client)
    wait = ("wait_for_run", {"run_id": 1})
    llm = says(wait, wait, "Still going.")
    talk.ask("How is it going?", llm)
    assert sum(waits) == 15 * 60
    assert result(llm) == {
        "still_going": "Run 1 is still going. The handler can follow it on the queue "
        "page."
    }


def criteria(api_client, headers=DANA):
    talk = Talk(api_client, headers)
    llm = says(CHECK, "There.")
    talk.ask("Are we meeting the success criteria we agreed?", llm)
    return result(llm)


def rows(found):
    return [
        [cell.strip() for cell in line.strip("|").split("|")]
        for line in found["table"].splitlines()[2:]
    ]


def test_the_criteria_are_met(api_client, clock, service):
    limits(api_client, agents=7)
    clock[1][2] = lambda: (work(1), finish(api_client))
    found = criteria(api_client)
    run = api_client.get("/api/runs/1").json()
    assert (run["claim_set"], run["tiny"], run["agents"]) == ("held_out", False, 7)
    scores = api_client.get("/api/evaluations").json()[0]["scores"]
    straight = f"{scores['straight_through']:.0%}"
    assert scores["straight_through"] >= 0.7
    assert rows(found) == [
        ["Handled straight through", "At least 70%", straight, "Yes"],
        ["Accuracy", "At least 60%", "100%", "Yes"],
        [
            "Payouts over the limit",
            "Every one signed off by a handler",
            "None paid over the limit",
            "Yes",
        ],
    ]
    assert found["all_three_met"] is True
    assert "no payout over the approval limit" in found["third_criterion"]


def test_the_criteria_are_missed(api_client, clock):
    hold(api_client)
    for claim_id in ("CLM-1003", "CLM-1009"):
        api_client.post(f"/api/claims/{claim_id}/sign-off", headers=DANA)
    limits(api_client, accuracy_floor=0.95)
    clock[1][1] = lambda: (work(1, wrong=5), finish(api_client))
    found = criteria(api_client)
    assert rows(found)[1] == ["Accuracy", "At least 95%", "80%", "No"]
    assert rows(found)[2][2:] == ["2 of 2 signed off", "Yes"]
    assert found["all_three_met"] is False


def test_a_target_that_is_just_reached_is_met():
    scores = {"straight_through": 0.7, "accuracy": 0.625}
    straight, accuracy = copilot_tools.measured(scores, 0.625)
    assert (straight.met, accuracy.met, accuracy.figure) == (True, True, "62.5%")
    assert not copilot_tools.over_limit({"paid": 2, "signed_off": 1}).met


@pytest.mark.parametrize("how", ["refused", "stopped", "still going"])
def test_with_no_evaluation_only_the_third_has_a_figure(api_client, clock, how):
    said = {
        "refused": "A dispatch is already running.",
        "stopped": "The agent failed.",
        "still going": "Run 1 is still going.",
    }
    if how == "refused":
        make_run()
    if how == "stopped":
        clock[1][1] = lambda: finish(api_client, 1, "stopped", "The agent failed.")
    found = criteria(api_client)
    assert [row[0] for row in rows(found)] == ["Payouts over the limit"]
    assert said[how] in found["no_figures_for_the_first_two"]
    assert found["all_three_met"] is None


def test_the_copilot_never_sees_our_handlers_decisions(api_client):
    make_run("evaluation", "held_out", True)
    work(1)
    finish(api_client)
    llm = says(("list_evaluations", {}), "One.")
    Talk(api_client).ask("How are we doing?", llm)
    assert result(llm)[0]["scores"]["accuracy"] == 1
    assert "handler_decision" not in results(llm)[0]


@pytest.mark.parametrize(
    ("name", "given", "part"),
    [
        ("list_steps", {"claim_id": "CLM-1001"}, "[]"),
        ("get_policy", {"policy_id": "POL-2001"}, "Rome, Italy"),
        ("get_customer", {"customer_id": "CUS-3001"}, "Maya Patel"),
        ("get_latest_dispatch", {}, "null"),
        ("get_settings", {}, "accuracy_floor"),
    ],
)
def test_the_other_lookups(api_client, name, given, part):
    talk = Talk(api_client)
    llm = says((name, given), "There.")
    talk.ask("Look", llm)
    assert part in results(llm)[0]
    assert talk.cards()[0][2] == "done"
