"""The claim agent's configuration and the improver's recipe, both in versions, and the
models the claim agent may use."""

import difflib
import json
import os
import re
from collections.abc import Iterator

from sqlalchemy import Connection, RowMapping, select

from backend import db
from backend.models import (
    AllowedModel,
    Averages,
    ClaimAgent,
    Configuration,
    DiffLine,
    Recipe,
    RecipeDiff,
    Setup,
    Version,
    VersionDiff,
)
from backend.records import Records
from backend.scoring import average

# The documents the claim agent looks up, by the name its tools know them by.
DOCUMENTS = {"policy_wording": "policy wording", "claims_manual": "claims manual"}
HEADING = re.compile(r"^## (\d+\. .+)$", re.MULTILINE)
# Unchanged lines shown around each change.
AROUND = 2


def model_from_environment() -> str | None:
    """The model in MODEL_NAME, for students on a free one. Nothing else is then
    allowed, it costs nothing, and the judge is off."""
    return os.environ.get("MODEL_NAME") or None


def allowed_models(known: Records) -> list[AllowedModel]:
    name = model_from_environment()
    if name:
        return [
            AllowedModel(
                model=name, reasoning_efforts=["default"], input_price=0, output_price=0
            )
        ]
    return [
        AllowedModel.model_validate(model)
        for model in json.loads(known.documents["models"])
    ]


def improver_setup() -> Setup:
    """What the improver runs on. Writing a good change takes more thought than
    deciding a claim."""
    name = model_from_environment()
    if name:
        return Setup(model=name, reasoning_effort="default")
    return Setup(model="openai/gpt-6-luna", reasoning_effort="medium")


def check_setup() -> Setup:
    """What the security check runs on. It is no part of a version, so the improver
    can't change it."""
    name = model_from_environment()
    if name:
        return Setup(model=name, reasoning_effort="default")
    return Setup(model="openai/gpt-6-luna", reasoning_effort="none")


def copilot_setup() -> Setup:
    """What the Copilot runs on. It is no part of a version either."""
    name = model_from_environment()
    if name:
        return Setup(model=name, reasoning_effort="default")
    return Setup(model="openai/gpt-6-luna", reasoning_effort="low")


def as_used(row: RowMapping) -> Configuration:
    """A version with the model it is run on."""
    name = model_from_environment()
    setup = {"model": name, "reasoning_effort": "default"} if name else {}
    return Configuration.model_validate({**row, **setup})


def current(database: Connection) -> Configuration:
    """The latest version kept."""
    c = db.configurations
    row = (
        database.execute(
            select(c).where(c.c.state == "kept").order_by(c.c.version.desc()).limit(1)
        )
        .mappings()
        .one()
    )
    return as_used(row)


def version(database: Connection, number: int) -> Configuration | None:
    c = db.configurations
    row = database.execute(select(c).where(c.c.version == number)).mappings().first()
    return as_used(row) if row else None


def contents(known: Records) -> str:
    """The numbered sections of the policy wording and the claims manual."""
    return "\n\n".join(
        f"## Contents of the {title} (`{name}`)\n\n"
        + "\n".join(HEADING.findall(known.documents[name]))
        for name, title in DOCUMENTS.items()
    )


def claim_agent(known: Records, used: Configuration) -> ClaimAgent:
    return ClaimAgent(**used.model_dump(), contents=contents(known))


def name_of(known: Records, handler_id: str | None) -> str | None:
    return known.handlers[handler_id]["name"] if handler_id else None


def versions(
    database: Connection, known: Records, held_out: dict[int, list[Averages]]
) -> list[Version]:
    """Every version, newest first, with its held-out scores."""
    c = db.configurations
    rows = database.execute(select(c).order_by(c.c.version.desc())).mappings().all()
    now = next(row["version"] for row in rows if row["state"] == "kept")
    return [
        Version.model_validate(
            {
                **row,
                "current": row["version"] == now,
                "held_out": average(held_out.get(row["version"], [])),
                "approved_by": name_of(known, row["approved_by"]),
            }
        )
        for row in rows
    ]


def diff_lines(old: str, new: str) -> list[DiffLine]:
    """The lines that differ between two texts, with a few unchanged ones around them
    and a gap where lines are left out."""

    def lines() -> Iterator[DiffLine]:
        kinds = {"+": "added", "-": "removed", " ": "same"}
        found = difflib.unified_diff(
            old.splitlines(), new.splitlines(), lineterm="", n=AROUND
        )
        # The first two lines name the files, and a line of @@ starts each part.
        for i, line in enumerate(list(found)[2:]):
            if line.startswith("@@"):
                if i > 0:
                    yield DiffLine(kind="gap", text="")
            else:
                yield DiffLine.model_validate(
                    {"kind": kinds[line[0]], "text": line[1:]}
                )

    return list(lines())


def version_diff(database: Connection, number: int) -> VersionDiff | None:
    c = db.configurations
    before = c.alias("before")
    row = (
        database.execute(
            select(
                c,
                before.c.instructions.label("old_instructions"),
                before.c.model.label("old_model"),
                before.c.reasoning_effort.label("old_effort"),
            )
            .select_from(c.outerjoin(before, before.c.version == c.c.based_on))
            .where(c.c.version == number)
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    first = row["based_on"] is None
    return VersionDiff(
        version=number,
        based_on=row["based_on"],
        before=None
        if first
        else Setup(model=row["old_model"], reasoning_effort=row["old_effort"]),
        after=Setup(model=row["model"], reasoning_effort=row["reasoning_effort"]),
        lines=[] if first else diff_lines(row["old_instructions"], row["instructions"]),
    )


def recipes(database: Connection, known: Records) -> list[Recipe]:
    """Every version of the recipe, newest first."""
    table = db.recipes
    rows = database.execute(select(table).order_by(table.c.version.desc())).mappings()
    return [
        Recipe.model_validate(
            {**row, "approved_by": name_of(known, row["approved_by"])}
        )
        for row in rows
    ]


def recipe_diff(database: Connection, number: int) -> RecipeDiff | None:
    """What a version of the recipe changed from the one before it."""
    table = db.recipes
    texts = {
        row.version: row.recipe
        for row in database.execute(
            select(table.c.version, table.c.recipe).where(
                table.c.version.in_((number - 1, number))
            )
        )
    }
    if number not in texts:
        return None
    old = texts.get(number - 1)
    return RecipeDiff(
        version=number,
        based_on=None if old is None else number - 1,
        lines=[] if old is None else diff_lines(old, texts[number]),
    )
