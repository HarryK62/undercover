"""AgentCore Identity, which keeps the agent's credentials on AgentCore Runtime. On the
laptop they are in `.env`."""

import os
import re
from collections.abc import Collection

from bedrock_agentcore.identity.auth import requires_api_key

# The deployment names each credential's provider in a setting of its own.
PROVIDER = re.compile(r"AGENTCORE_CREDENTIAL_(\w+)_NAME")


def providers() -> dict[str, str]:
    """Each setting that Identity holds, with its provider's name there."""
    named = ((PROVIDER.fullmatch(name), value) for name, value in os.environ.items())
    return {match[1]: value for match, value in named if match}


def on_runtime() -> bool:
    return bool(providers())


def fetch(provider: str) -> str:
    """Fetch one credential. It is fetched with the token Runtime sends with a request,
    so only while one is being handled, on its own thread."""

    @requires_api_key(provider_name=provider)
    def value(*, api_key: str) -> str:
        return api_key

    return value()  # pyright: ignore[reportCallIssue]


def fetch_credentials(names: Collection[str]) -> None:
    """Put the credentials named in their settings, or none if one can't be fetched."""
    held = providers()
    found = {name: fetch(held[name]) for name in names if name in held}
    os.environ.update(found)
