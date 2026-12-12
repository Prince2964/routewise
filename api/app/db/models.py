"""Phase 1 data model. Migrations live in api/migrations; keep them in sync with this file
(tests/test_db_schema.py fails if autogenerate would produce a diff).

Units: distances in whole meters, durations in whole seconds, clock times in seconds since
midnight (as in the optimizer and packages/shared), money in integer paise.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    Index,
    Integer,
    LargeBinary,
    PrimaryKeyConstraint,
    SmallInteger,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import (
    Base,
    IdMixin,
    TenantMixin,
    TimestampMixin,
    gist,
    line,
    point,
    same_org_fk,
    tenant_parent_unique,
)

DAY_S = 86_400

USER_ROLES = ("org_admin", "dispatcher", "driver")
# pincode_fallback: no usable geocode, pinned at the pincode's centroid (#11); needs review.
GEOCODE_STATUSES = ("pending", "ok", "low_confidence", "pincode_fallback", "failed", "manual")
# Why a pin needs review (#11b). NULL when it doesn't.
GEOCODE_REASONS = (
    "pincode_mismatch", "far_from_pincode", "low_confidence", "pincode_fallback", "not_found",
)  # fmt: skip
PINCODE_SOURCES = ("geonames", "indiapost", "test")
IMPORT_STATUSES = ("staged", "validated", "queued", "importing", "geocoding", "done", "failed")
IMPORT_ROW_STATUSES = ("valid", "warning", "error", "skipped")
# pending: in no route; planned: on a draft plan's route; assigned: on a published route (#14).
# carried_over (#60): its route ended without a visit. It needs replanning by a dispatcher, so
# no plan picks it up on its own (plans only take `pending` orders).
ORDER_STATUSES = (
    "pending", "planned", "assigned", "out_for_delivery", "delivered", "failed", "cancelled",
    "carried_over",
)  # fmt: skip
PLAN_STATUSES = ("draft", "optimizing", "ready", "published", "failed")
# Demo org plans (#20): "live" = the plans the simulator drives (view only for visitors),
# "practice" = a plan visitors may change and publish freely (no driver app, no simulator).
DEMO_PLAN_KINDS = ("live", "practice", "visitor")
JOB_KINDS = ("optimize_plan",)
JOB_STATUSES = ("queued", "running", "done", "failed")
ACTIVE_JOB_STATUSES = ("queued", "running")
# Why an order in a plan got no route (#12).
# "removed": a dispatcher took it off its route (#14); re-optimizing with "keep my changes"
# leaves it unserved.
UNSERVED_REASONS = ("no_location", "too_large", "outside_shifts", "no_room", "removed")
MATRIX_SOURCES = ("osrm", "haversine")
ROUTE_STATUSES = ("planned", "in_progress", "completed")  # = RouteStatus in packages/shared
# not_attempted (#60): the route ended before the driver got to it.
ROUTE_STOP_STATUSES = ("pending", "arrived", "delivered", "failed", "skipped", "not_attempted")
POD_OUTCOMES = ("delivered", "failed")
# Why a delivery failed (#16): codes on the wire, translated labels in the app. "other" needs a
# note. = FailureReason in packages/shared.
FAILURE_REASONS = ("customer_not_available", "address_not_found", "refused", "other")
DRIVER_ACTION_KINDS = ("start_route", "complete_stop", "complete_route")
# The customer's delivery code on a delivery (#16): matched; sent but not matched (wrong, not
# entered, or too many wrong tries); or never sent (no phone, or sending failed).
CODE_STATUSES = ("verified", "unverified", "not_sent")
# What happened to a plan, and who did it (#14). Edits and undos also drive undo.
PLAN_EVENT_KINDS = ("edit", "undo", "optimize", "publish", "unpublish", "driver_change")
# #80: what a dispatcher did with an order its route didn't deliver.
ORDER_EVENT_KINDS = ("replanned", "cancelled")

E164 = r"^\+[1-9][0-9]{7,14}$"
PINCODE = r"^[1-9][0-9]{5}$"


def _quoted(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def one_of(column: str, values: tuple[str, ...], name: str | None = None) -> CheckConstraint:
    return CheckConstraint(f"{column} IN ({_quoted(values)})", name=name or column)


def matches(column: str, pattern: str, name: str | None = None) -> CheckConstraint:
    return CheckConstraint(f"{column} IS NULL OR {column} ~ '{pattern}'", name=name or column)


# --------------------------------------------------------------------------- tenants, people


class Org(IdMixin, TimestampMixin, Base):
    __tablename__ = "orgs"

    name: Mapped[str] = mapped_column(Text)
    slug: Mapped[str] = mapped_column(Text, unique=True)
    timezone: Mapped[str] = mapped_column(Text, server_default="Asia/Kolkata")
    # Running cost per km (fuel, wear, driver time), for "₹ saved" in the planner. Default ₹8.
    cost_per_km_paise: Mapped[int] = mapped_column(BigInteger, server_default=text("800"))
    # What a van costs per day it's used (driver, rent, overheads). Default ₹1,800. The solver
    # weighs it against km (so it won't add a van to save a few km), and "1 van fewer" in the
    # planner's ₹ saved uses it.
    cost_per_vehicle_day_paise: Mapped[int] = mapped_column(
        BigInteger, server_default=text("180000")
    )
    # Arriving up to this many minutes after a time window closes is a soft note in the planner
    # ("+3 min"); later than that is a full warning (#14).
    late_grace_minutes: Mapped[int] = mapped_column(Integer, server_default=text("5"))
    # Invented data only (`seed-demo`). Demo login (#15, Google Play review) works only for a
    # driver in a demo org. Not exposed by any endpoint; set by the CLI.
    is_demo: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    # Delivery photos (#16) are deleted this many days after the delivery (app/driver/
    # retention.py); the rest of the proof of delivery stays.
    pod_photo_retention_days: Mapped[int] = mapped_column(Integer, server_default=text("90"))
    # Phone GPS pings (#17) are deleted this many days after they were recorded (#88,
    # app/gps_retention.py). Location data is personal data (DPDP Act 2023).
    gps_retention_days: Mapped[int] = mapped_column(Integer, server_default=text("90"))

    __table_args__ = (
        CheckConstraint("slug ~ '^[a-z0-9][a-z0-9-]{1,62}$'", name="slug"),
        CheckConstraint("cost_per_km_paise >= 0", name="cost_per_km"),
        CheckConstraint("cost_per_vehicle_day_paise >= 0", name="cost_per_vehicle_day"),
        CheckConstraint("late_grace_minutes BETWEEN 0 AND 120", name="late_grace"),
        CheckConstraint("pod_photo_retention_days BETWEEN 1 AND 3650", name="pod_photo_retention"),
        CheckConstraint("gps_retention_days BETWEEN 1 AND 3650", name="gps_retention"),
    )


class User(IdMixin, TenantMixin, TimestampMixin, Base):
    """Console users and drivers. Email and phone are unique among *active* users across all
    orgs (partial unique indexes), so a driver deactivated in one fleet can join another; see
    docs/adr/0001-tenancy.md. Login (email or OTP) only ever matches active users."""

    __tablename__ = "users"

    name: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(Text)
    password_hash: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        tenant_parent_unique("users"),
        one_of("role", USER_ROLES),
        CheckConstraint("email IS NOT NULL OR phone IS NOT NULL", name="email_or_phone"),
        CheckConstraint("email IS NULL OR email = lower(email)", name="email_lowercase"),
        matches("phone", E164),
        Index(
            "uq_users_email_active",
            "email",
            unique=True,
            postgresql_where=text("is_active AND email IS NOT NULL"),
        ),
        Index(
            "uq_users_phone_active",
            "phone",
            unique=True,
            postgresql_where=text("is_active AND phone IS NOT NULL"),
        ),
    )


class Depot(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "depots"

    name: Mapped[str] = mapped_column(Text)
    address: Mapped[str | None] = mapped_column(Text)
    pincode: Mapped[str | None] = mapped_column(Text)
    location: Mapped[object] = mapped_column(point())

    __table_args__ = (
        tenant_parent_unique("depots"),
        matches("pincode", PINCODE),
        gist("depots", "location"),
    )


class Vehicle(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "vehicles"

    # Optional label; the console shows the registration number.
    name: Mapped[str | None] = mapped_column(Text)
    registration_number: Mapped[str | None] = mapped_column(Text)
    vehicle_type: Mapped[str | None] = mapped_column(Text)
    # Load units: the solver's capacity (stop demand uses the same units).
    capacity: Mapped[int] = mapped_column(Integer)
    # Informational until the solver supports a second capacity dimension.
    capacity_kg: Mapped[int | None] = mapped_column(Integer)
    depot_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    shift_start_s: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    shift_end_s: Mapped[int] = mapped_column(Integer, server_default=text(str(DAY_S)))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))

    __table_args__ = (
        tenant_parent_unique("vehicles"),
        UniqueConstraint("org_id", "registration_number"),
        same_org_fk("depot_id", "depots", ondelete="SET NULL (depot_id)"),
        CheckConstraint("capacity >= 0", name="capacity"),
        CheckConstraint("capacity_kg IS NULL OR capacity_kg >= 0", name="capacity_kg"),
        CheckConstraint(
            f"shift_start_s >= 0 AND shift_start_s < shift_end_s AND shift_end_s <= {DAY_S}",
            name="shift",
        ),
    )


class Driver(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "drivers"

    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, unique=True)
    name: Mapped[str] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(Text)
    licence_number: Mapped[str | None] = mapped_column(Text)
    default_vehicle_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))

    __table_args__ = (
        tenant_parent_unique("drivers"),
        same_org_fk("user_id", "users", ondelete="SET NULL (user_id)"),
        same_org_fk("default_vehicle_id", "vehicles", ondelete="SET NULL (default_vehicle_id)"),
        matches("phone", E164),
        # One active driver per phone in an org.
        Index(
            "uq_drivers_org_id_phone_active",
            "org_id",
            "phone",
            unique=True,
            postgresql_where=text("is_active AND phone IS NOT NULL"),
        ),
        # A vehicle is the default for at most one driver (the vehicle form edits this link).
        Index(
            "uq_drivers_org_id_default_vehicle_id",
            "org_id",
            "default_vehicle_id",
            unique=True,
            postgresql_where=text("default_vehicle_id IS NOT NULL"),
        ),
    )


# --------------------------------------------------------------------------- orders


class Address(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "addresses"

    raw_text: Mapped[str] = mapped_column(Text)
    normalized_text: Mapped[str | None] = mapped_column(Text)
    # sha256(normalized text + pincode): the org's address book key, reused by later imports
    # (and their pins, including manual corrections). See app/orders/address.py.
    address_key: Mapped[str | None] = mapped_column(Text)
    pincode: Mapped[str | None] = mapped_column(Text)
    landmark: Mapped[str | None] = mapped_column(Text)
    location: Mapped[object | None] = mapped_column(point(), nullable=True)
    geocode_status: Mapped[str] = mapped_column(Text, server_default="pending")
    geocode_confidence: Mapped[float | None] = mapped_column(Float)
    geocode_provider: Mapped[str | None] = mapped_column(Text)
    geocode_reason: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        tenant_parent_unique("addresses"),
        one_of("geocode_status", GEOCODE_STATUSES),
        CheckConstraint(
            "geocode_reason IS NULL OR geocode_reason IN ("
            + ", ".join(f"'{r}'" for r in GEOCODE_REASONS)
            + ")",
            name="geocode_reason",
        ),
        matches("pincode", PINCODE),
        CheckConstraint(
            "geocode_confidence IS NULL OR geocode_confidence BETWEEN 0 AND 1",
            name="geocode_confidence",
        ),
        gist("addresses", "location"),
        Index(
            "uq_addresses_org_id_address_key",
            "org_id",
            "address_key",
            unique=True,
            postgresql_where=text("address_key IS NOT NULL"),
        ),
    )


class Order(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "orders"

    external_ref: Mapped[str] = mapped_column(Text)
    customer_name: Mapped[str | None] = mapped_column(Text)
    customer_phone: Mapped[str | None] = mapped_column(Text)
    address_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    delivery_date: Mapped[date] = mapped_column(Date)
    demand: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    service_time_s: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    time_window_start_s: Mapped[int | None] = mapped_column(Integer)
    time_window_end_s: Mapped[int | None] = mapped_column(Integer)
    cod_amount_paise: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    status: Mapped[str] = mapped_column(Text, server_default="pending")
    plan_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    notes: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        tenant_parent_unique("orders"),
        UniqueConstraint("org_id", "external_ref"),
        same_org_fk("address_id", "addresses"),
        same_org_fk("plan_id", "plans", ondelete="SET NULL (plan_id)"),
        one_of("status", ORDER_STATUSES),
        matches("customer_phone", E164),
        CheckConstraint("demand >= 0", name="demand"),
        CheckConstraint("service_time_s >= 0", name="service_time"),
        CheckConstraint("cod_amount_paise >= 0", name="cod_amount"),
        CheckConstraint(
            "(time_window_start_s IS NULL) = (time_window_end_s IS NULL) AND "
            f"(time_window_start_s IS NULL OR (time_window_start_s >= 0 AND "
            f"time_window_start_s <= time_window_end_s AND time_window_end_s <= {DAY_S}))",
            name="time_window",
        ),
        Index("ix_orders_org_id_delivery_date_status", "org_id", "delivery_date", "status"),
    )


# --------------------------------------------------------------------------- planning


class Plan(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "plans"

    depot_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    plan_date: Mapped[date] = mapped_column(Date)
    name: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default="draft")
    error: Mapped[str | None] = mapped_column(Text)
    total_distance_m: Mapped[int | None] = mapped_column(BigInteger)
    total_duration_s: Mapped[int | None] = mapped_column(BigInteger)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    # Optimistic locking (#14): +1 on every change (edit, undo, optimize, publish...). Writes
    # send the version they saw; a stale one gets 409 plan_changed.
    version: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    # Total km when the last optimize finished, so the planner can show what manual edits cost.
    optimized_distance_m: Mapped[int | None] = mapped_column(BigInteger)
    # Vehicles to plan with; NULL = every active vehicle at the depot.
    vehicle_ids: Mapped[list | None] = mapped_column(JSONB)
    # Service time for orders that don't set one (seconds).
    default_service_s: Mapped[int] = mapped_column(Integer, server_default=text("300"))
    # Where the last run's distances came from: OSRM roads, or the straight-line fallback.
    matrix_source: Mapped[str | None] = mapped_column(Text)
    # [{"code", "level": "high" | "info", "message"}] from the last run.
    warnings: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    optimized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The nearest-neighbour baseline on the same problem ("manual-style planning", #13):
    # its total distance, how many stops it served and how many vans it used. Savings are only
    # reported when the optimized plan served at least as many stops.
    baseline_distance_m: Mapped[int | None] = mapped_column(BigInteger)
    baseline_served: Mapped[int | None] = mapped_column(Integer)
    baseline_vehicles: Mapped[int | None] = mapped_column(Integer)
    # Demo orgs only (#20): DEMO_PLAN_KINDS, else NULL. A practice plan never reaches a driver's
    # app, the simulator, Live Ops or Analytics; a live one is view only for non-admins.
    demo_kind: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        tenant_parent_unique("plans"),
        same_org_fk("depot_id", "depots"),
        one_of("status", PLAN_STATUSES),
        one_of("demo_kind", DEMO_PLAN_KINDS, name="demo_kind"),
        one_of("matrix_source", MATRIX_SOURCES, name="matrix_source"),
        CheckConstraint("default_service_s BETWEEN 0 AND 7200", name="default_service"),
        CheckConstraint("version >= 1", name="version"),
        same_org_fk("published_by", "users", ondelete="SET NULL (published_by)"),
        Index("ix_plans_org_id_plan_date", "org_id", "plan_date"),
    )


class Route(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "routes"

    plan_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    vehicle_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    driver_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    status: Mapped[str] = mapped_column(Text, server_default="planned")
    planned_distance_m: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    planned_duration_s: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    planned_start_s: Mapped[int | None] = mapped_column(Integer)
    planned_end_s: Mapped[int | None] = mapped_column(Integer)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The line the route follows (depot -> stops -> depot), for the map; and #17's off-route
    # check. "osrm" = along roads, "straight" = straight lines (OSRM was unavailable).
    path: Mapped[object | None] = mapped_column(line(), nullable=True)
    path_source: Mapped[str | None] = mapped_column(Text)
    # A dispatcher edited it (#14): re-optimizing with "keep my changes" leaves it as it is.
    locked: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))

    __table_args__ = (
        tenant_parent_unique("routes"),
        UniqueConstraint("plan_id", "vehicle_id"),  # one route per vehicle per plan
        same_org_fk("plan_id", "plans", ondelete="CASCADE"),
        same_org_fk("vehicle_id", "vehicles"),
        same_org_fk("driver_id", "drivers", ondelete="SET NULL (driver_id)"),
        one_of("status", ROUTE_STATUSES),
        one_of("path_source", ("osrm", "straight"), name="path_source"),
        CheckConstraint(
            "planned_distance_m >= 0 AND planned_duration_s >= 0", name="planned_totals"
        ),
        gist("routes", "path"),
    )


class RouteStop(IdMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "route_stops"

    route_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    # Not unique: a failed order can be planned again on a later route.
    order_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    sequence: Mapped[int] = mapped_column(Integer)
    planned_arrival_s: Mapped[int | None] = mapped_column(Integer)
    planned_departure_s: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(Text, server_default="pending")
    arrived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_reason: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        tenant_parent_unique("route_stops"),
        # Deferred, so reordering stops (#14) can swap sequences inside one transaction.
        UniqueConstraint("route_id", "sequence", deferrable=True, initially="DEFERRED"),
        same_org_fk("route_id", "routes", ondelete="CASCADE"),
        same_org_fk("order_id", "orders"),
        one_of("status", ROUTE_STOP_STATUSES),
        CheckConstraint(
            f"failure_reason IS NULL OR failure_reason IN ({_quoted(FAILURE_REASONS)})",
            name="failure_reason",
        ),
        CheckConstraint("sequence >= 1", name="sequence"),
        CheckConstraint(
            "planned_departure_s IS NULL OR planned_arrival_s IS NULL "
            "OR planned_departure_s >= planned_arrival_s",
            name="planned_times",
        ),
    )


# --------------------------------------------------------------------------- execution


class Pod(IdMixin, TenantMixin, TimestampMixin, Base):
    """Proof of delivery (or of a failed attempt) for a route stop. One per stop: the first
    outcome wins (#16). `created_at` is when it reached the server; `captured_at` when it
    happened on the phone (clamped), and `synced_late` when those are over an hour apart."""

    __tablename__ = "pod"

    # RESTRICT: a stop with proof of delivery can't be deleted.
    route_stop_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    outcome: Mapped[str] = mapped_column(Text)
    photo_key: Mapped[str | None] = mapped_column(Text)
    # The photo was deleted after the org's retention period (the key is cleared then).
    photo_deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    signature_key: Mapped[str | None] = mapped_column(Text)
    code_status: Mapped[str | None] = mapped_column(Text)  # deliveries only: CODE_STATUSES
    failure_reason: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    cod_collected_paise: Mapped[int | None] = mapped_column(BigInteger)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    arrived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    location: Mapped[object | None] = mapped_column(point(), nullable=True)
    synced_late: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    client_action_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)

    __table_args__ = (
        tenant_parent_unique("pod"),
        UniqueConstraint("org_id", "route_stop_id", name="uq_pod_org_id_route_stop_id"),
        same_org_fk("route_stop_id", "route_stops", ondelete="RESTRICT"),
        one_of("outcome", POD_OUTCOMES),
        CheckConstraint("outcome <> 'failed' OR failure_reason IS NOT NULL", name="failure_reason"),
        CheckConstraint(
            f"failure_reason IS NULL OR failure_reason IN ({_quoted(FAILURE_REASONS)})",
            name="failure_reason_code",
        ),
        CheckConstraint(
            "failure_reason IS DISTINCT FROM 'other' OR length(btrim(coalesce(note, ''))) > 0",
            name="other_needs_note",
        ),
        CheckConstraint("note IS NULL OR length(note) <= 500", name="note_length"),
        CheckConstraint(
            "cod_collected_paise IS NULL OR cod_collected_paise >= 0", name="cod_collected"
        ),
        CheckConstraint(
            f"code_status IS NULL OR code_status IN ({_quoted(CODE_STATUSES)})", name="code_status"
        ),
        CheckConstraint(
            "(outcome = 'delivered') = (code_status IS NOT NULL)", name="code_status_on_delivery"
        ),
        gist("pod", "location"),
    )


class DeliveryCode(IdMixin, TenantMixin, TimestampMixin, Base):
    """The customer's delivery code for a stop (#16), made and texted when the route starts.
    Only an HMAC of the code is kept (app/driver/codes.py), never the code: it reaches nobody
    but the customer. `attempts` counts wrong tries (3 lock it); `sends` counts texts (the
    first and the resends). Deleted when the stop gets its outcome."""

    __tablename__ = "delivery_codes"

    route_stop_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    code_hash: Mapped[bytes] = mapped_column(LargeBinary)
    attempts: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    sends: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("org_id", "route_stop_id"),
        same_org_fk("route_stop_id", "route_stops", ondelete="CASCADE"),
        CheckConstraint("attempts >= 0", name="attempts"),
        CheckConstraint("sends >= 0", name="sends"),
        CheckConstraint("length(code_hash) = 32", name="code_hash"),
        Index("ix_delivery_codes_route_stop_id", "route_stop_id"),
    )


class TrackingLink(IdMixin, TenantMixin, TimestampMixin, Base):
    """The customer's tracking link for a stop (#18), made when the route starts. The token is
    derived from the stop (app/tracking_link.py), so it is never stored: only its SHA-256, which
    the public page looks up through `tracking_link_find` (SECURITY DEFINER, before any org is
    known). The page stops working at `expires_at` (the end of the day after the plan's day)."""

    __tablename__ = "tracking_links"

    route_stop_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # When the "on the way" (route started) and "you're next" texts went out.
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("org_id", "route_stop_id"),
        same_org_fk("route_stop_id", "route_stops", ondelete="CASCADE"),
        CheckConstraint("length(token_hash) = 32", name="token_hash"),
        Index("ix_tracking_links_route_stop_id", "route_stop_id"),
    )


class GpsPing(TenantMixin, Base):
    """One position fix. A TimescaleDB hypertable on `time` (1-day chunks), created in the
    migration. Keyed by (device_id, time) so a ping re-sent from an offline queue can be
    inserted with ON CONFLICT DO NOTHING. A device is a phone's app install ID or a hardware
    GPS unit's IMEI; hardware units (Phase 3) may report with no driver."""

    __tablename__ = "gps_pings"

    device_id: Mapped[str] = mapped_column(Text, primary_key=True)
    time: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    driver_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    vehicle_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    route_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    location: Mapped[object] = mapped_column(point())
    accuracy_m: Mapped[float | None] = mapped_column(Float)
    speed_mps: Mapped[float | None] = mapped_column(Float)
    heading_deg: Mapped[float | None] = mapped_column(Float)
    battery_pct: Mapped[int | None] = mapped_column(SmallInteger)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        same_org_fk("driver_id", "drivers"),
        same_org_fk("vehicle_id", "vehicles"),
        same_org_fk("route_id", "routes"),
        CheckConstraint(
            "driver_id IS NOT NULL OR vehicle_id IS NOT NULL", name="driver_or_vehicle"
        ),
        CheckConstraint("battery_pct IS NULL OR battery_pct BETWEEN 0 AND 100", name="battery"),
        CheckConstraint(
            "heading_deg IS NULL OR (heading_deg >= 0 AND heading_deg < 360)", name="heading"
        ),
        Index("ix_gps_pings_org_id_time", "org_id", text("time DESC")),
        Index("ix_gps_pings_driver_id_time", "driver_id", text("time DESC")),
        Index("ix_gps_pings_vehicle_id_time", "vehicle_id", text("time DESC")),
        Index("ix_gps_pings_route_id_time", "route_id", text("time DESC")),
        gist("gps_pings", "location"),
    )


