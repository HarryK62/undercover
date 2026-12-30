"""A claim a handler sends back: the agent decides it again, with the handler's note."""

import contextlib
import threading
from datetime import UTC, datetime, timedelta

import pytest
from langchain_core.exceptions import ModelRateLimitError
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import update

from agent import api, harness, work
from agent.dispatcher import dispatch
from agent.tests.stubs import calls, claim_graph, decision, timeouts
from agent.tests.test_sign_off import (
    claim,
    held,
    next_node,
    payments,
    resume,
    sign_off,
)
from backend import db
from backend.tests.decisions import body
from backend.tests.making import make_run

NOTE = "The hotel isn't covered."


def send_back(client, note=NOTE):
    sent = client.post("/api/claims/CLM-1003/send-back", json={"note": note})
    assert sent.status_code == 200, sent.text
    return sent.json()


def notes(model):
    """The messages from handlers a stub model was asked to answer."""
    return [text for text in model.seen if "<note>" in text]


def deciding(*decisions, failures=()):
    return calls(*decisions, reply="Decided again.", failures=failures)


def queued():
    """The claims a new dispatch would work."""
    run_id = make_run("dispatch", None, False, 1)["run_id"]
    claims = api.list_run_claims(run_id)
    api.finish_run(run_id, "finished")
    return claims


def test_a_new_decision_within_the_limit_is_paid(api_client):
    saver = InMemorySaver()
    held(saver)
    send_back(api_client)
    model = deciding(decision("approve", 900))
    resume("CLM-1003", claim_graph(model, saver))
    paid = claim(api_client)
    assert (paid["status"], paid["payment"]["amount"]) == ("decided", 900)
    assert payments(api_client) == ["Paid $900.00"]
    # The model gets the note once, with who wrote it and how to treat it.
    (told,) = notes(model)
    assert told.startswith("Dana Whitfield, a claims handler, read your decision to ")
    assert "approve this claim with a payout of $3,750.00" in told
    assert f"<note>\n{NOTE}\n</note>" in told
    assert "against the policy wording and the claims manual" in told
    # It carries on in the same attempt, so it has what it read before.
    assert paid["attempts"] == 1


def test_a_new_decision_over_the_limit_waits_again(api_client):
    saver = InMemorySaver()
    held(saver)
    send_back(api_client)
    graph = claim_graph(deciding(decision("approve", 2000)), saver)
    resume("CLM-1003", graph)
    assert claim(api_client)["status"] == "awaiting_signoff"
    assert next_node(graph, api_client) == ("sign_off",)

    send_back(api_client, "Still too much.")
    model = deciding(decision("approve", 1500))
    again = claim_graph(model, saver)
    resume("CLM-1003", again)
    (told,) = notes(model)
    assert "Still too much." in told
    assert NOTE not in told
    sign_off(api_client)
    resume("CLM-1003", again)
    assert claim(api_client)["payment"]["amount"] == 1500
    assert next_node(again, api_client) == ()


def test_an_approval_without_a_new_calculation_is_refused(api_client):
    saver = InMemorySaver()
    held(saver)
    send_back(api_client)
    model = deciding(decision("approve", 3750), decision("refer", 0))
    model.calculates = False
    resume("CLM-1003", claim_graph(model, saver))
    steps = api_client.get("/api/claims/CLM-1003/steps").json()
    assert "calculat" in next(s["content"] for s in steps if s["kind"] == "refusal")
    assert claim(api_client)["decision"]["decision"] == "refer"


def test_the_model_has_its_calls_again(api_client, monkeypatch):
    # Two calls for the first decision, then two more after the note.
    monkeypatch.setattr(harness, "CLAIM_MODEL_CALLS", 2)
    saver = InMemorySaver()
    held(saver)
    send_back(api_client)
    resume("CLM-1003", claim_graph(deciding(decision("decline", 0)), saver))
    assert claim(api_client)["decision"]["decision"] == "decline"


def test_the_text_the_model_reads_leaves_out_what_was_sent_back(api_client):
    saver = InMemorySaver()
    held(saver)
    send_back(api_client)
    model = deciding(("get_claim", {}), decision("decline", 0))
    resume("CLM-1003", claim_graph(model, saver))
    read = next(text for text in model.seen if '"claim_id": "CLM-1003"' in text)
    assert "sent_back_id" not in read
    assert NOTE not in read


