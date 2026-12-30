"""The operations for the claim agent's configuration, the improver's recipe and the
settings."""

from fastapi import APIRouter

from backend import configuration, db, runs, settings
from backend.auth import AGENT, AGENT_OR_HANDLER, HANDLER, Senior
from backend.models import (
    Averages,
    ClaimAgent,
    Recipe,
    RecipeDiff,
    Settings,
    SettingsView,
    Setup,
    Version,
    VersionDiff,
)
from backend.records import Known
from backend.requests import Db, Read, not_found

router = APIRouter(prefix="/api")


@router.get(
    "/configuration/current",
    operation_id="get_current_configuration",
    dependencies=AGENT_OR_HANDLER,
)
def get_current_configuration(database: Read, known: Known) -> ClaimAgent:
    """Get the version of the claim agent that dispatches and evaluations use."""
    return configuration.claim_agent(known, configuration.current(database))


@router.get("/configuration/check", operation_id="get_check_setup", dependencies=AGENT)
def get_check_setup() -> Setup:
    """Get the model the security check runs on."""
    return configuration.check_setup()


@router.get(
    "/configuration/versions", operation_id="list_versions", dependencies=HANDLER
)
def list_versions(database: Read, known: Known) -> list[Version]:
    """List the claim agent's versions, newest first."""
    held_out: dict[int, list[Averages]] = {}
    for run in runs.counted(database, db.runs.c.claim_set == "held_out"):
        held_out.setdefault(run.version, []).append(run.averages)
    return configuration.versions(database, known, held_out)


@router.get(
    "/configuration/versions/{version}",
    operation_id="get_configuration",
    dependencies=AGENT_OR_HANDLER,
)
def get_configuration(version: int, database: Read, known: Known) -> ClaimAgent:
    """Get one version of the claim agent."""
    found = configuration.version(database, version)
    if found is None:
        raise not_found(f"Version {version}")
    return configuration.claim_agent(known, found)


@router.get(
    "/configuration/versions/{version}/diff",
    operation_id="get_version_diff",
    dependencies=HANDLER,
)
def get_version_diff(version: int, database: Read) -> VersionDiff:
    """Get what a version changed from the one it was based on."""
    found = configuration.version_diff(database, version)
    if found is None:
        raise not_found(f"Version {version}")
    return found


@router.get("/recipes", operation_id="list_recipes", dependencies=HANDLER)
def list_recipes(database: Read, known: Known) -> list[Recipe]:
    """List the versions of the improver's recipe, newest first."""
    return configuration.recipes(database, known)


@router.get(
    "/recipes/{version}/diff", operation_id="get_recipe_diff", dependencies=HANDLER
)
def get_recipe_diff(version: int, database: Read) -> RecipeDiff:
    """Get what a version of the recipe changed from the one before."""
    found = configuration.recipe_diff(database, version)
    if found is None:
        raise not_found(f"Recipe {version}")
    return found


@router.get("/settings", operation_id="get_settings", dependencies=HANDLER)
def get_settings(database: Read, known: Known) -> SettingsView:
    """Get the settings, their latest changes and the models allowed."""
    return settings.view(database, known)


@router.put("/settings", operation_id="update_settings")
def update_settings(
    body: Settings, handler: Senior, database: Db, known: Known
) -> SettingsView:
    """Change the settings, recording who changed each one."""
    settings.change(database, body, handler.handler_id)
    return settings.view(database, known)
