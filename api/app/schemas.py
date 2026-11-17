"""Pydantic models. Keep in sync with packages/shared/src/index.ts. JSON is camelCase."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class ApiModel(BaseModel):
    """Base for wire models: snake_case in Python, camelCase in JSON."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class HealthResponse(ApiModel):
    status: Literal["ok"]
    version: str


class CheckResult(ApiModel):
    status: Literal["ok", "error"]
    duration_ms: float
    error: str | None = None  # exception type or "timeout"; never connection details


class ReadyResponse(ApiModel):
    status: Literal["ok", "unavailable"]
    checks: dict[str, CheckResult]


class ErrorDetail(ApiModel):
    loc: list[str]
    message: str
    type: str


class ErrorBody(ApiModel):
    code: str
    message: str
    request_id: str | None
    details: list[ErrorDetail] | None = None


class ErrorResponse(ApiModel):
    """The shape of every error response (see app.errors)."""

    error: ErrorBody


ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    "4XX": {"model": ErrorResponse, "description": "Client error"},
    "5XX": {"model": ErrorResponse, "description": "Server error"},
}
