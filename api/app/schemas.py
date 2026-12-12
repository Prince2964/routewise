"""Pydantic models. Keep in sync with packages/shared/src/index.ts. JSON is camelCase."""

import uuid
from datetime import date, datetime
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
    # The git commit this process was started from (app.build_info): an old process shows here.
    commit: str
    # When that commit was made (ISO 8601), or None when it can't tell.
    commit_time: str | None = None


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
    # The public demo's org (#120): the console says so on every page.
    is_demo: bool = False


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


# --------------------------------------------------------------------------- orders (#11)

ImportStatus = Literal["staged", "validated", "queued", "importing", "geocoding", "done", "failed"]
GeocodeStatus = Literal["pending", "ok", "low_confidence", "pincode_fallback", "failed", "manual"]
GeocodeReason = Literal[
    "pincode_mismatch", "far_from_pincode", "low_confidence", "pincode_fallback", "not_found"
]
# carried_over (#60): its route ended without a visit; a dispatcher replans it.
OrderStatus = Literal[
    "pending", "planned", "assigned", "out_for_delivery", "delivered", "failed", "cancelled",
    "carried_over",
]  # fmt: skip


class ImportFieldOut(ApiModel):
    key: str
    label: str
    required: bool
    example: str


class ImportIssue(ApiModel):
    row: int  # as in the spreadsheet: the header is row 1
    field: str
    level: Literal["error", "warning"]
    message: str
    value: str | None  # the cell as uploaded, for fixing it in place


class GeocodeProgress(ApiModel):
    total: int
    done: int
    cached: int  # already located in the org's address book: no lookup, no cost
    new: int  # located now (including low-confidence pins)
    low: int  # located now, but with low confidence (needs review)
    approx: int  # pinned at the pincode centroid (needs review)
    failed: int


class ImportOut(ApiModel):
    id: uuid.UUID
    filename: str
    file_kind: Literal["csv", "xlsx"]
    status: ImportStatus
    headers: list[str]
    sample_rows: list[list[str]]
    # field key -> column index
    mapping: dict[str, int]
    mapping_source: Literal["auto", "saved", "user"] | None
    fields: list[ImportFieldOut]
    delivery_date: date | None
    on_duplicate: Literal["skip", "update"]
    total_rows: int
    valid_rows: int
    warning_rows: int
    error_rows: int
    skipped_rows: int
    existing_refs: int
    created_orders: int
    updated_orders: int
    unchanged_orders: int
    geocode: GeocodeProgress
    issues: list[ImportIssue]
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class ImportMappingIn(ApiModel):
    mapping: dict[str, int | None]
    delivery_date: date | None = None


class ImportRowFix(ApiModel):
    """Correct cells of one row (field key -> new text) and/or skip it."""

    values: dict[str, str] | None = None
    skip: bool | None = None


class ImportCommit(ApiModel):
    # Orders whose ref already exists: leave them, or update them (only while still pending).
    on_duplicate: Literal["skip", "update"] = "skip"


class OrderAddressOut(ApiModel):
    id: uuid.UUID
    text: str
    area: str
    pincode: str | None
    landmark: str | None
    location: LatLng | None
    geocode_status: GeocodeStatus
    geocode_confidence: float | None
    # Why the pin needs review (None when it doesn't).
    geocode_reason: GeocodeReason | None
    # Who placed the pin: a provider name, "pincode" (centroid) or "manual".
    geocode_provider: str | None


class PinIn(ApiModel):
    """PATCH /v1/addresses/{id}/pin: a dispatcher's correction."""

    location: LatLng


class PincodeOut(ApiModel):
    """GET /v1/pincodes/{pincode}: the centroid, for context on the review map."""

    pincode: str
    district: str | None
    state: str | None
    location: LatLng
    # "geonames" centroids can be kilometres off; "indiapost" are post-office based.
    source: str


