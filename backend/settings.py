"""The settings a senior handler can change, and a record of each change."""

from sqlalchemy import Connection, bindparam, insert, select, update

from backend import db
from backend.configuration import allowed_models, name_of
from backend.models import SettingChange, Settings, SettingsView
from backend.records import Records

CHANGES_SHOWN = 20


def read(database: Connection) -> Settings:
    rows = database.execute(select(db.settings))
    return Settings.model_validate({row.name: row.value for row in rows})


def approval_limit(database: Connection) -> float:
    """Today's limit on a payment without a handler's sign-off."""
    c = db.settings.c
    return database.execute(
        select(c.value).where(c.name == "approval_limit")
    ).scalar_one()


def view(database: Connection, known: Records) -> SettingsView:
    c = db.setting_changes
    changes = database.execute(
        select(c).order_by(c.c.change_id.desc()).limit(CHANGES_SHOWN)
    ).mappings()
    return SettingsView(
        settings=read(database),
        changes=[
            SettingChange.model_validate(
                {**row, "changed_by": name_of(known, row["changed_by"])}
            )
            for row in changes
        ],
        models=allowed_models(known),
    )


def change(database: Connection, new: Settings, handler_id: str) -> None:
    """Save the settings that differ, with who changed them."""
    old = read(database).model_dump()
    changed_at = db.now()
    changes = [
        {
            "name": name,
            "old": old[name],
            "new": value,
            "changed_by": handler_id,
            "changed_at": changed_at,
        }
        for name, value in new.model_dump().items()
        if value != old[name]
    ]
    if not changes:
        return
    database.execute(
        update(db.settings)
        .where(db.settings.c.name == bindparam("setting"))
        .values(value=bindparam("new_value")),
        [{"setting": c["name"], "new_value": c["new"]} for c in changes],
    )
    database.execute(insert(db.setting_changes), changes)
