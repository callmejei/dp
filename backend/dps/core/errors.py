"""One error format for the whole API: application/problem+json."""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm.exc import StaleDataError
from starlette.exceptions import HTTPException

log = logging.getLogger("dps.errors")


class ApiError(Exception):
    def __init__(self, status: int, code: str, detail: str):
        self.status, self.code, self.detail = status, code, detail


def problem(request: Request, status: int, code: str, detail: str) -> JSONResponse:
    request_id = getattr(request.state, "request_id", None)
    return JSONResponse(
        {"status": status, "code": code, "detail": detail, "request_id": request_id},
        status_code=status,
        media_type="application/problem+json",
        headers={"X-Request-ID": request_id} if request_id else None,
    )


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api(request: Request, exc: ApiError):
        return problem(request, exc.status, exc.code, exc.detail)

    @app.exception_handler(HTTPException)
    async def _http(request: Request, exc: HTTPException):
        return problem(request, exc.status_code, "http_error", str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        fields = ", ".join(".".join(map(str, e["loc"])) for e in exc.errors())
        return problem(request, 422, "invalid_request", f"Check these fields: {fields}")

    @app.exception_handler(IntegrityError)
    @app.exception_handler(StaleDataError)
    async def _conflict(request: Request, exc: Exception):
        log.warning("conflict: %s", type(exc).__name__)
        return problem(
            request, 409, "conflict", "This was already added, or someone else changed it. Reload and try again."
        )

    @app.exception_handler(DBAPIError)
    async def _database(request: Request, exc: DBAPIError):
        if type(exc.orig).__name__ == "InvalidTextRepresentation":  # an id that is not a UUID
            return problem(request, 404, "not_found", "This item does not exist.")
        log.error("database error: %s", type(exc.orig).__name__)
        return problem(request, 503, "database_error", "The database is not available right now.")

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, exc: Exception):
        log.exception("unexpected error")
        return problem(request, 500, "internal_error", "Something went wrong.")