class CarriedOverFrom(ApiModel):
    """The route an order was on when it was left undelivered (#80)."""

    date: date
    plan_id: uuid.UUID
    route_id: uuid.UUID
    vehicle: str | None  # registration number, or the vehicle's name
    driver: str | None
    stop_status: Literal["not_attempted", "failed"]


class OrderRoute(ApiModel):
    """The route an order is on in its current plan (the Orders page's Route column)."""

    plan_id: uuid.UUID
    date: date
    route_id: uuid.UUID
    vehicle: str | None  # registration number, or the vehicle's name
    driver: str | None


class OrderOut(ApiModel):
    id: uuid.UUID
    external_ref: str
    customer_name: str | None
    customer_phone: str | None
    address: OrderAddressOut
    delivery_date: date
    demand: int
    time_window_start_s: int | None
    time_window_end_s: int | None
    cod_paise: int
    status: OrderStatus
    plan_id: uuid.UUID | None
    notes: str | None
    created_at: datetime
    # Carried-over and failed orders only: where they were left (#80).
    carried_over_from: CarriedOverFrom | None = None
    # On a route of its current plan (planned, assigned, out for delivery, delivered...).
    route: OrderRoute | None = None


class OrderTabCounts(ApiModel):
    all: int
    needs_review: int
    unassigned: int
    delivered: int
    failed: int
    needs_replanning: int  # every carried-over order, whatever the date filter


class OrdersReplanIn(ApiModel):
    """POST /v1/orders/replan (#80): carried-over or failed orders to a new delivery date."""

    order_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    delivery_date: date


class OrdersCancelIn(ApiModel):
    """POST /v1/orders/cancel (#80): cancel carried-over or failed orders."""

    order_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


class OrdersChanged(ApiModel):
    updated: int


class OrderList(ApiModel):
    items: list[OrderOut]
    total: int
    page: int
    page_size: int
    counts: OrderTabCounts


# --------------------------------------------------------------------------- plans (#12)

PlanStatus = Literal["draft", "optimizing", "ready", "published", "failed"]
JobStatus = Literal["queued", "running", "done", "failed"]
UnservedReason = Literal["no_location", "too_large", "outside_shifts", "no_room", "removed"]


class PlanCreate(ApiModel):
    date: date
    depot_id: uuid.UUID
    name: str | None = Field(default=None, max_length=100)
    # Default: every active vehicle at the depot.
    vehicle_ids: list[uuid.UUID] | None = Field(default=None, max_length=500)
    # For orders without their own service time (seconds).
    default_service_s: int = Field(default=300, ge=0, le=7200)


class PlanWarning(ApiModel):
    code: str
    level: Literal["high", "info"]
    message: str


class JobOut(ApiModel):
    id: uuid.UUID
    kind: Literal["optimize_plan"]
    plan_id: uuid.UUID | None
    status: JobStatus
    stage: str | None
    progress: float
    result: dict[str, Any] | None
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class UserRef(ApiModel):
    id: uuid.UUID
    name: str


class PlanSavings(ApiModel):
    """Optimized vs the nearest-neighbour baseline ("manual-style planning"). Only reported
    when the optimized plan served at least as many stops as the baseline (fewer km for less
    work wouldn't be a saving)."""

    baseline_distance_m: int
    distance_m: int  # baseline minus optimized (negative if the baseline was shorter)
    percent: float  # of the baseline distance
    # Km saved x the org's cost per km, plus vans saved x its cost per van-day.
    rupees_paise: int
    extra_stops: int  # stops the plan served beyond the baseline (>= 0)
    vans_saved: int  # baseline vans minus the plan's (negative if the plan used more)


