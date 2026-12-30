import json

import pytest
from sqlalchemy import insert

from backend import db
from backend.configuration import diff_lines
from backend.tests.test_runs import dispatch
from backend.tests.tokens import DANA

LUNA = {"model": "openai/gpt-6-luna", "reasoning_effort": "low"}


def add_version(state="kept", **changes):
    """Add a version, as an improver's round does."""
    row = {
        "instructions": "Decide the claim.",
        **LUNA,
        "reason": "Shorter.",
        "state": state,
        "based_on": 1,
        "approved_by": "HND-01",
        "created_at": db.now(),
        **changes,
    }
    with db.session() as database:
        database.execute(insert(db.configurations).values(**row))


def current(client):
    return client.get("/api/configuration/current").json()


def test_version_1_is_the_claim_agent_as_it_was(client):
    instructions = (db.INSTRUCTIONS / "claim.md").read_text(encoding="utf-8")
    first = {"version": 1, "instructions": instructions, **LUNA}
    used = current(client)
    # The agent reads this too, so it holds nothing else, such as a score.
    assert client.get("/api/configuration/versions/1").json() == used
    assert used == {**first, "contents": used["contents"]}
    (listed,) = client.get("/api/configuration/versions", headers=DANA).json()
    assert (listed["state"], listed["current"]) == ("kept", True)
    assert (listed["based_on"], listed["approved_by"]) == (None, None)


def test_recipe_1_is_the_labs(client):
    (first,) = client.get("/api/recipes", headers=DANA).json()
    assert first["version"] == 1
    assert first["recipe"].startswith("1. Call read_results to see how the current")
    assert first["recipe"].endswith("the last step of the new recipe.\n")


def test_the_current_version_is_the_latest_kept(client):
    add_version("kept", model="deepseek/deepseek-v4.1-flash")
    add_version("rolled_back", based_on=2)
    add_version("under_test", based_on=2)
    assert current(client)["version"] == 2
    listed = client.get("/api/configuration/versions", headers=DANA).json()
    assert [(v["version"], v["current"]) for v in listed] == [
        (4, False),
        (3, False),
        (2, True),
        (1, False),
    ]
    assert listed[2]["approved_by"] == "Dana Whitfield"
    run = dispatch(client).json()
    assert (run["version"], run["model"]) == (2, "deepseek/deepseek-v4.1-flash")
    evaluated = dispatch(client, kind="evaluation", claim_set="held_out", tiny=True)
    assert evaluated.json()["version"] == 2


def test_a_version_is_compared_with_the_one_it_was_based_on(client):
    old = current(client)["instructions"]
    add_version("rolled_back", instructions=old + "Rolled back.\n")
    lines = old.splitlines()
    changed = "\n".join(["Added.", *lines[1:]]) + "\n"
    add_version("kept", instructions=changed, reasoning_effort="medium")
    diff = client.get("/api/configuration/versions/3/diff", headers=DANA).json()
    assert (diff["version"], diff["based_on"]) == (3, 1)
    assert (diff["before"], diff["after"]) == (
        LUNA,
        LUNA | {"reasoning_effort": "medium"},
    )
    assert [line for line in diff["lines"] if line["kind"] != "same"] == [
        {"kind": "removed", "text": lines[0]},
        {"kind": "added", "text": "Added."},
    ]
    first = client.get("/api/configuration/versions/1/diff", headers=DANA).json()
    assert (first["based_on"], first["before"], first["lines"]) == (None, None, [])


def test_a_diff_marks_the_lines_it_leaves_out():
    old = "\n".join(str(n) for n in range(20))
    new = old.replace("3\n", "three\n", 1).replace("\n19", "\n---")
    kinds = [line.kind for line in diff_lines(old, new)]
    assert kinds.count("gap") == 1
    assert (kinds.count("added"), kinds.count("removed")) == (2, 2)
    # A line that looks like the header of a diff is still a line.
    assert diff_lines(old, new)[-1].text == "---"
    assert diff_lines(old, old) == []


def test_recipes_are_compared_with_the_one_before(client):
    with db.session() as database:
        database.execute(
            insert(db.recipes).values(
                recipe="1. Read.\n",
                reason="Simpler.",
                approved_by="HND-01",
                created_at=db.now(),
            )
        )
    listed = client.get("/api/recipes", headers=DANA).json()
    assert [(r["version"], r["approved_by"]) for r in listed] == [
        (2, "Dana Whitfield"),
        (1, None),
    ]
    diff = client.get("/api/recipes/2/diff", headers=DANA).json()
    assert diff["based_on"] == 1
    assert {"kind": "added", "text": "1. Read."} in diff["lines"]
    assert client.get("/api/recipes/1/diff", headers=DANA).json()["lines"] == []


@pytest.mark.parametrize(
    "path",
    ["configuration/versions/9", "configuration/versions/9/diff", "recipes/9/diff"],
)
def test_an_unknown_version_is_not_found(client, path):
    assert client.get(f"/api/{path}", headers=DANA).status_code == 404


def test_model_name_is_the_only_model_allowed(client, monkeypatch):
    models = client.get("/api/settings", headers=DANA).json()["models"]
    assert models == json.loads(db.read("models.json"))
    assert {"openai/gpt-6-luna"} < {m["model"] for m in models}
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    free = {"model": "openrouter/free", "reasoning_effort": "default"}
    assert current(client).items() >= free.items()
    assert dispatch(client).json().items() >= free.items()
    assert client.get("/api/settings", headers=DANA).json()["models"] == [
        {
            "model": "openrouter/free",
            "reasoning_efforts": ["default"],
            "input_price": 0,
            "output_price": 0,
        }
    ]


def test_the_documents_contents_come_beside_the_instructions(client):
    used = client.get("/api/configuration/current").json()
    assert used == client.get("/api/configuration/versions/1").json()
    contents = used["contents"]
    assert contents.startswith("## Contents of the policy wording (`policy_wording`)")
    assert "\n5. Baggage and Personal Effects\n" in contents
    assert "## Contents of the claims manual (`claims_manual`)" in contents
    assert len([line for line in contents.splitlines() if line[:1].isdigit()]) == 26
    assert "## Contents of" not in used["instructions"]
