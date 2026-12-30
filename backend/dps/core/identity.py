"""Establish who is calling.

Two independent checks must pass (planning document, section 3.2.1):
1. CML says the request was made by the hub service account (REMOTE-USER).
2. A short-lived token signed by hub-ui names the real user.
"""

import base64
import logging
from dataclasses import dataclass

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import Request

from dps.core.errors import ApiError
from dps.core.settings import TEST_KEY_PREFIX, Settings

log = logging.getLogger("dps.identity")

IDENTITY_HEADER = "X-Hub-Identity"
ISSUER = "hub-ui"
AUDIENCE = "dps"
MAX_TOKEN_SECONDS = 60
CLOCK_SKEW_SECONDS = 10


@dataclass(frozen=True)
class Identity:
    username: str
    caller: str


class IdentityVerifier:
    def __init__(self, settings: Settings):
        if not settings.hub_public_key or not settings.hub_service_user:
            raise ValueError("DPS_HUB_PUBLIC_KEY and DPS_HUB_SERVICE_USER are needed for dps-api")
        raw = base64.b64decode(settings.hub_public_key.removeprefix(TEST_KEY_PREFIX))
        self._key = Ed25519PublicKey.from_public_bytes(raw)
        self._service_user = settings.hub_service_user

    def verify(self, request: Request) -> Identity:
        callers = request.headers.getlist("remote-user")
        if len(callers) != 1 or callers[0] != self._service_user:
            log.warning("request refused: REMOTE-USER count=%d, not the hub account", len(callers))
            raise ApiError(403, "caller_not_hub", "Open this service through the hub.")

        tokens = request.headers.getlist(IDENTITY_HEADER)
        if len(tokens) != 1:
            log.warning("request refused: %d identity tokens", len(tokens))
            raise ApiError(401, "identity_missing", "The user identity is missing.")
        try:
            claims = jwt.decode(
                tokens[0],
                self._key,
                algorithms=["EdDSA"],
                audience=AUDIENCE,
                issuer=ISSUER,
                leeway=CLOCK_SKEW_SECONDS,
                options={"require": ["exp", "iat", "aud", "iss", "sub"]},
            )
        except jwt.PyJWTError as exc:
            # The exception type is safe to log; the token itself is not.
            log.warning("request refused: %s", type(exc).__name__)
            raise ApiError(401, "identity_invalid", "The user identity is not valid.") from exc

        username = claims["sub"].strip()
        if not username or claims["exp"] - claims["iat"] > MAX_TOKEN_SECONDS:
            log.warning("request refused: blank user or token lifetime too long")
            raise ApiError(401, "identity_invalid", "The user identity is not valid.")
        return Identity(username=username, caller=callers[0])


def current_identity(request: Request) -> Identity:
    return request.app.state.verifier.verify(request)