class PlanSummary(ApiModel):
    id: uuid.UUID
    date: date
    depot: DepotRef
    depot_location: LatLng | None
    name: str | None
    status: PlanStatus
    error: str | None
    orders: int
    routes: int
    served: int  # stops on routes
    unserved: int
    total_distance_m: int | None
    total_duration_s: int | None
    matrix_source: Literal["osrm", "haversine"] | None
    warnings: list[PlanWarning]
    optimized_at: datetime | None
    created_at: datetime
    baseline_distance_m: int | None
    baseline_served: int | None
    baseline_vehicles: int | None
    savings: PlanSavings | None
    cost_per_km_paise: int
    cost_per_vehicle_day_paise: int
    # Optimistic locking (#14): send it back with every change; a stale one gets 409.
    version: int
    optimized_distance_m: int | None  # total km when the last optimize finished
    # What manual edits cost: total minus optimized km (None until optimized).
    manual_edits_distance_m: int | None
    late_grace_minutes: int
    published_at: datetime | None
    published_by: UserRef | None
    # Demo orgs (#20): "live" (driven by the simulator) or "practice" (changed freely, never
    # reaches drivers); None elsewhere. `view_only`: this user may not change the plan.
    demo_kind: Literal["live", "practice", "visitor"] | None = None
    view_only: bool = False


# How late a stop is (#14): within the org's grace minutes a soft note, beyond it a warning.
Lateness = Literal["grace", "late"]
PlanEventKind = Literal["edit", "undo", "optimize", "publish", "unpublish", "driver_change"]


class PlanChange(ApiModel):
    """The latest change to a plan, for "Edited by Amit Sharma · 14:32"."""

    kind: PlanEventKind
    by: UserRef | None  # None: the system
    at: datetime


class PlanUndo(ApiModel):
    """Whether the current user can undo now, and if not, why (for the button's tooltip)."""

    possible: bool
    message: str | None


class PlanViolations(ApiModel):
    late_stops: int  # beyond the grace minutes
    grace_stops: int  # late, but within the grace minutes
    over_capacity_routes: int
    over_shift_routes: int


RouteStatus = Literal["planned", "in_progress", "completed"]
# not_attempted (#60): the route ended before the driver got to it.
RouteStopStatus = Literal[
    "pending", "arrived", "delivered", "failed", "skipped", "not_attempted"
]  # fmt: skip
FailureReason = Literal["customer_not_available", "address_not_found", "refused", "other"]
# FailureReason: why a delivery failed (#16); "other" needs a note.
# CodeStatus: the customer's delivery code on a delivery (#16): matched; sent but not matched
# (wrong, not entered, too many wrong tries); never sent (no phone, or the text failed).
CodeStatus = Literal["verified", "unverified", "not_sent"]


class RouteStopOut(ApiModel):
    id: uuid.UUID
    sequence: int
    order_id: uuid.UUID
    external_ref: str
    customer_name: str | None
    area: str
    location: LatLng | None
    planned_arrival_s: int | None
    planned_departure_s: int | None
    time_window_start_s: int | None
    time_window_end_s: int | None
    demand: int
    late_s: int  # seconds after the window closed (0 = on time)
    lateness: Lateness | None
    # What the driver did (#71): from the driver app, once the plan is published.
    status: RouteStopStatus = "pending"
    arrived_at: datetime | None = None  # the driver marked arriving (#86: on time)
    completed_at: datetime | None = None
    failure_reason: FailureReason | None = None
    synced_late: bool = False  # the phone sent it over an hour after it happened
    # A delivery photo (#16): GET /v1/stops/{id}/photo gives a short-lived link to it.
    has_photo: bool = False
    code_status: CodeStatus | None = None  # deliveries only
    # Deleted after the org's retention period (#16); has_photo is false then.
    photo_deleted: bool = False
    cod_amount_paise: int = 0  # cash to collect
    cod_collected_paise: int | None = None  # what the driver recorded (deliveries)
    note: str | None = None  # the driver's note on a failed delivery