# --------------------------------------------------------------------------- auth


class RefreshToken(IdMixin, TenantMixin, TimestampMixin, Base):
    """One refresh token. Only its SHA-256 hash is stored. Every refresh retires the presented
    token (replaced_at) and issues a new one in the same family (one family per login).
    Presenting a retired token after the grace window revokes the whole family."""

    __tablename__ = "refresh_tokens"

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    family_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    replaced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    user_agent: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        tenant_parent_unique("refresh_tokens"),
        same_org_fk("user_id", "users", ondelete="CASCADE"),
        CheckConstraint("octet_length(token_hash) = 32", name="token_hash"),
    )


class PlanUnserved(TenantMixin, Base):
    """An order in a plan that got no route in its last run, and why."""

    __tablename__ = "plan_unserved"

    plan_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    order_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    reason: Mapped[str] = mapped_column(Text)

    __table_args__ = (
        same_org_fk("plan_id", "plans", ondelete="CASCADE"),
        same_org_fk("order_id", "orders", ondelete="CASCADE"),
        one_of("reason", UNSERVED_REASONS),
        Index("ix_plan_unserved_org_id_plan_id", "org_id", "plan_id"),
        Index("ix_plan_unserved_order_id", "order_id"),
    )


class PlanEvent(IdMixin, TenantMixin, Base):
    """Who changed a plan, how and when (#14): the audit trail, and the undo history.

    `detail` holds IDs and positions only, never personal data. An edit's detail:
    {"orderId", "from": {"routeId" | null, "index", "reason"?}, "to": {"routeId" | null, "index"}}
    (`reason`: the unserved reason it had, to restore it on undo).
    """

    __tablename__ = "plan_events"

    plan_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)  # NULL: the system
    kind: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer)  # the plan's version after this change
    detail: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # edits only
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), sort_order=100
    )

    __table_args__ = (
        same_org_fk("plan_id", "plans", ondelete="CASCADE"),
        same_org_fk("user_id", "users", ondelete="SET NULL (user_id)"),
        one_of("kind", PLAN_EVENT_KINDS),
        Index("ix_plan_events_org_id_plan_id_version", "org_id", "plan_id", "version"),
        Index("ix_plan_events_plan_id", "plan_id"),
        Index("ix_plan_events_user_id", "user_id"),
    )


