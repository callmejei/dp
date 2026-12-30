"""dps-api: the Data Product Studio backend."""

import logging
import re
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, Request
from sqlalchemy import text

from dps.api import admin, catalog, products
from dps.core.access import GroupDirectory
from dps.core.db import check_revision, make_sessions
from dps.core.errors import ApiError, install_error_handlers
from dps.core.identity import Identity, IdentityVerifier, current_identity
from dps.core.settings import Settings

VERSION = (Path(__file__).resolve().parents[3] / "VERSION").read_text().strip()
_REQUEST_ID = re.compile(r"[A-Za-z0-9-]{8,64}")

# Every /api/v1 route needs a verified identity. Do not add routes to the app directly.
router = APIRouter(prefix="/api/v1", dependencies=[Depends(current_identity)])
router.include_router(admin.router)
router.include_router(catalog.router)
router.include_router(products.router)


@router.get("/connection-check")
def connection_check(identity: Identity = Depends(current_identity)) -> dict:
    """Shows both identities, to prove the CML path works end to end. Does not need the database."""
    return {"service": "dps-api", "version": VERSION, "user": identity.username, "caller": identity.caller}


def create_app(settings: Settings | None = None, directory=None) -> FastAPI:
    settings = settings or Settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    docs = settings.env == "local"
    app = FastAPI(
        title="Data Product Studio API",
        version=VERSION,
        docs_url="/docs" if docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if docs else None,
    )
    app.state.settings = settings
    app.state.verifier = IdentityVerifier(settings)
    app.state.sessions = make_sessions(settings.database_url.get_secret_value())
    app.state.directory = directory or GroupDirectory(settings)
    check_revision(app.state.sessions)

    @app.middleware("http")
    async def request_id(request: Request, call_next):
        given = request.headers.get("x-request-id", "")
        request.state.request_id = given if _REQUEST_ID.fullmatch(given) else str(uuid.uuid4())
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    install_error_handlers(app)
    app.include_router(router)

    @app.get("/health/live")
    def live() -> dict:
        return {"status": "ok"}

    @app.get("/health/ready")
    def ready(request: Request) -> dict:
        try:
            with request.app.state.sessions() as s:
                s.execute(text("SELECT 1"))
        except Exception as exc:
            raise ApiError(503, "not_ready", "The database is not available.") from exc
        return {"status": "ok"}

    return app