class PlanRouteOut(ApiModel):
    id: uuid.UUID
    vehicle: VehicleSummary
    capacity: int
    driver: DriverRef | None
    # Encoded polyline (precision 6) of depot -> stops -> depot; "straight" when road data
    # was unavailable (draw it dashed, marked approximate).
    path: str | None
    path_source: Literal["osrm", "straight"] | None
    planned_distance_m: int
    planned_duration_s: int
    planned_start_s: int | None
    planned_end_s: int | None
    load: int
    stops: list[RouteStopOut]
    shift_end_s: int
    over_capacity: int  # load beyond capacity (0 = fits)
    over_shift_s: int  # back this long after the shift ends (0 = in time)
    locked: bool  # edited by hand; "keep my changes" re-optimizes around it
    status: RouteStatus = "planned"
    started_at: datetime | None = None
    completed_at: datetime | None = None  # the driver ended it (#60)
    done: int = 0  # stops delivered, failed or skipped
    # The route ended before the driver got to these (#60): their orders need replanning.
    not_attempted: int = 0


class StopProgress(ApiModel):
    """What the driver did at a stop (the progress fields of RouteStopOut)."""

    id: uuid.UUID
    status: RouteStopStatus
    arrived_at: datetime | None
    completed_at: datetime | None
    failure_reason: FailureReason | None
    synced_late: bool
    has_photo: bool
    code_status: CodeStatus | None
    photo_deleted: bool
    cod_collected_paise: int | None
    note: str | None


class RouteProgress(ApiModel):
    id: uuid.UUID
    status: RouteStatus
    started_at: datetime | None
    completed_at: datetime | None
    done: int
    not_attempted: int
    stops: list[StopProgress]  # in route order


class PlanProgress(ApiModel):
    """GET /v1/plans/{id}/progress (#17): only what changes while drivers work, for the planner
    to poll instead of reloading the whole plan. When `version` differs from the plan on screen,
    the plan itself changed: reload it."""

    plan_id: uuid.UUID
    version: int
    status: PlanStatus
    started: bool
    routes: list[RouteProgress]


class UnservedOut(ApiModel):
    order_id: uuid.UUID
    external_ref: str
    reason: UnservedReason
    customer_name: str | None
    area: str
    location: LatLng | None


class PlanDetail(PlanSummary):
    routes_detail: list[PlanRouteOut]
    unserved_orders: list[UnservedOut]
    latest_job: JobOut | None
    violations: PlanViolations
    last_change: PlanChange | None
    undo: PlanUndo
    # A driver has started (a route in progress, or a stop visited): unpublishing is refused.
    started: bool = False


class PlanEditIn(ApiModel):
    """Move one order (#14): reorder within its route, move it to another route, put an
    unserved order on a route, or take it off its route (`to_route_id` null)."""

    version: int = Field(ge=1)
    order_id: uuid.UUID
    to_route_id: uuid.UUID | None
    # 0-based position in the target route (clamped to its length); ignored when unserving.
    to_index: int = Field(default=0, ge=0)


class PlanVersionIn(ApiModel):
    version: int = Field(ge=1)


class PlanEventOut(ApiModel):
    id: uuid.UUID
    kind: PlanEventKind
    version: int
    by: UserRef | None
    at: datetime
    undone: bool
    detail: dict


class OptimizeIn(ApiModel):
    # Override the solver's time limit (seconds; capped by the server).
    time_limit_s: float | None = Field(default=None, gt=0, le=600)
    # After manual edits (#14): keep the edited (locked) routes as they are, and orders taken
    # off routes unserved, and optimize the rest; false starts over.
    keep_edits: bool = False
    # The plan version the dispatcher saw; a stale one gets 409 plan_changed.
    version: int | None = Field(default=None, ge=1)


class PublishIn(ApiModel):
    version: int = Field(ge=1)
    # Publish even though some stops are late or routes over capacity or past their shift.
    accept_violations: bool = False


class RouteDriverIn(ApiModel):
    version: int = Field(ge=1)
    driver_id: uuid.UUID | None


# --------------------------------------------------------------------------- driver app (#15)


class DriverDepot(ApiModel):
    id: uuid.UUID
    name: str
    address: str | None
    location: LatLng | None