class OrderEvent(IdMixin, TenantMixin, Base):
    """Who moved or cancelled an order that needed replanning, and when (#80). IDs, dates and
    statuses only, never personal data."""

    __tablename__ = "order_events"

    order_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    kind: Mapped[str] = mapped_column(Text)
    from_status: Mapped[str] = mapped_column(Text)
    from_date: Mapped[date] = mapped_column(Date)
    to_date: Mapped[date | None] = mapped_column(Date)  # replanned only
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), sort_order=100
    )

    __table_args__ = (
        same_org_fk("order_id", "orders", ondelete="CASCADE"),
        same_org_fk("user_id", "users", ondelete="SET NULL (user_id)"),
        one_of("kind", ORDER_EVENT_KINDS),
        Index("ix_order_events_org_id_order_id", "org_id", "order_id"),
        Index("ix_order_events_order_id", "order_id"),
        Index("ix_order_events_user_id", "user_id"),
    )


class DriverAction(IdMixin, TenantMixin, Base):
    """An action from the driver app's outbox (#16), by its client-generated ID. A resend of the
    same `client_action_id` gets `response` back instead of acting twice. Also the record of
    when it happened (`happened_at`, phone time, clamped) and reached the server
    (`created_at`): `synced_late` when that was over an hour later. IDs and statuses only,
    never personal data."""

    __tablename__ = "driver_actions"

    client_action_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    kind: Mapped[str] = mapped_column(Text)
    route_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    route_stop_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    happened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    synced_late: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    status_code: Mapped[int] = mapped_column(Integer)
    response: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), sort_order=100
    )

    __table_args__ = (
        UniqueConstraint("org_id", "client_action_id"),
        same_org_fk("user_id", "users", ondelete="SET NULL (user_id)"),
        same_org_fk("route_id", "routes", ondelete="SET NULL (route_id)"),
        same_org_fk("route_stop_id", "route_stops", ondelete="SET NULL (route_stop_id)"),
        one_of("kind", DRIVER_ACTION_KINDS),
        Index("ix_driver_actions_user_id", "user_id"),
        Index("ix_driver_actions_route_id", "route_id"),
        Index("ix_driver_actions_route_stop_id", "route_stop_id"),
    )


