"""Sign-ins for the tests, signed with a key of their own, as Supabase Auth would."""

import json
import time
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from jwt.algorithms import ECAlgorithm

from backend import db

SUPABASE = "http://supabase.test"
KEY_ID = "the-tests-key"
KEY = ec.generate_private_key(ec.SECP256R1())
JWKS = {
    "keys": [
        {
            **json.loads(ECAlgorithm.to_jwk(KEY.public_key())),
            "kid": KEY_ID,
            "alg": "ES256",
            "use": "sig",
        }
    ]
}
API_KEY = "the-tests-api-key"
AGENT = {"X-API-Key": API_KEY}
EMAILS = {h["handler_id"]: h["email"] for h in json.loads(db.read("handlers.json"))}


def token(email, key: Any = KEY, algorithm="ES256", **claims):
    body = {
        "email": email,
        "aud": "authenticated",
        "exp": time.time() + 3600,
        **claims,
    }
    return jwt.encode(body, key, algorithm=algorithm, headers={"kid": KEY_ID})


def signed_in(handler_id):
    """The headers an action by this handler carries."""
    return {"Authorization": f"Bearer {token(EMAILS[handler_id])}"}


DANA = signed_in("HND-01")
MARCUS = signed_in("HND-02")
PRIYA = signed_in("HND-03")