class DriverStop(ApiModel):
    """One stop, as the driver needs it at the door. Never carries the customer's delivery
    code (#16): that is checked on the server only. The one exception is `demo_code`, only on a
    visitor plan's stop (#146: invented customers, "Try the driver app").

    Once the route has ended (#60) the customer's details are left out (name, phone, address,
    landmark, pin, notes are None): the driver no longer needs them, and the app keeps the
    answer on the phone. Statuses and amounts stay for the end-of-day summary."""

    id: uuid.UUID  # route stop
    sequence: int
    status: RouteStopStatus
    order_id: uuid.UUID
    external_ref: str
    customer_name: str | None
    customer_phone: str | None
    address: str | None  # None only once the route has ended
    landmark: str | None
    pincode: str | None
    location: LatLng | None  # None: no pin; the app navigates by address
    time_window_start_s: int | None
    time_window_end_s: int | None
    planned_arrival_s: int | None  # the ETA: when service starts (seconds since midnight)
    planned_departure_s: int | None
    demand: int
    cod_amount_paise: int  # cash to collect (0: prepaid)
    notes: str | None
    completed_at: datetime | None
    # A delivery code reached the customer (#16): ask for it. Never the code itself. False for
    # a route started before codes existed, or a customer with no phone.
    code_sent: bool = False
    # What the driver recorded as collected on a delivery (#60: cash to hand in).
    cod_collected_paise: int | None = None
    # A visitor's demo route only (#146): the code the app shows, labelled as a demo (in real
    # use only the customer has it). None everywhere else, always.
    demo_code: str | None = None


class DriverRoute(ApiModel):
    id: uuid.UUID
    plan_id: uuid.UUID
    status: RouteStatus
    started_at: datetime | None
    completed_at: datetime | None
    vehicle: VehicleSummary
    depot: DriverDepot
    planned_start_s: int | None
    planned_end_s: int | None
    planned_distance_m: int
    planned_duration_s: int
    stops: list[DriverStop]
    # A demo org's route (#146): the app never shares location (and the server drops it).
    demo: bool = False
    # A visitor's route ("Try the driver app"): demo codes, and the photo stays on the phone.
    visitor: bool = False


class DriverToday(ApiModel):
    """GET /v1/driver/today. `route` is None when no route is assigned: the app shows the
    route as withdrawn when it had one cached for this date."""

    date: date  # today in the org's timezone
    timezone: str  # IANA name, e.g. "Asia/Kolkata"
    server_time: datetime  # for the app to spot a wrong phone clock
    route: DriverRoute | None


# --- Driver actions (#16): the app's outbox -------------------------------------------------

StopOutcome = Literal["delivered", "failed"]


class StartRouteIn(ApiModel):
    """POST /v1/driver/routes/{id}/start. `client_action_id` makes a resend safe."""

    client_action_id: uuid.UUID
    # When the driver tapped Start (phone clock; it may have been offline). Clamped to the
    # route's day and to now.
    started_at: datetime | None = None
    location: LatLng | None = None


class RouteStarted(ApiModel):
    route_id: uuid.UUID
    status: RouteStatus
    started_at: datetime | None
    # Reached the server over an hour after it happened (the phone was offline).
    synced_late: bool


class CompleteRouteIn(ApiModel):
    """POST /v1/driver/routes/{id}/complete (#60): end my route. Stops not visited become
    `not_attempted` and their orders `carried_over`, for the dispatcher to replan."""

    client_action_id: uuid.UUID
    # When the driver tapped End route (phone clock). Clamped to the route's start and now.
    completed_at: datetime | None = None
    location: LatLng | None = None


class RouteCompleted(ApiModel):
    route_id: uuid.UUID
    status: RouteStatus
    completed_at: datetime | None
    delivered: int
    failed: int
    not_attempted: int
    # The sum of the cash recorded on deliveries: what the driver hands in.
    cash_collected_paise: int
    synced_late: bool