class Job(IdMixin, TenantMixin, TimestampMixin, Base):
    """A background job (#12: optimizing a plan). The worker heartbeats it while it runs; a
    queued or running job without a heartbeat for 2 minutes is failed ("worker stopped").
    One active job per plan, enforced by a partial unique index."""

    __tablename__ = "jobs"

    kind: Mapped[str] = mapped_column(Text)
    plan_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    status: Mapped[str] = mapped_column(Text, server_default="queued")
    stage: Mapped[str | None] = mapped_column(Text)
    progress: Mapped[float] = mapped_column(Float, server_default=text("0"))
    # What the run did, for the console: orders added, routes, unserved, distance...
    result: Mapped[dict | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        tenant_parent_unique("jobs"),
        same_org_fk("plan_id", "plans", ondelete="CASCADE"),
        one_of("kind", JOB_KINDS),
        one_of("status", JOB_STATUSES),
        CheckConstraint("progress BETWEEN 0 AND 1", name="progress"),
        Index(
            "uq_jobs_plan_id_active",
            "plan_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
        Index("ix_jobs_plan_id", "plan_id"),
        Index("ix_jobs_status_heartbeat", "status", "heartbeat_at"),
    )


# --------------------------------------------------------------------------- imports (#11)


class ImportJob(IdMixin, TenantMixin, TimestampMixin, Base):
    """One uploaded orders file, from staging through validation to import and geocoding.
    Counters drive the progress shown in the console. Staged rows (personal data) are deleted
    after the import, or 24 h after upload."""

    __tablename__ = "import_jobs"

    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    filename: Mapped[str] = mapped_column(Text)
    file_kind: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default="staged")
    headers: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    # field -> column index, e.g. {"address": 3, "pincode": 4}
    mapping: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    mapping_source: Mapped[str | None] = mapped_column(Text)
    delivery_date: Mapped[date | None] = mapped_column(Date)
    on_duplicate: Mapped[str] = mapped_column(Text, server_default="skip")
    total_rows: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    valid_rows: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    warning_rows: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    error_rows: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    skipped_rows: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    existing_refs: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    created_orders: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    updated_orders: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    unchanged_orders: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    geocode_total: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    geocode_done: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    geocode_cached: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    geocode_new: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    geocode_low: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    geocode_approx: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    geocode_failed: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        tenant_parent_unique("import_jobs"),
        one_of("status", IMPORT_STATUSES),
        one_of("file_kind", ("csv", "xlsx")),
        one_of("on_duplicate", ("skip", "update")),
        one_of("mapping_source", ("auto", "saved", "user"), name="mapping_source"),
        Index("ix_import_jobs_org_id_created_at", "org_id", text("created_at DESC")),
    )


