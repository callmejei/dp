"""hub-ui: serves the shared UI and forwards API calls to each team's backend.

The gateway makes no permission decisions. Each backend checks its own.
"""

import logging
import re
import ssl
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from hub_gateway.identity import IDENTITY_HEADER, IdentitySigner
from hub_gateway.settings import Settings

log = logging.getLogger("hub.gateway")

HUB_ROOT = Path(__file__).resolve().parents[2]
VERSION = (HUB_ROOT / "VERSION").read_text().strip()
MAX_BODY_BYTES = 10 * 1024 * 1024
SAFE_METHODS = {"GET", "HEAD"}

# Allow-lists: anything not named here is dropped, including identity headers from the browser.
REQUEST_HEADERS = ("accept", "accept-language", "content-type", "idempotency-key", "if-match", "if-none-match")
RESPONSE_HEADERS = ("content-type", "content-disposition", "cache-control", "etag", "retry-after", "x-request-id")

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; object-src 'none'; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}
_REQUEST_ID = re.compile(r"[A-Za-z0-9-]{8,64}")


def problem(request: Request, status: int, code: str, detail: str) -> JSONResponse:
    return JSONResponse(
        {"status": status, "code": code, "detail": detail, "request_id": request.state.request_id},
        status_code=status,
        media_type="application/problem+json",
        headers={"Cache-Control": "no-store"},
    )


def signed_in_user(request: Request) -> str | None:
    """CML adds REMOTE-USER after sign-in. More than one value is treated as forged."""
    values = request.headers.getlist("remote-user")
    return values[0].strip() or None if len(values) == 1 else None


async def read_body(request: Request) -> bytes | None:
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            return None
    return bytes(body)


def create_app(
    settings: Settings | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    dist: Path | None = None,
) -> FastAPI:
    settings = settings or Settings()
    dist = dist or HUB_ROOT / "dist"
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    signer = IdentitySigner(settings.identity_private_key.get_secret_value())
    context = ssl.create_default_context()
    if settings.ca_bundle:
        context.load_verify_locations(cafile=settings.ca_bundle)
    client = httpx.AsyncClient(
        transport=transport,
        verify=context,
        timeout=settings.backend_timeout_seconds,
        follow_redirects=False,  # a redirect here means CML did not accept the API key
        trust_env=False,  # an outbound proxy must never receive the API key
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        await client.aclose()

    app = FastAPI(title="hub-ui", version=VERSION, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.middleware("http")
    async def common(request: Request, call_next):
        given = request.headers.get("x-request-id", "")
        request.state.request_id = given if _REQUEST_ID.fullmatch(given) else str(uuid.uuid4())
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        for name, value in SECURITY_HEADERS.items():
            response.headers[name] = value
        return response

    @app.get("/health/live")
    def live() -> dict:
        return {"status": "ok"}

    @app.get("/hub/session")
    def session(request: Request):
        user = signed_in_user(request)
        if not user:
            return problem(request, 401, "not_signed_in", "CML did not provide a signed-in user.")
        return JSONResponse(
            {
                "username": user,
                "product_name": settings.product_name,
                "has_logo": bool(settings.logo_path),
                "modules": settings.module_list,
                "version": VERSION,
            },
            headers={"Cache-Control": "no-store"},
        )

    if settings.logo_path:

        @app.get("/hub/logo")
        def logo():
            return FileResponse(settings.logo_path)

    @app.api_route("/api/{backend}/{path:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"])
    async def forward(backend: str, path: str, request: Request):
        base = settings.backends.get(backend)
        if not base:
            return problem(request, 404, "unknown_backend", "This function is not available.")
        user = signed_in_user(request)
        if not user:
            return problem(request, 401, "not_signed_in", "CML did not provide a signed-in user.")

        if request.method not in SAFE_METHODS:
            # A page on another site cannot set this header without permission we never give.
            if request.headers.get("x-hub-request") != "1":
                return problem(request, 403, "cross_site", "The request did not come from the hub.")
            if settings.public_origin and request.headers.get("origin") != settings.public_origin:
                return problem(request, 403, "cross_site", "The request did not come from the hub.")

        if any(part in ("", ".", "..") for part in path.split("/")) or "\\" in path:
            return problem(request, 400, "bad_path", "The address is not valid.")
        body = await read_body(request)
        if body is None:
            return problem(request, 413, "too_large", "The request is too large.")

        url = f"{base}/api/{quote(path, safe='/:@!$&()*+,;=~')}"
        # Not request.url: it is rebuilt from the decoded path, so an encoded "?" would become a query.
        if query := request.scope["query_string"].decode("latin-1"):
            url += f"?{query}"
        headers = {name: request.headers[name] for name in REQUEST_HEADERS if name in request.headers}
        headers["Authorization"] = f"Bearer {settings.cml_api_key.get_secret_value()}"
        headers[IDENTITY_HEADER] = signer.sign(user, backend)
        headers["X-Request-ID"] = request.state.request_id

        try:
            reply = await client.request(request.method, url, headers=headers, content=body)
        except httpx.TimeoutException:
            log.warning("backend %s timed out, request %s", backend, request.state.request_id)
            return problem(request, 504, "backend_timeout", "The service took too long to answer.")
        except httpx.HTTPError as exc:
            log.warning("backend %s unreachable: %s", backend, type(exc).__name__)
            return problem(request, 502, "backend_unavailable", "The service is not available right now.")

        kind = reply.headers.get("content-type", "")
        if reply.status_code >= 500 and "json" not in kind:
            # CML's own error page: the application is stopped or still starting.
            log.warning("backend %s is not running: status %d", backend, reply.status_code)
            return problem(request, 502, "backend_unavailable", "The service is not available right now.")
        from_cml = 300 <= reply.status_code < 400 and reply.status_code != 304
        from_cml = from_cml or kind.startswith("text/html")
        from_cml = from_cml or (reply.status_code in (401, 403) and not kind.startswith("application/problem+json"))
        if from_cml:
            log.error("CML did not pass the call to %s: status %d. Check HUB_CML_API_KEY.", backend, reply.status_code)
            return problem(request, 502, "backend_sign_in", "CML did not accept the hub's call to this service.")

        kept = {name: reply.headers[name] for name in RESPONSE_HEADERS if name in reply.headers}
        return Response(reply.content, status_code=reply.status_code, headers=kept)

    if (dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/")
    def index(request: Request):
        page = dist / "index.html"
        if not page.is_file():
            return problem(request, 503, "ui_not_built", "The UI has not been built. Use a release package.")
        return FileResponse(page, headers={"Cache-Control": "no-cache"})

    return app
