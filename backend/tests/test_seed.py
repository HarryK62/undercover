import json

import httpx
import pytest
from sqlalchemy import text

from backend import db, saved, seed
from backend.tests.evaluations import evaluate
from backend.tests.tokens import DANA


@pytest.fixture(autouse=True)
def nothing_running(monkeypatch):
    """Whatever is running on this computer, the tests find nothing."""

    def refused(url, timeout):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(seed.httpx, "get", refused)


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(saved, "FOLDER", tmp_path / "saved_tests")
    return tmp_path / "saved_tests"


@pytest.fixture
def used(client):
    """A database with an evaluation, a decision in the queue and a changed setting."""
    evaluate(client, "evaluation", tiny=True, wrong=1)
    with db.session() as database:
        database.execute(
            text("UPDATE settings SET value = 0.7 WHERE name = 'accuracy_floor'")
        )
    return client


def answer(monkeypatch, reply):
    monkeypatch.setattr("builtins.input", lambda _: reply)


def evaluations(client):
    return len(client.get("/api/evaluations", headers=DANA).json())


def test_a_reset_saves_the_results_and_starts_again(used, folder, monkeypatch, capsys):
    before = used.get("/api/evaluations", headers=DANA).json()
    answer(monkeypatch, " Reset ")
    seed.command([])
    (path,) = folder.iterdir()
    results = json.loads(path.read_text(encoding="utf-8"))
    (evaluation,) = results["evaluations"]
    assert evaluation["scores"] == before[0]["scores"]
    assert len(evaluation["claims"]) == 5
    assert results["settings"]["accuracy_floor"] == 0.7
    assert len(results["queue"]) == 25
    assert results["versions"][0]["instructions"].startswith("You are")
    assert results["recipes"][0]["version"] == 1
    assert evaluations(used) == 0
    assert (
        used.get("/api/settings", headers=DANA).json()["settings"]["accuracy_floor"]
        == 0.6
    )
    assert {c["status"] for c in used.get("/api/claims", headers=DANA).json()} == {
        "waiting"
    }
    shown = capsys.readouterr().out
    assert "Dispatches and evaluations: 1" in shown
    assert "25 claims waiting" in shown


@pytest.mark.parametrize("reply", ["", "yes", "no"])
def test_any_other_answer_deletes_nothing(used, folder, monkeypatch, reply):
    answer(monkeypatch, reply)
    with pytest.raises(SystemExit, match="Nothing was deleted"):
        seed.command([])
    assert evaluations(used) == 1
    assert not folder.exists()


def test_with_nobody_to_ask_nothing_is_deleted(used, monkeypatch):
    def closed(_):
        raise EOFError

    monkeypatch.setattr("builtins.input", closed)
    with pytest.raises(SystemExit, match="Nothing was deleted"):
        seed.command([])
    assert evaluations(used) == 1


def test_yes_doesnt_ask_and_no_save_leaves_no_file(used, folder, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("It asked"))
    seed.command(["--yes", "--no-save"])
    assert evaluations(used) == 0
    assert not folder.exists()


@pytest.mark.parametrize("slow", [False, True])
def test_it_refuses_while_the_app_is_running(used, monkeypatch, slow):
    def reply(url, timeout):
        if ":8000" in url:
            raise httpx.ConnectError("refused")
        if slow:
            raise httpx.ReadTimeout("busy")
        return httpx.Response(200)

    monkeypatch.setattr(seed.httpx, "get", reply)
    with pytest.raises(SystemExit, match="Stop the agent's service first"):
        seed.command(["--yes"])
    assert evaluations(used) == 1


def test_results_that_cant_be_read_are_not_deleted(used, folder):
    """As when the tables are from an earlier version of the code."""
    with db.session() as database:
        database.execute(text("ALTER TABLE runs RENAME COLUMN judge_cost TO old_cost"))
    with pytest.raises(SystemExit, match="Nothing was deleted"):
        seed.command(["--yes"])
    with db.session() as database:
        assert database.execute(text("SELECT count(*) FROM runs")).scalar() == 1
    seed.command(["--yes", "--no-save"])
    assert evaluations(used) == 0
    assert not folder.exists()


def test_a_new_database_is_seeded_without_a_question(tmp_path, monkeypatch, folder):
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "new.db"))
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("It asked"))
    seed.command([])
    assert not folder.exists()


def test_a_reset_that_leaves_something_behind_fails(used, monkeypatch):
    monkeypatch.setattr(db, "reset", lambda: None)
    with pytest.raises(SystemExit, match="isn't a fresh start"):
        seed.command(["--yes"])