def test_a_dispatch_works_a_send_back_the_agent_never_received(api_client, told):
    saver = InMemorySaver()
    held(saver)
    send_back(api_client)
    assert told == ["CLM-1003"]
    assert "CLM-1003" in queued()
    model = deciding(decision("approve", 900))
    graph = claim_graph(model, saver)
    assert dispatch(lambda: graph, 1, None, ["CLM-1003"])
    assert len(notes(model)) == 1
    assert claim(api_client)["payment"]["amount"] == 900


def test_a_send_back_whose_progress_is_lost_starts_again_with_the_note(api_client):
    held(InMemorySaver())
    send_back(api_client)
    model = deciding(decision("approve", 900))
    harness.work_claim("CLM-1003", claim_graph(model, InMemorySaver()), None)
    assert NOTE in model.seen[0]
    assert model.seen[0].startswith("Please work claim CLM-1003.")
    assert claim(api_client)["payment"]["amount"] == 900


def test_the_resume_or_a_dispatch_gets_the_claim(api_client):
    saver = InMemorySaver()
    graph, _ = held(saver)
    send_back(api_client)
    taken = harness.answered("CLM-1003", graph)
    # Taken by the resume, so a dispatch that had listed it skips it.
    never = calls(reply="Never asked.")
    skipped = harness.work_claim("CLM-1003", claim_graph(never, saver), None)
    assert skipped.line == "CLM-1003: skipped"
    assert never.seen == []
    assert claim(api_client)["status"] == "in_progress"
    assert "CLM-1003" not in queued()

    # Quiet for five minutes, it is the next dispatch's, and still has its note.
    then = datetime.now(UTC) - timedelta(seconds=db.QUIET + 1)
    with db.session() as database:
        database.execute(
            update(db.claims)
            .where(db.claims.c.claim_id == taken["claim_id"])
            .values(heard_at=then.isoformat(timespec="milliseconds"))
        )
    assert "CLM-1003" in queued()
    model = deciding(decision("decline", 0))
    harness.work_claim("CLM-1003", claim_graph(model, saver), None)
    assert len(notes(model)) == 1
    assert claim(api_client)["status"] == "decided"


def test_a_resume_that_loses_the_claim_is_refused(api_client, monkeypatch):
    graph, _ = held(InMemorySaver())
    send_back(api_client)
    api.take_claim("CLM-1003", resuming=False)
    with pytest.raises(harness.CantResume, match="no answer from a handler"):
        harness.answered("CLM-1003", graph)
    # As if a dispatch took it just after the resume had read it.
    late = {**api.get_claim("CLM-1003"), "status": "sent_back"}
    monkeypatch.setattr(api, "get_claim", lambda _: late)
    with pytest.raises(harness.CantResume, match="can't be taken"):
        harness.answered("CLM-1003", graph)


def test_a_resume_waits_for_a_busy_provider_and_is_heard(api_client, monkeypatch):
    heard, spoke = [], threading.Event()
    real = api.claim_heard

    def listen(claim_id):
        real(claim_id)
        heard.append(claim_id)
        spoke.set()

    monkeypatch.setattr(api, "claim_heard", listen)
    monkeypatch.setattr(work, "SPEAK_EVERY", 0.01)
    saver = InMemorySaver()
    held(saver)
    send_back(api_client)

    class Waiting(list):
        """The provider is busy once, until the backend has heard from the resume."""

        def pop(self, *args):
            assert spoke.wait(5)
            return super().pop(*args)

    model = deciding(decision("approve", 900))
    model.failures = Waiting([ModelRateLimitError("Busy")])
    resume("CLM-1003", claim_graph(model, saver))
    assert claim(api_client)["payment"]["amount"] == 900
    assert set(heard) == {"CLM-1003"}


def test_a_word_the_backend_misses_doesnt_stop_the_work(caplog):
    tried = threading.Event()

    def down():
        tried.set()
        raise api.Refused("The backend is down", 503)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(work, "SPEAK_EVERY", 0.01)
        with work.heard(down):
            assert tried.wait(5)
    assert "wasn't told of work going on" in caplog.text


