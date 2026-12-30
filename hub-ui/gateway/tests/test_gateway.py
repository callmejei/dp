import base64

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from hub_gateway.app import create_app
from hub_gateway.settings import Settings
from pydantic import ValidationError

KEY = Ed25519PrivateKey.generate()
PRIVATE = "test:" + base64.b64encode(KEY.private_bytes_raw()).decode()
API_KEY = "cml-key-value"
USER = {"REMOTE-USER": "product.owner"}


def settings(**changes):
    base = {
        "env": "local",
        "backend_dps_url": "https://dps-api.test",
        "cml_api_key": API_KEY,
        "identity_private_key": PRIVATE,
    }
    return Settings(**{**base, **changes})


@pytest.fixture
def make(tmp_path):
    (tmp_path / "index.html").write_text("<p>ui</p>")

    def build(reply=None, **changes):
        seen = []

        def handler(request):
            seen.append(request)
            if isinstance(reply, Exception):
                raise reply
            return reply or httpx.Response(200, json={"ok": True})

        app = create_app(settings(**changes), httpx.MockTransport(handler), tmp_path)
        return TestClient(app), seen

    return build


def test_forwards_with_service_key_and_real_user(make):
    client, seen = make()
    reply = client.get("/api/dps/v1/products?q=a%20b&q=c", headers=USER)
    assert reply.json() == {"ok": True}
    sent = seen[0]
    assert str(sent.url) == "https://dps-api.test/api/v1/products?q=a%20b&q=c"
    assert sent.headers["authorization"] == f"Bearer {API_KEY}"
    claims = jwt.decode(sent.headers["x-hub-identity"], KEY.public_key(), ["EdDSA"], audience="dps")
    assert claims["sub"] == "product.owner"
    assert claims["exp"] - claims["iat"] == 60


def test_browser_cannot_supply_identity_or_credentials(make):
    client, seen = make()
    forged = {
        **USER,
        "X-Hub-Identity": "forged",
        "Authorization": "Bearer other",
        "Cookie": "session=1",
        "X-Other": "1",
    }
    client.get("/api/dps/v1/me", headers=forged)
    sent = seen[0].headers
    assert sent["x-hub-identity"] != "forged"
    assert sent["authorization"] == f"Bearer {API_KEY}"
    assert "cookie" not in sent and "x-other" not in sent and "remote-user" not in sent


@pytest.mark.parametrize("headers", [{}, {"REMOTE-USER": " "}, [("REMOTE-USER", "a"), ("REMOTE-USER", "b")]])
def test_needs_one_signed_in_user(make, headers):
    client, seen = make()
    assert client.get("/api/dps/v1/me", headers=headers).status_code == 401
    assert client.get("/hub/session", headers=headers).status_code == 401
    assert not seen


def test_writes_must_come_from_the_hub(make):
    client, seen = make(public_origin="https://hub.test")
    good = {**USER, "X-Hub-Request": "1", "Origin": "https://hub.test"}
    assert client.post("/api/dps/v1/x", headers=USER).status_code == 403
    assert client.post("/api/dps/v1/x", headers={**good, "Origin": "https://evil.test"}).status_code == 403
    assert not seen
    assert client.post("/api/dps/v1/x", headers=good, json={"a": 1}).status_code == 200
    assert seen[0].content == b'{"a":1}'


@pytest.mark.parametrize("path", ["%2e%2e/admin", "v1/%2e%2e/%2e%2e/x", "v1//x", "v1/a%5Cb"])
def test_path_cannot_escape_the_api(make, path):
    client, seen = make()
    assert client.get(f"/api/dps/{path}", headers=USER).status_code == 400
    assert not seen


def test_special_characters_stay_encoded(make):
    client, seen = make()
    client.get("/api/dps/v1/assets/a%3Fb%23c", headers=USER)
    assert seen[0].url.raw_path == b"/api/v1/assets/a%3Fb%23c"


def test_unknown_backend(make):
    client, seen = make()
    assert client.get("/api/knowledge/v1/x", headers=USER).json()["code"] == "unknown_backend"
    assert not seen


def test_large_body_is_refused(make):
    client, seen = make()
    headers = {**USER, "X-Hub-Request": "1"}
    assert client.post("/api/dps/v1/x", headers=headers, content=b"x" * (10 * 1024 * 1024 + 1)).status_code == 413
    assert not seen


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(302, headers={"location": "https://cml.test/login"}),
        httpx.Response(200, html="<p>sign in</p>"),
        httpx.Response(401, json={"message": "bad key"}),
    ],
)
def test_cml_refusal_is_explained(make, reply):
    client, _ = make(reply)
    result = client.get("/api/dps/v1/me", headers=USER)
    assert (result.status_code, result.json()["code"]) == (502, "backend_sign_in")
    assert API_KEY not in result.text


def test_stopped_application_is_not_blamed_on_the_key(make):
    client, _ = make(httpx.Response(502, html="<h1>Application is not running</h1>"))
    assert client.get("/api/dps/v1/me", headers=USER).json()["code"] == "backend_unavailable"


def test_backend_refusal_is_passed_on(make):
    body = httpx.Response(
        403, json={"code": "not_allowed"}, headers={"content-type": "application/problem+json", "set-cookie": "a=b"}
    )
    client, _ = make(body)
    result = client.get("/api/dps/v1/me", headers=USER)
    assert (result.status_code, result.json()["code"]) == (403, "not_allowed")
    assert "set-cookie" not in result.headers


@pytest.mark.parametrize(("error", "status"), [(httpx.ConnectError("down"), 502), (httpx.ReadTimeout("slow"), 504)])
def test_backend_down_does_not_break_the_hub(make, error, status):
    client, _ = make(error)
    assert client.get("/api/dps/v1/me", headers=USER).status_code == status
    assert client.get("/hub/session", headers=USER).status_code == 200


def test_security_headers_on_every_reply(make):
    client, _ = make()
    for path in ("/", "/hub/session", "/api/dps/v1/me"):
        assert "default-src 'self'" in client.get(path, headers=USER).headers["content-security-policy"]


def test_office_rules():
    with pytest.raises(ValidationError, match="test key"):
        settings(env="office")
    real = PRIVATE.removeprefix("test:")
    with pytest.raises(ValidationError, match="https"):
        settings(env="office", identity_private_key=real, backend_dps_url="http://dps-api.test")
    settings(env="office", identity_private_key=real)


def test_settings_errors_do_not_show_secrets():
    with pytest.raises(ValidationError) as error:
        settings(identity_private_key="my-secret-value")
    assert "my-secret-value" not in str(error.value)
