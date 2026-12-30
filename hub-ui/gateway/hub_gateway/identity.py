"""Signs the short-lived token that tells a backend who the real user is."""

import base64
import time
import uuid

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from hub_gateway.settings import TEST_KEY_PREFIX

IDENTITY_HEADER = "X-Hub-Identity"
TOKEN_SECONDS = 60


class IdentitySigner:
    def __init__(self, private_key: str):
        raw = base64.b64decode(private_key.removeprefix(TEST_KEY_PREFIX))
        self._key = Ed25519PrivateKey.from_private_bytes(raw)

    def sign(self, username: str, backend: str) -> str:
        now = int(time.time())
        claims = {
            "iss": "hub-ui",
            "aud": backend,
            "sub": username,
            "iat": now,
            "exp": now + TOKEN_SECONDS,
            "jti": str(uuid.uuid4()),
        }
        return jwt.encode(claims, self._key, algorithm="EdDSA")
