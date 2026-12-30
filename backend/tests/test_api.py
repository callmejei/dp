import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from dps.api.app import create_app
from fastapi.testclient import TestClient
from pydantic import ValidationError
from support import HUB, PUBLIC, make_settings, make_token


@pytest.fixture
def client(world):
    return world.client


def call(client, identity=None, caller=HUB):
    headers = {"REMOTE-USER": caller} if caller else {}
    if identity:
        headers["X-Hub-Identity"] = identity
    return client.get("/api/v1/me", headers=headers)


def test_real_user_is_seen(client):
    reply = call(client, make_token())
    assert reply.status_code == 200
    assert reply.json()["username"] == "owner"


@pytest.mark.parametrize("caller", [None, "product.owner", "HUB-SERVICE", ""])
def test_only_the_hub_account_may_call(client, caller):
    reply = call(client, make_token(), caller=caller)
    assert (reply.status_code, reply.json()["code"]) == (403, "caller_not_hub")


def test_duplicate_caller_header_is_refused(client):
    headers = [("REMOTE-USER", HUB), ("REMOTE-USER", "other"), ("X-Hub-Identity", make_token())]
    assert client.get("/api/v1/me", headers=headers).status_code == 403


def test_missing_identity_is_refused(client):
    reply = call(client)
    assert (reply.status_code, reply.json()["code"]) == (401, "identity_missing")


OLD = int(time.time()) - 600


@pytest.mark.parametrize(
    "bad",
    [
        pytest.param(lambda: make_token(key=Ed25519PrivateKey.generate()), id="signed by another key"),
        pytest.param(lambda: make_token(iat=OLD, exp=OLD + 60), id="expired"),
        pytest.param(lambda: make_token(aud="knowledge"), id="meant for another backend"),
        pytest.param(lambda: make_token(iss="someone"), id="wrong issuer"),
        pytest.param(lambda: make_token(exp=int(time.time()) + 3600), id="lives too long"),
        pytest.param(lambda: make_token(exp=None), id="no expiry"),
        pytest.param(lambda: make_token(user=" "), id="blank user"),
        pytest.param(lambda: make_token(key="x" * 32, algorithm="HS256"), id="wrong algorithm"),
        pytest.param(lambda: make_token(key=None, algorithm="none"), id="unsigned"),
        pytest.param(lambda: "rubbish", id="not a token"),
    ],
)
def test_bad_identity_is_refused(client, bad):
    reply = call(client, bad())
    assert (reply.status_code, reply.json()["code"]) == (401, "identity_invalid")


def test_every_api_route_needs_identity(client):
    paths = client.app.openapi()["paths"]
    protected = [p for p in paths if p.startswith("/api/")]
    assert protected and set(paths) - set(protected) == {"/health/live", "/health/ready"}
    for path in protected:
        for method in paths[path]:
            assert client.request(method, path).status_code == 403, f"{method} {path}"


def test_errors_use_one_format(client):
    reply = client.get("/nothing-here")
    assert reply.headers["content-type"] == "application/problem+json"
    assert reply.json()["request_id"] == reply.headers["x-request-id"]


def test_office_refuses_test_keys_and_hides_docs(world):
    with pytest.raises(ValidationError, match="test key"):
        make_settings(env="office")
    office = TestClient(create_app(make_settings(env="office", hub_public_key=PUBLIC.removeprefix("test:"))))
    assert office.get("/docs").status_code == 404
    assert office.get("/openapi.json").status_code == 404
