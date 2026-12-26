"""Start the database again from the seed data: `npm run seed`.

On Supabase this drops the undercover schema, the agent's checkpoints included.
"""

from sqlalchemy import func, select

from backend import db


def main() -> None:
    db.reset()
    with db.session() as database:
        for table in db.metadata.sorted_tables:
            count = database.execute(select(func.count()).select_from(table)).scalar()
            print(f"{table.name}: {count}")


if __name__ == "__main__":
    main()
