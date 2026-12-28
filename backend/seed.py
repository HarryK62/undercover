"""Start the database again from the seed data: `npm run seed`.

It saves the results so far in saved_tests/, asks first, and refuses while the app is
running. On Supabase this drops the undercover schema, the agent's checkpoints included.
"""

import argparse
import sys

import httpx
from sqlalchemy import Connection, func, inspect, select, table
from sqlalchemy.exc import DatabaseError

from backend import agent_service, db, saved

BACKEND = "http://127.0.0.1:8000/api/health"
SHOWN = {
    "runs": "Dispatches and evaluations",
    "decisions": "Decisions",
    "payments": "Payments",
    "sign_offs": "Sign-offs",
    "rounds": "Improver rounds",
    "configurations": "Versions of the claim agent",
    "recipes": "Improver recipes",
    "setting_changes": "Changes of setting",
}
"""What a reset deletes, by table, in the words the dashboard uses."""


def running() -> list[str]:
    """The parts of the app that answer. The agent's service keeps the versions it has
    loaded, so after a reset it could work claims with instructions that are gone."""
    parts = {
        "the backend": BACKEND,
        "the agent's service": f"{agent_service.url()}/health",
    }
    found = []
    for name, url in parts.items():
        try:
            httpx.get(url, timeout=5)
        except httpx.ConnectError:
            continue
        except httpx.HTTPError:
            pass  # Something is there, even if it's too busy to answer.
        found.append(name)
    return found


def counts(database: Connection) -> dict[str, int]:
    """How many rows each table a reset empties has. It asks the database which tables
    it has, since they may be from an earlier version of the code."""
    schema = db.SCHEMA if db.is_postgres(db.database_url()) else None
    there = set(inspect(database).get_table_names(schema=schema))
    names = [name for name in SHOWN if name in there]
    if not names:
        return {}
    row = database.execute(
        select(
            *(
                select(func.count())
                .select_from(table(name))
                .scalar_subquery()
                .label(name)
                for name in names
            )
        )
    ).one()
    return dict(zip(names, row, strict=True))


def confirmed() -> bool:
    try:
        return (
            input('Type "reset" to start again from the seed data: ').strip().lower()
            == "reset"
        )
    except EOFError:
        return False


def save() -> None:
    print("Saving the results. On Supabase this takes about 40 seconds.")
    try:
        with db.session() as database:
            path = saved.save(database)
    except DatabaseError:
        sys.exit(
            "The results couldn't be read, perhaps because the tables are from an "
            "earlier version of the code. Nothing was deleted. To reset without "
            "saving them: npm run seed -- --no-save"
        )
    print(f"Saved the results in {path}")


def check() -> None:
    """Say what the database starts with, and fail if it isn't a fresh start."""
    with db.session() as database:
        c = db.claims.c
        claims = database.execute(select(func.count()).select_from(db.claims)).scalar()
        waiting = database.execute(
            select(func.count()).where(c.status == "waiting", c.evaluation_id.is_(None))
        ).scalar()
        left = counts(database)
    print(f"{waiting} claims waiting, version 1 and recipe 1, and no runs or rounds.")
    fresh = {name: int(name in {"configurations", "recipes"}) for name in SHOWN}
    if not claims or claims != waiting or left != fresh:
        sys.exit(f"That isn't a fresh start: {claims} claims, and {left}")


def main() -> None:
    """Reset without asking, and say what was loaded."""
    db.reset()
    with db.session() as database:
        for each in db.metadata.sorted_tables:
            count = database.execute(select(func.count()).select_from(each)).scalar()
            print(f"{each.name}: {count}")


def command(arguments: list[str]) -> None:
    parser = argparse.ArgumentParser(prog="npm run seed --", description=__doc__)
    parser.add_argument("--yes", action="store_true", help="don't ask first")
    parser.add_argument("--no-save", action="store_true", help="don't save the results")
    options = parser.parse_args(arguments)
    if parts := running():
        sys.exit(f"Stop {' and '.join(parts)} first. Nothing was deleted.")
    with db.session() as database:
        found = counts(database)
    where = "Supabase" if db.is_postgres(db.database_url()) else str(db.db_path())
    if found:
        print(f"This resets {where}, which holds:")
        for name, count in found.items():
            print(f"  {SHOWN[name]}: {count}")
        if not options.yes and not confirmed():
            sys.exit("Nothing was deleted.")
        if not options.no_save:
            save()
    main()
    check()


if __name__ == "__main__":
    command(sys.argv[1:])
