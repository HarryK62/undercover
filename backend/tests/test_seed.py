import httpx
import pytest
from sqlalchemy import text

from backend import db, seed
from backend.tests.evaluations import evaluate
from backend.tests.tokens import DANA


@pytest.fixture(autouse=True)
def nothing_running(monkeypatch):
    """Whatever is running on this computer, the tests find nothing."""

    def refused(url, timeout):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(seed.httpx, "get", refused)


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


def saved_files():
    return sorted((db.ROOT / "saved_tests").glob("*"))


def test_a_reset_starts_again_and_writes_no_file(used, monkeypatch, capsys):
    before = saved_files()
    answer(monkeypatch, " Reset ")
    seed.command([])
    assert saved_files() == before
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
    assert "26 claims waiting" in shown


@pytest.mark.parametrize("reply", ["", "yes", "no"])
def test_any_other_answer_deletes_nothing(used, monkeypatch, reply):
    answer(monkeypatch, reply)
    with pytest.raises(SystemExit, match="Nothing was deleted"):
        seed.command([])
    assert evaluations(used) == 1


def test_with_nobody_to_ask_nothing_is_deleted(used, monkeypatch):
    def closed(_):
        raise EOFError

    monkeypatch.setattr("builtins.input", closed)
    with pytest.raises(SystemExit, match="Nothing was deleted"):
        seed.command([])
    assert evaluations(used) == 1


def test_yes_doesnt_ask(used, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("It asked"))
    seed.command(["--yes"])
    assert evaluations(used) == 0


def test_there_is_no_option_to_save(used):
    with pytest.raises(SystemExit):
        seed.command(["--yes", "--no-save"])
    assert evaluations(used) == 1


@pytest.mark.parametrize("slow", [False, True])
@pytest.mark.parametrize(("port", "part"), [(8080, "agent"), (8081, "Copilot")])
def test_it_refuses_while_the_app_is_running(used, monkeypatch, slow, port, part):
    def reply(url, timeout):
        if f":{port}/" not in url:
            raise httpx.ConnectError("refused")
        if slow:
            raise httpx.ReadTimeout("busy")
        return httpx.Response(200)

    monkeypatch.setattr(seed.httpx, "get", reply)
    with pytest.raises(SystemExit, match=f"Stop the {part} first"):
        seed.command(["--yes"])
    assert evaluations(used) == 1


def test_tables_from_an_earlier_version_can_be_reset(used):
    with db.session() as database:
        database.execute(text("ALTER TABLE runs RENAME COLUMN judge_cost TO old_cost"))
    seed.command(["--yes"])
    assert evaluations(used) == 0


def test_a_new_database_is_seeded_without_a_question(tmp_path, monkeypatch):
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "new.db"))
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("It asked"))
    seed.command([])


def test_a_reset_that_leaves_something_behind_fails(used, monkeypatch):
    monkeypatch.setattr(db, "reset", lambda: None)
    with pytest.raises(SystemExit, match="isn't a fresh start"):
        seed.command(["--yes"])
