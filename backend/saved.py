"""Saves the results of a set of tests to a file, before a reset deletes them."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi.encoders import jsonable_encoder
from sqlalchemy import Connection, select

from backend import configuration, db, main, records, rounds, routes, runs, settings

FOLDER = Path(__file__).parents[1] / "saved_tests"


def results(database: Connection) -> dict[str, Any]:
    """The settings, the queue, and every evaluation, round, version and recipe."""
    known = records.load(database)
    evaluations = [
        runs.evaluation(database, each.run_id)
        for each in runs.list_evaluations(database)
    ]
    versions = [
        {
            **dict(each),
            "instructions": routes.get_configuration(
                each.version, database, known
            ).instructions,
        }
        for each in routes.list_versions(database, known)
    ]
    changes = database.execute(select(db.setting_changes)).mappings()
    return {
        "settings": settings.read(database),
        "setting_changes": [dict(row) for row in changes],
        "queue": main.list_claims(database),
        "latest_dispatch": runs.latest_dispatch(database),
        "evaluations": evaluations,
        "rounds": [
            rounds.detail(database, known, each.round_id)
            for each in rounds.read(database, known)
        ],
        "versions": versions,
        "recipes": configuration.recipes(database, known),
    }


def save(database: Connection) -> Path:
    """Write the results to a new file named after the time, in UTC."""
    at = datetime.now(UTC)
    found = {"saved_at": at.isoformat(timespec="seconds"), **results(database)}
    text = json.dumps(jsonable_encoder(found), indent=2, ensure_ascii=False)
    FOLDER.mkdir(exist_ok=True)
    path = FOLDER / f"{at:%Y-%m-%d-%H%M%S}.json"
    with path.open("x", encoding="utf-8") as file:
        file.write(text + "\n")
    return path