class CompleteStopIn(ApiModel):
    """POST /v1/driver/stops/{id}/complete.

    - `failed`: `failureReason` (and a `note` for "other").
    - `delivered`: `photoKey` from this stop's photo upload, and `codCollectedPaise` when the
      order has cash to collect (a different amount is recorded and flagged, never refused),
      and `customerCode` if the customer gave one. A wrong or missing code is recorded as
      unverified, never refused."""

    client_action_id: uuid.UUID
    outcome: StopOutcome
    failure_reason: FailureReason | None = None
    note: str | None = Field(default=None, max_length=500)  # required for "other"
    photo_key: str | None = Field(default=None, max_length=200)
    cod_collected_paise: int | None = Field(default=None, ge=0, le=10_000_000_00)
    customer_code: str | None = Field(default=None, pattern=r"^[0-9]{4}$")
    arrived_at: datetime | None = None
    captured_at: datetime | None = None  # when the driver recorded it (phone clock)
    location: LatLng | None = None


class PhotoUpload(ApiModel):
    """POST /v1/driver/stops/{id}/photo-upload: send a multipart/form-data POST to `url` with
    `fields` and then the JPEG as `file` (at most `maxBytes`, before `expiresAt`). Then
    complete the stop with `photoKey: key`."""

    key: str
    url: str
    fields: dict[str, str]
    expires_at: datetime
    max_bytes: int


class CodeCheckIn(ApiModel):
    """POST /v1/driver/stops/{id}/check-code: the code the customer gave."""

    code: str = Field(pattern=r"^[0-9]{4}$")


class CodeCheck(ApiModel):
    """`matched`; `wrong` (`attemptsLeft` more tries); `locked` (too many wrong tries: deliver
    without it, recorded as unverified); `not_sent` (the customer has no code)."""

    result: Literal["matched", "wrong", "locked", "not_sent"]
    attempts_left: int


class CodeSent(ApiModel):
    """POST /v1/driver/stops/{id}/customer-code: a new code was texted to the customer."""

    sent_at: datetime
    sends_left: int


class PodPhotoLink(ApiModel):
    """GET /v1/stops/{id}/photo: the delivery photo, viewable at `url` until `expiresAt`."""

    url: str
    expires_at: datetime


class StopCompleted(ApiModel):
    stop_id: uuid.UUID
    status: RouteStopStatus
    completed_at: datetime | None
    failure_reason: FailureReason | None
    synced_late: bool


# --------------------------------------------------------------------------- tracking (#17)

MAX_PINGS_PER_BATCH = 500


class PingIn(ApiModel):
    """One position fix from the phone. `time` is the fix's time (phone clock; no offset means
    UTC)."""

    time: datetime
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    accuracy_m: float | None = Field(default=None, ge=0)
    speed_mps: float | None = Field(default=None, ge=0)
    heading_deg: float | None = Field(default=None, ge=0, lt=360)
    battery_pct: int | None = Field(default=None, ge=0, le=100)


class PingBatchIn(ApiModel):
    """POST /v1/tracking/pings: what the phone buffered since its last send. Resending a batch is
    safe: a (device, time) already stored is ignored."""

    # The app install's ID (random, kept on the phone).
    device_id: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")
    # The route the driver is on. Pings are kept without it if it isn't theirs or hasn't started.
    route_id: uuid.UUID | None = None
    pings: list[PingIn] = Field(min_length=1, max_length=MAX_PINGS_PER_BATCH)


class DemoDriverAvailability(ApiModel):
    """GET /v1/auth/demo-driver (#146): whether the app should offer "Try the driver app"."""

    available: bool


class PingsAccepted(ApiModel):
    """`stored` were new; `duplicates` were already stored (a resend); `ignored` had a time too
    far in the future or the past to trust."""

    received: int
    stored: int
    duplicates: int
    ignored: int