class ImportRow(TenantMixin, Base):
    """A staged row: the raw cells as uploaded (row_number counts the header as row 1, like a
    spreadsheet), plus the validation result."""

    __tablename__ = "import_rows"

    job_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    row_number: Mapped[int] = mapped_column(Integer, primary_key=True)
    cells: Mapped[list] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(Text, server_default="valid")
    issues: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    parsed: Mapped[dict | None] = mapped_column(JSONB)

    __table_args__ = (
        same_org_fk("job_id", "import_jobs", ondelete="CASCADE"),
        one_of("status", IMPORT_ROW_STATUSES),
        Index("ix_import_rows_org_id_job_id", "org_id", "job_id"),
    )


class ImportMapping(IdMixin, TenantMixin, TimestampMixin, Base):
    """The column mapping an org confirmed for a file layout (keyed by a fingerprint of its
    headers), so next week's file with the same columns maps itself."""

    __tablename__ = "import_mappings"

    fingerprint: Mapped[str] = mapped_column(Text)
    mapping: Mapped[dict] = mapped_column(JSONB)

    __table_args__ = (
        tenant_parent_unique("import_mappings"),
        UniqueConstraint("org_id", "fingerprint"),
    )


# --------------------------------------------------------------------------- reference data


class Pincode(Base):
    """India Post pincodes with a centroid (median of the post offices' coordinates). Global
    reference data, no personal data: the app role can only read it. Loaded with
    `python -m app.cli load-pincodes`; the committed data comes from GeoNames (CC BY 4.0, see the
    README) and app/pincodes.py can rebuild it from another source."""

    __tablename__ = "pincodes"

    pincode: Mapped[str] = mapped_column(Text, primary_key=True)
    district: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str | None] = mapped_column(Text)
    location: Mapped[object] = mapped_column(point())
    offices: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    # Where the centroid came from. GeoNames centroids can be kilometres off, so the
    # distance-from-centroid hint (#11b) ignores them.
    source: Mapped[str] = mapped_column(Text, server_default="geonames")

    __table_args__ = (
        matches("pincode", PINCODE),
        one_of("source", PINCODE_SOURCES),
        gist("pincodes", "location"),
    )


