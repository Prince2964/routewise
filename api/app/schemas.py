"""Pydantic models. Keep in sync with packages/shared/src/index.ts. JSON is camelCase."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

from app.phone import normalize_phone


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


# --------------------------------------------------------------------------- auth (#8)

Role = Literal["org_admin", "dispatcher", "driver"]


class LoginRequest(ApiModel):
    email: str = Field(min_length=3, max_length=254)
    # Upper bound so a huge body can't make password hashing expensive.
    password: str = Field(min_length=1, max_length=1024)

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip().lower()
        if "@" not in v[1:-1]:
            raise ValueError("not an email address")
        return v


class OtpRequest(ApiModel):
    phone: str = Field(description="Any common format; India (+91) is the default country")

    @field_validator("phone")
    @classmethod
    def _phone(cls, v: str) -> str:
        return normalize_phone(v)


class OtpVerifyRequest(OtpRequest):
    code: str = Field(pattern=r"^[0-9]{6}$")


class OtpRequestResponse(ApiModel):
    """Same answer whether or not the phone belongs to a driver."""

    expires_in_s: int
    retry_after_s: int


class RefreshRequest(ApiModel):
    refresh_token: str = Field(min_length=10, max_length=512)


class UserOut(ApiModel):
    id: uuid.UUID
    org_id: uuid.UUID
    name: str
    role: Role
    email: str | None
    phone: str | None


class AuthResponse(ApiModel):
    access_token: str
    refresh_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int  # seconds until the access token expires
    user: UserOut


class OrgOut(ApiModel):
    id: uuid.UUID
    name: str
    slug: str
    timezone: str


class MeResponse(ApiModel):
    user: UserOut
    org: OrgOut


class UserListItem(UserOut):
    is_active: bool
    last_login_at: datetime | None


class VehicleRef(ApiModel):
    id: uuid.UUID
    name: str
    registration_number: str | None


class DriverMeResponse(ApiModel):
    id: uuid.UUID
    name: str
    phone: str | None
    default_vehicle: VehicleRef | None