class LivePosition(ApiModel):
    """A driver's latest position, as published to the org's live channel (#17)."""

    driver_id: uuid.UUID
    route_id: uuid.UUID | None
    vehicle_id: uuid.UUID | None
    time: datetime
    location: LatLng
    accuracy_m: float | None
    speed_mps: float | None
    heading_deg: float | None
    battery_pct: int | None
    # Since when the van has been within 100 m of here (#87: "long idle"). None from older
    # publishers.
    still_since: datetime | None = None


class LiveTicket(ApiModel):
    """POST /v1/live/tickets: open `/v1/live?ticket=...` with it once, before `expiresAt`."""

    ticket: str
    expires_at: datetime


# --------------------------------------------------------------------------- analytics (#19)


class AnalyticsCounts(ApiModel):
    """Totals over some routes of published plans (see app/analytics.py for the rules)."""

    routes: int
    planned_distance_m: int
    tracked_routes: int  # routes with GPS pings
    tracked_planned_distance_m: int  # planned km of those routes: compare with actual
    actual_distance_m: int  # from GPS, over the tracked routes only
    stops: int
    delivered: int
    failed: int
    not_attempted: int
    on_time_eligible: int  # delivered stops with a time window
    on_time: int


class AnalyticsSavings(ApiModel):
    """Km saved vs the nearest-neighbour baseline, over the plans that served exactly the
    baseline's number of stops (#13); plans that served more are counted in extra_*."""

    plans: int
    baseline_distance_m: int
    distance_m: int  # baseline minus planned (negative if the baseline was shorter)
    rupees_paise: int
    extra_plans: int  # plans that served more stops than the baseline (not in the km)
    extra_stops: int


class AnalyticsDay(AnalyticsCounts):
    date: date
    savings: AnalyticsSavings | None  # None when filtering by driver or vehicle


class AnalyticsDriver(AnalyticsCounts):
    driver: DriverRef | None  # None: routes whose driver was deleted


class FailureReasonCount(ApiModel):
    reason: FailureReason
    count: int


class AnalyticsOut(ApiModel):
    """GET /v1/analytics: published plans dated start..end (inclusive, org time zone)."""

    start: date
    end: date
    timezone: str
    totals: AnalyticsCounts
    savings: AnalyticsSavings | None  # None when filtering by driver or vehicle
    daily: list[AnalyticsDay]  # every day of the range, oldest first
    drivers: list[AnalyticsDriver]  # most planned km first
    failure_reasons: list[FailureReasonCount]  # most frequent first


# --------------------------------------------------------------------------- tracking link (#18)

TrackStatus = Literal["scheduled", "on_the_way", "next", "delivered", "failed", "not_delivered"]


class TrackWindow(ApiModel):
    start_s: int
    end_s: int


class TrackVan(ApiModel):
    location: LatLng
    time: datetime


class TrackView(ApiModel):
    """GET /v1/track/{token} (public, no login): one customer's delivery. Clock times are
    seconds since midnight of `date` in `timezone`."""

    org_name: str
    order_ref: str
    date: date
    timezone: str
    status: TrackStatus
    stops_before: int | None  # open stops ahead of this one (while it's still to come)
    eta_s: int | None
    time_window: TrackWindow | None
    completed_at: datetime | None  # delivered or failed
    destination: LatLng | None  # the customer's own pin
    van: TrackVan | None  # only while this stop is next, and only a recent position
    expires_at: datetime


# --------------------------------------------------------------------------- org settings (#88)


class OrgSettings(ApiModel):
    """GET /v1/org/settings: how long the org keeps personal data."""

    gps_retention_days: int  # phone GPS history (#88)
    pod_photo_retention_days: int  # delivery photos (#16)


class OrgSettingsPatch(ApiModel):
    """PATCH /v1/org/settings (org admin): any subset."""

    gps_retention_days: int | None = Field(default=None, ge=1, le=3650)
    pod_photo_retention_days: int | None = Field(default=None, ge=1, le=3650)