class GeocodeCache(Base):
    """Provider results shared across orgs, so one org's lookup saves the next org a paid
    call. Holds no address text and no customer data: only the address key (a SHA-256 of the
    normalized address and pincode) and what the provider answered. The app role can only
    read and insert (never update, delete or expose it); expired rows are ignored and purged
    with `python -m app.cli purge-geocode-cache`. Manual pin corrections never go here: they
    stay in each org's address book."""

    __tablename__ = "geocode_cache"

    address_key: Mapped[str] = mapped_column(Text, primary_key=True)
    provider: Mapped[str] = mapped_column(Text, primary_key=True)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), primary_key=True, server_default=func.now()
    )
    found: Mapped[bool] = mapped_column(Boolean)
    lat: Mapped[float | None] = mapped_column(Float)
    lng: Mapped[float | None] = mapped_column(Float)
    confidence: Mapped[float | None] = mapped_column(Float)
    pincode: Mapped[str | None] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("octet_length(address_key) = 64", name="address_key"),
        CheckConstraint(
            "NOT found OR (lat BETWEEN -90 AND 90 AND lng BETWEEN -180 AND 180)", name="point"
        ),
        Index("ix_geocode_cache_expires_at", "expires_at"),
    )


class GeocodeUsage(TenantMixin, Base):
    """Geocoding per org, day and provider: paid provider calls, shared-cache hits, address
    book hits (already located) and pincode fallbacks. For future billing; no row data."""

    __tablename__ = "geocode_usage"

    day: Mapped[date] = mapped_column(Date)
    provider: Mapped[str] = mapped_column(Text)
    calls: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    cache_hits: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    known: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    fallbacks: Mapped[int] = mapped_column(Integer, server_default=text("0"))

    __table_args__ = (PrimaryKeyConstraint("org_id", "day", "provider"),)


# Hypertables: table -> (time column, chunk interval). Used by the migration and tests.
HYPERTABLES = {"gps_pings": ("time", "1 day")}

TENANT_TABLES = tuple(
    t.name for t in Base.metadata.sorted_tables if "org_id" in t.c and t.name != "orgs"
)