# The three cases the brief doesn't cover.


def test_a_send_back_before_the_agents_last_reply_waits_for_a_dispatch(
    api_client, monkeypatch
):
    real, refused = api.record_decision, []

    def sent_back_at_once(**arguments):
        made = real(**arguments)
        monkeypatch.setattr(api, "record_decision", real)
        send_back(api_client)
        with contextlib.suppress(harness.CantResume):
            harness.answered("CLM-1003", graphs[0])
            refused.append("no")
        return made

    monkeypatch.setattr(api, "record_decision", sent_back_at_once)
    saver = InMemorySaver()
    graphs = [claim_graph(calls(decision("approve", 3750), reply="Approved."), saver)]
    result = harness.work_claim("CLM-1003", graphs[0], None)
    assert (result.line, result.status) == (
        "CLM-1003: sent back by a handler",
        "sent_back",
    )
    assert refused == []
    assert next_node(graphs[0], api_client) == ("sign_off",)
    model = deciding(decision("approve", 900))
    harness.work_claim("CLM-1003", claim_graph(model, saver), None)
    assert len(notes(model)) == 1
    assert claim(api_client)["payment"]["amount"] == 900


def test_a_failure_after_a_note_starts_again_with_every_note(api_client):
    saver = InMemorySaver()
    held(saver)
    send_back(api_client)
    resume("CLM-1003", claim_graph(deciding(decision("approve", 2000)), saver))
    send_back(api_client, "Still too much.")
    # The attempt after the second note fails, and the resume tries once more.
    model = deciding(decision("approve", 900), failures=timeouts(harness.RETRIES + 1))
    resume("CLM-1003", claim_graph(model, saver))
    paid = claim(api_client)
    assert (paid["attempts"], paid["payment"]["amount"]) == (2, 900)
    first = model.seen[harness.RETRIES + 1]
    assert first.startswith("Please work claim CLM-1003.")
    assert first.index(NOTE) < first.index("Still too much.")


def test_a_note_reaches_a_claim_whose_work_failed_before_it_paused(
    api_client, monkeypatch
):
    # The agent stopped between the decision and the pause.
    saver = InMemorySaver()
    stopping = calls(decision("approve", 3750), reply="Approved.")
    stopping.stop_at = 2
    with pytest.raises(KeyboardInterrupt):
        harness.work_claim("CLM-1003", claim_graph(stopping, saver), None)
    send_back(api_client)
    model = deciding(decision("approve", 900))
    harness.work_claim("CLM-1003", claim_graph(model, saver), None)
    assert len(notes(model)) == 1
    assert claim(api_client)["payment"]["amount"] == 900


def test_work_that_is_ending_leaves_a_claim_another_took(api_client):
    # Sent back and taken by a resume elsewhere, as this attempt ends without failing.
    held(InMemorySaver())

    def taken_elsewhere():
        send_back(api_client)
        api.take_claim("CLM-1003", resuming=True)

    result = harness.attempt("CLM-1003", taken_elsewhere, None)
    assert result.status == "in_progress"
    now = claim(api_client)
    assert (now["status"], now["attempts"]) == ("in_progress", 1)
    steps = api_client.get("/api/claims/CLM-1003/steps").json()
    assert "error" not in {s["kind"] for s in steps}


def test_a_second_agent_that_starts_a_claim_late_skips_it(api_client, monkeypatch):
    read = api.get_claim("CLM-1001")
    api.start_claim("CLM-1001")
    monkeypatch.setattr(api, "get_claim", lambda _: read)
    never = calls(reply="Never asked.")
    graph = claim_graph(never, InMemorySaver())
    assert harness.work_claim("CLM-1001", graph, None).line == "CLM-1001: skipped"
    assert never.seen == []


def test_the_decision_after_a_note_is_checked_as_any_other(api_client):
    saver = InMemorySaver()
    held(saver)
    send_back(api_client)
    api.take_claim("CLM-1003", resuming=True)
    refused = api_client.post(
        "/api/claims/CLM-1003/decision", json=body("approve", 3750)
    )
    assert refused.status_code == 422
