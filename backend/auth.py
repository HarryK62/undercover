"""Who is asking. The dashboard signs handlers in with Supabase Auth and sends the
access token it gets; we check it against the project's public keys and find the
handler by the token's email. The agent's side sends a key we share with it."""

import os
import secrets
from functools import cache
from http import HTTPStatus
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from backend.models import Handler
from backend.records import Known

AUDIENCE = "authenticated"
# Only algorithms with a public key: with a shared secret, whoever holds the public
# key could sign a token of their own.
ALGORITHMS = ["ES256", "RS256"]
# PyJWKClient holds a lock while it fetches, so a slow fetch holds up every action.
KEYS_TIMEOUT = 5


@cache
def project_keys(url: str) -> jwt.PyJWKClient:
    """The project's public keys, fetched when first needed and then kept."""
    return jwt.PyJWKClient(f"{url}/auth/v1/.well-known/jwks.json", timeout=KEYS_TIMEOUT)


def email_in(token: str) -> str:
    """Check a token and return its email."""
    keys = project_keys(os.environ["VITE_SUPABASE_URL"])
    claims = jwt.decode(
        token,
        keys.get_signing_key_from_jwt(token),
        algorithms=ALGORITHMS,
        audience=AUDIENCE,
        options={"require": ["exp", "email"]},
    )
    return claims["email"]


def signed_in(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))
    ],
    known: Known,
) -> Handler:
    """The handler taking an action, or a refusal. An operation asks for this before
    the database, so a slow fetch of the keys never holds a connection."""
    if credentials is None:
        raise HTTPException(HTTPStatus.UNAUTHORIZED, "Sign in to do this")
    try:
        email = email_in(credentials.credentials)
    except jwt.PyJWKClientConnectionError as error:
        raise HTTPException(
            HTTPStatus.SERVICE_UNAVAILABLE,
            "Your sign-in couldn't be checked. Try again in a moment.",
        ) from error
    except jwt.PyJWTError as error:
        raise HTTPException(
            HTTPStatus.UNAUTHORIZED, "Your sign-in has expired. Sign in again."
        ) from error
    for handler in known.handlers.values():
        if handler["email"] == email:
            return Handler.model_validate(handler)
    raise HTTPException(HTTPStatus.UNAUTHORIZED, f"{email} isn't a claims handler's")


SignedIn = Annotated[Handler, Depends(signed_in)]


def senior(handler: SignedIn) -> Handler:
    """A handler who can approve over the limit, or a refusal that says why."""
    if not handler.can_approve_over_limit:
        raise HTTPException(
            HTTPStatus.FORBIDDEN,
            f"{handler.name} can't do this. It takes a handler who can sign off "
            "payouts over the limit.",
        )
    return handler


Senior = Annotated[Handler, Depends(senior)]


def has_key(request: Request) -> bool:
    """Whether a request carries the agent's key. It is read from the request, since a
    header declared as a parameter would become an input of the agent's tools."""
    key = os.environ.get("UNDERCOVER_API_KEY")
    sent = request.headers.get("X-API-Key", "")
    return bool(key) and secrets.compare_digest(sent.encode(), key.encode())


def agent_key(request: Request) -> None:
    """Let only the agent's side through."""
    if not has_key(request):
        raise HTTPException(HTTPStatus.UNAUTHORIZED, "This needs the agent's API key")


def key_or_handler(
    request: Request,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))
    ],
    known: Known,
) -> None:
    """Let the agent's side or a signed-in handler through."""
    if not has_key(request):
        signed_in(credentials, known)


# An operation names one of these in its decorator, so it is checked before the
# request takes a turn on the database.
AGENT = [Depends(agent_key)]
AGENT_OR_HANDLER = [Depends(key_or_handler)]
HANDLER = [Depends(signed_in)]
