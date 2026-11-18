"""Pydantic models. Keep in sync with packages/shared/src/index.ts. JSON is camelCase."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

from app.phone import normalize_phone
from app.registration import normalize_registration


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
    name: str | None
    registration_number: str | None


class DriverMeResponse(ApiModel):
    id: uuid.UUID
    name: str
    phone: str | None
    default_vehicle: VehicleRef | None


class UserUpdate(ApiModel):
    """PATCH /v1/users/{id} (org admin). Deactivating revokes the user's refresh tokens."""

    is_active: bool


# --------------------------------------------------------------------------- fleet (#10)

DAY_S = 86_400


class LatLng(ApiModel):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)


class DepotRef(ApiModel):
    id: uuid.UUID
    name: str


class DepotOut(DepotRef):
    address: str | None
    pincode: str | None
    location: LatLng


class DepotCreate(ApiModel):
    name: str = Field(min_length=1, max_length=100)
    address: str | None = Field(default=None, max_length=500)
    pincode: str | None = Field(default=None, pattern=r"^[1-9][0-9]{5}$")
    location: LatLng

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _required_text(v, "enter a name")


def _required_text(v: str, message: str) -> str:
    v = " ".join(v.split())
    if not v:
        raise ValueError(message)
    return v


def _optional_text(v: str | None) -> str | None:
    if v is None:
        return None
    v = " ".join(v.split())
    return v or None


class DriverRef(ApiModel):
    id: uuid.UUID
    name: str


class VehicleSummary(ApiModel):
    id: uuid.UUID
    registration_number: str | None
    vehicle_type: str | None


class _VehicleFields(ApiModel):
    """Shared validators. Clock times are seconds since midnight; capacity is load units."""

    @field_validator("registration_number", check_fields=False)
    @classmethod
    def _registration(cls, v: str | None) -> str | None:
        return None if v is None else normalize_registration(v).value

    @field_validator("vehicle_type", check_fields=False)
    @classmethod
    def _type(cls, v: str | None) -> str | None:
        return _optional_text(v)


class VehicleCreate(_VehicleFields):
    registration_number: str = Field(max_length=40)
    vehicle_type: str | None = Field(default=None, max_length=60)
    capacity: int = Field(ge=0, le=1_000_000)
    capacity_kg: int | None = Field(default=None, ge=0, le=1_000_000)
    depot_id: uuid.UUID | None = None
    shift_start_s: int = Field(default=8 * 3600, ge=0, le=DAY_S)
    shift_end_s: int = Field(default=20 * 3600, ge=0, le=DAY_S)
    default_driver_id: uuid.UUID | None = None
    is_active: bool = True


class VehicleUpdate(_VehicleFields):
    """Only the fields sent are changed. Send null to clear an optional field."""

    registration_number: str | None = Field(default=None, max_length=40)
    vehicle_type: str | None = Field(default=None, max_length=60)
    capacity: int | None = Field(default=None, ge=0, le=1_000_000)
    capacity_kg: int | None = Field(default=None, ge=0, le=1_000_000)
    depot_id: uuid.UUID | None = None
    shift_start_s: int | None = Field(default=None, ge=0, le=DAY_S)
    shift_end_s: int | None = Field(default=None, ge=0, le=DAY_S)
    default_driver_id: uuid.UUID | None = None
    is_active: bool | None = None


class VehicleOut(ApiModel):
    id: uuid.UUID
    registration_number: str | None
    # True when the registration doesn't match a known Indian format (accepted anyway).
    registration_unusual: bool
    name: str | None
    vehicle_type: str | None
    capacity: int
    capacity_kg: int | None
    depot: DepotRef | None
    shift_start_s: int
    shift_end_s: int
    default_driver: DriverRef | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


class _DriverFields(ApiModel):
    @field_validator("name", check_fields=False)
    @classmethod
    def _name(cls, v: str | None) -> str | None:
        return None if v is None else _required_text(v, "enter a name")

    @field_validator("phone", check_fields=False)
    @classmethod
    def _phone(cls, v: str | None) -> str | None:
        return None if v is None else normalize_phone(v)

    @field_validator("licence_number", check_fields=False)
    @classmethod
    def _licence(cls, v: str | None) -> str | None:
        v = _optional_text(v)
        return v.upper() if v else None


class DriverCreate(_DriverFields):
    name: str = Field(max_length=100)
    phone: str = Field(max_length=30, description="Any common format; +91 is the default")
    licence_number: str | None = Field(default=None, max_length=30)
    default_vehicle_id: uuid.UUID | None = None
    is_active: bool = True


class DriverUpdate(_DriverFields):
    """Only the fields sent are changed. Changing the phone signs the driver out everywhere."""

    name: str | None = Field(default=None, max_length=100)
    phone: str | None = Field(default=None, max_length=30)
    licence_number: str | None = Field(default=None, max_length=30)
    default_vehicle_id: uuid.UUID | None = None
    is_active: bool | None = None


class DriverOut(ApiModel):
    id: uuid.UUID
    user_id: uuid.UUID | None
    name: str
    phone: str | None
    licence_number: str | None
    default_vehicle: VehicleSummary | None
    # The default vehicle's depot (drivers have no depot of their own).
    depot: DepotRef | None
    is_active: bool
    created_at: datetime
    updated_at: datetime
