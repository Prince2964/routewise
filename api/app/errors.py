"""One error shape for every failure:

    {"error": {"code": "not_found", "message": "...", "requestId": "...", "details": [...]}}

`details` is only present for validation errors (one entry per bad field). Keep in sync with
`ApiError` in packages/shared.
"""

from __future__ import annotations

from typing import Any

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.log import get_logger
from app.middleware import request_id_from

log = get_logger("app.errors")

_CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "payload_too_large",
    415: "unsupported_media_type",
    422: "validation_error",
    429: "too_many_requests",
    500: "internal_error",
    503: "service_unavailable",
}


def code_for(status: int) -> str:
    return _CODES.get(status, f"http_{status}")


class AppError(Exception):
    """Raise from anywhere in a request to return a clean error response."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "bad_request",
        status_code: int = 400,
        headers: dict[str, str] | None = None,
        details: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.headers = headers
        self.details = details


def field_error(
    field: str, message: str, *, code: str = "conflict", status_code: int = 409
) -> AppError:
    """An error about one body field (camelCase name), so forms can show it under the field."""
    return AppError(
        message,
        code=code,
        status_code=status_code,
        details=[{"loc": ["body", field], "message": message, "type": code}],
    )


def error_response(
    request: Request,
    status: int,
    code: str,
    message: str,
    details: list[dict[str, Any]] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    request_id = request_id_from(request.scope)
    body: dict[str, Any] = {"code": code, "message": message, "requestId": request_id}
    if details is not None:
        body["details"] = details
    out = dict(headers or {})
    if request_id:
        # Set here too: a 500 is sent by Starlette's outermost middleware, outside ours.
        out["x-request-id"] = request_id
    return JSONResponse({"error": body}, status_code=status, headers=out)


async def _app_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)
    return error_response(
        request, exc.status_code, exc.code, exc.message, exc.details, headers=exc.headers
    )


async def _http_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    message = exc.detail if isinstance(exc.detail, str) else code_for(exc.status_code)
    return error_response(
        request, exc.status_code, code_for(exc.status_code), message, headers=exc.headers
    )


async def _validation_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    details = [
        {
            "loc": [str(p) for p in e.get("loc", ())],
            # Our validators raise ValueError("..."); drop pydantic's "Value error, " prefix.
            "message": e.get("msg", "").removeprefix("Value error, "),
            "type": e.get("type", ""),
        }
        for e in exc.errors()
    ]
    return error_response(request, 422, "validation_error", "request is invalid", details)


async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
    # Runs outside our middleware, after its context was used: rebind the request ID.
    with structlog.contextvars.bound_contextvars(request_id=request_id_from(request.scope)):
        log.exception("unhandled error", method=request.method, path=request.url.path)
    return error_response(request, 500, "internal_error", "internal server error")


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(Exception, _unhandled)
