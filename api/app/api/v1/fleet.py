"""Vehicles, drivers and depots (#10). Console users read and write; only org admins delete;
drivers get 403. Queries run in a TenantSession (RLS) and also filter by org_id explicitly.

A driver is a `drivers` row plus a `users` row (role driver) that the OTP login finds by phone.
Both are created together and kept in sync (name, phone, active). Deactivating a driver, or
changing their phone, revokes their refresh tokens (`revoke_all_for_user`), so the driver app
is signed out within one access-token lifetime.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response, status
from geoalchemy2 import Geometry
from sqlalchemy import cast, exists, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import repository as auth_repo
from app.auth.deps import Now, TenantSession, require_role
from app.auth.tokens import AccessClaims
from app.db.models import Depot, Driver, GpsPing, Route, User, Vehicle
from app.errors import AppError, field_error
from app.registration import normalize_registration
from app.schemas import (
    DAY_S,
    DepotCreate,
    DepotOut,
    DepotRef,
    DriverCreate,
    DriverOut,
    DriverRef,
    DriverUpdate,
    LatLng,
    VehicleCreate,
    VehicleOut,
    VehicleSummary,
    VehicleUpdate,
)

router = APIRouter()

Console = Annotated[AccessClaims, Depends(require_role("org_admin", "dispatcher"))]
Admin = Annotated[AccessClaims, Depends(require_role("org_admin"))]

# Constraint or index name -> (field, message) for 409s the forms can show under a field.
CONFLICTS = {
    "uq_vehicles_org_id_registration_number": (
        "registrationNumber",
        "A vehicle with this registration number already exists",
    ),
    "uq_users_phone_active": ("phone", "This phone number is already registered"),
    "uq_users_email_active": ("email", "This email is already registered"),
    "uq_drivers_org_id_phone_active": ("phone", "Another driver already uses this phone number"),
    "uq_drivers_org_id_default_vehicle_id": (
        "defaultVehicleId",
        "This vehicle is already another driver's default",
    ),
}


def not_found(what: str) -> AppError:
    return AppError(f"{what} not found", code="not_found", status_code=404)


async def flush(session: AsyncSession) -> None:
    """Flush, turning unique violations into field-level 409s."""
    try:
        await session.flush()
    except IntegrityError as exc:
        name = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if name in CONFLICTS:
            raise field_error(*CONFLICTS[name]) from None
        raise


def require_fields(body: Any, names: Sequence[str]) -> None:
    """PATCH: these fields may be omitted but not sent as null."""
    for name in names:
        if name in body.model_fields_set and getattr(body, name) is None:
            camel = body.model_fields[name].alias or name
            raise field_error(
                camel, "this field can't be empty", code="validation_error", status_code=422
            )


def check_shift(start: int, end: int) -> None:
    if not 0 <= start < end <= DAY_S:
        raise field_error(
            "shiftEndS", "the shift must end after it starts", code="validation_error",
            status_code=422,
        )  # fmt: skip


async def _get(session: AsyncSession, model: Any, org_id: uuid.UUID, id_: uuid.UUID, what: str):
    row = await session.scalar(select(model).where(model.org_id == org_id, model.id == id_))
    if row is None:
        raise not_found(what)
    return row


async def _exists_in_org(
    session: AsyncSession, model: Any, org_id: uuid.UUID, id_: uuid.UUID, field: str, what: str
) -> None:
    found = await session.scalar(select(exists().where(model.org_id == org_id, model.id == id_)))
    if not found:
        raise field_error(field, f"{what} not found", code="validation_error", status_code=422)


# --------------------------------------------------------------------------- depots


def _depot_query(org_id: uuid.UUID):
    point = cast(Depot.location, Geometry)
    return select(Depot, func.ST_Y(point), func.ST_X(point)).where(Depot.org_id == org_id)


def depot_out(d: Depot, lat: float, lng: float) -> DepotOut:
    return DepotOut(
        id=d.id, name=d.name, address=d.address, pincode=d.pincode,
        location=LatLng(lat=lat, lng=lng),
    )  # fmt: skip


@router.get("/depots", response_model=list[DepotOut], tags=["depots"], summary="List depots")
async def list_depots(claims: Console, session: TenantSession) -> list[DepotOut]:
    rows = await session.execute(_depot_query(claims.org_id).order_by(Depot.name, Depot.id))
    return [depot_out(*row) for row in rows]


@router.post(
    "/depots",
    response_model=DepotOut,
    status_code=status.HTTP_201_CREATED,
    tags=["depots"],
    summary="Add a depot (admin)",
)
async def create_depot(body: DepotCreate, claims: Admin, session: TenantSession) -> DepotOut:
    depot = Depot(
        org_id=claims.org_id,
        name=body.name,
        address=body.address,
        pincode=body.pincode,
        # PostGIS order is lng, lat.
        location=f"SRID=4326;POINT({body.location.lng} {body.location.lat})",
    )
    session.add(depot)
    await flush(session)
    row = (await session.execute(_depot_query(claims.org_id).where(Depot.id == depot.id))).one()
    return depot_out(*row)


# --------------------------------------------------------------------------- vehicles


async def vehicles_out(
    session: AsyncSession, org_id: uuid.UUID, vehicles: Sequence[Vehicle]
) -> list[VehicleOut]:
    ids = [v.id for v in vehicles]
    depot_ids = {v.depot_id for v in vehicles if v.depot_id}
    depots = {
        d.id: d
        for d in await session.scalars(
            select(Depot).where(Depot.org_id == org_id, Depot.id.in_(depot_ids))
        )
    } if depot_ids else {}  # fmt: skip
    drivers = {
        d.default_vehicle_id: d
        for d in await session.scalars(
            select(Driver).where(Driver.org_id == org_id, Driver.default_vehicle_id.in_(ids))
        )
    } if ids else {}  # fmt: skip
    out = []
    for v in vehicles:
        depot, driver = depots.get(v.depot_id), drivers.get(v.id)
        out.append(
            VehicleOut(
                id=v.id,
                registration_number=v.registration_number,
                registration_unusual=_unusual(v.registration_number),
                name=v.name,
                vehicle_type=v.vehicle_type,
                capacity=v.capacity,
                capacity_kg=v.capacity_kg,
                depot=DepotRef(id=depot.id, name=depot.name) if depot else None,
                shift_start_s=v.shift_start_s,
                shift_end_s=v.shift_end_s,
                default_driver=DriverRef(id=driver.id, name=driver.name) if driver else None,
                is_active=v.is_active,
                created_at=v.created_at,
                updated_at=v.updated_at,
            )
        )
    return out


def _unusual(reg: str | None) -> bool:
    if not reg:
        return False
    try:
        return normalize_registration(reg).unusual
    except ValueError:
        return True


async def set_default_driver(
    session: AsyncSession, org_id: uuid.UUID, vehicle: Vehicle, driver_id: uuid.UUID | None
) -> None:
    """Make `driver_id` this vehicle's only default driver (moving it off any other driver and
    moving that driver off their previous vehicle), or clear it."""
    current = await session.scalars(
        select(Driver).where(Driver.org_id == org_id, Driver.default_vehicle_id == vehicle.id)
    )
    for d in current:
        if d.id != driver_id:
            d.default_vehicle_id = None
    await flush(session)
    if driver_id is not None:
        driver = await session.scalar(
            select(Driver).where(Driver.org_id == org_id, Driver.id == driver_id)
        )
        if driver is None:
            raise field_error(
                "defaultDriverId", "driver not found", code="validation_error", status_code=422
            )
        driver.default_vehicle_id = vehicle.id
        await flush(session)


@router.get("/vehicles", response_model=list[VehicleOut], tags=["vehicles"], summary="List")
async def list_vehicles(
    claims: Console,
    session: TenantSession,
    q: Annotated[str | None, Query(max_length=100, description="Registration or driver")] = None,
    type: Annotated[str | None, Query(max_length=60)] = None,
    active: bool | None = None,
    depot: uuid.UUID | None = None,
) -> list[VehicleOut]:
    stmt = select(Vehicle).where(Vehicle.org_id == claims.org_id)
    if q and (term := q.strip()):
        like = f"%{_escape_like(term)}%"
        compact = f"%{_escape_like(''.join(c for c in term.upper() if c.isalnum()))}%"
        driver_match = exists().where(
            Driver.org_id == Vehicle.org_id,
            Driver.default_vehicle_id == Vehicle.id,
            Driver.name.ilike(like, escape="\\"),
        )
        stmt = stmt.where(
            or_(
                func.regexp_replace(Vehicle.registration_number, "[^A-Z0-9]", "", "g").like(
                    compact, escape="\\"
                ),
                Vehicle.vehicle_type.ilike(like, escape="\\"),
                driver_match,
            )
        )
    if type:
        stmt = stmt.where(Vehicle.vehicle_type == type)
    if active is not None:
        stmt = stmt.where(Vehicle.is_active.is_(active))
    if depot:
        stmt = stmt.where(Vehicle.depot_id == depot)
    rows = list(await session.scalars(stmt.order_by(Vehicle.registration_number, Vehicle.id)))
    return await vehicles_out(session, claims.org_id, rows)


def _escape_like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@router.get("/vehicles/{vehicle_id}", response_model=VehicleOut, tags=["vehicles"])
async def get_vehicle(vehicle_id: uuid.UUID, claims: Console, session: TenantSession) -> VehicleOut:
    v = await _get(session, Vehicle, claims.org_id, vehicle_id, "vehicle")
    return (await vehicles_out(session, claims.org_id, [v]))[0]


@router.post(
    "/vehicles",
    response_model=VehicleOut,
    status_code=status.HTTP_201_CREATED,
    tags=["vehicles"],
)
async def create_vehicle(
    body: VehicleCreate, claims: Console, session: TenantSession
) -> VehicleOut:
    check_shift(body.shift_start_s, body.shift_end_s)
    if body.depot_id:
        await _exists_in_org(session, Depot, claims.org_id, body.depot_id, "depotId", "depot")
    v = Vehicle(
        org_id=claims.org_id,
        registration_number=body.registration_number,
        vehicle_type=body.vehicle_type,
        capacity=body.capacity,
        capacity_kg=body.capacity_kg,
        depot_id=body.depot_id,
        shift_start_s=body.shift_start_s,
        shift_end_s=body.shift_end_s,
        is_active=body.is_active,
    )
    session.add(v)
    await flush(session)
    if body.default_driver_id:
        await set_default_driver(session, claims.org_id, v, body.default_driver_id)
    await session.refresh(v)
    return (await vehicles_out(session, claims.org_id, [v]))[0]


@router.patch("/vehicles/{vehicle_id}", response_model=VehicleOut, tags=["vehicles"])
async def update_vehicle(
    vehicle_id: uuid.UUID, body: VehicleUpdate, claims: Console, session: TenantSession
) -> VehicleOut:
    v = await _get(session, Vehicle, claims.org_id, vehicle_id, "vehicle")
    sent = body.model_fields_set
    require_fields(
        body,
        ["registration_number", "capacity", "shift_start_s", "shift_end_s", "is_active"],
    )
    check_shift(
        body.shift_start_s if "shift_start_s" in sent else v.shift_start_s,
        body.shift_end_s if "shift_end_s" in sent else v.shift_end_s,
    )
    if "depot_id" in sent and body.depot_id:
        await _exists_in_org(session, Depot, claims.org_id, body.depot_id, "depotId", "depot")
    for name in (
        "registration_number", "vehicle_type", "capacity", "capacity_kg", "depot_id",
        "shift_start_s", "shift_end_s", "is_active",
    ):  # fmt: skip
        if name in sent:
            setattr(v, name, getattr(body, name))
    await flush(session)
    if "default_driver_id" in sent:
        await set_default_driver(session, claims.org_id, v, body.default_driver_id)
    await session.refresh(v)
    return (await vehicles_out(session, claims.org_id, [v]))[0]


@router.delete(
    "/vehicles/{vehicle_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["vehicles"],
    summary="Delete a vehicle that has never been used (admin)",
)
async def delete_vehicle(vehicle_id: uuid.UUID, claims: Admin, session: TenantSession) -> Response:
    v = await _get(session, Vehicle, claims.org_id, vehicle_id, "vehicle")
    used = await session.scalar(
        select(
            exists().where(Route.org_id == claims.org_id, Route.vehicle_id == v.id)
            | exists().where(GpsPing.org_id == claims.org_id, GpsPing.vehicle_id == v.id)
        )
    )
    if used:
        raise in_use("vehicle")
    await session.delete(v)
    await flush(session)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def in_use(what: str) -> AppError:
    return AppError(
        f"this {what} has routes or tracking history; deactivate it instead",
        code="in_use",
        status_code=409,
    )


# --------------------------------------------------------------------------- drivers


async def drivers_out(
    session: AsyncSession, org_id: uuid.UUID, drivers: Sequence[Driver]
) -> list[DriverOut]:
    vehicle_ids = {d.default_vehicle_id for d in drivers if d.default_vehicle_id}
    vehicles = {
        v.id: v
        for v in await session.scalars(
            select(Vehicle).where(Vehicle.org_id == org_id, Vehicle.id.in_(vehicle_ids))
        )
    } if vehicle_ids else {}  # fmt: skip
    depot_ids = {v.depot_id for v in vehicles.values() if v.depot_id}
    depots = {
        d.id: d
        for d in await session.scalars(
            select(Depot).where(Depot.org_id == org_id, Depot.id.in_(depot_ids))
        )
    } if depot_ids else {}  # fmt: skip
    out = []
    for d in drivers:
        v = vehicles.get(d.default_vehicle_id)
        depot = depots.get(v.depot_id) if v else None
        out.append(
            DriverOut(
                id=d.id,
                user_id=d.user_id,
                name=d.name,
                phone=d.phone,
                licence_number=d.licence_number,
                default_vehicle=VehicleSummary(
                    id=v.id,
                    registration_number=v.registration_number,
                    vehicle_type=v.vehicle_type,
                )
                if v
                else None,
                depot=DepotRef(id=depot.id, name=depot.name) if depot else None,
                is_active=d.is_active,
                created_at=d.created_at,
                updated_at=d.updated_at,
            )
        )
    return out


@router.get("/drivers", response_model=list[DriverOut], tags=["drivers"], summary="List")
async def list_drivers(
    claims: Console,
    session: TenantSession,
    q: Annotated[str | None, Query(max_length=100, description="Name or phone")] = None,
    active: bool | None = None,
    depot: uuid.UUID | None = None,
) -> list[DriverOut]:
    stmt = select(Driver).where(Driver.org_id == claims.org_id)
    if q and (term := q.strip()):
        like = f"%{_escape_like(term)}%"
        digits = "".join(c for c in term if c.isdigit())
        conds = [Driver.name.ilike(like, escape="\\")]
        if digits:
            conds.append(Driver.phone.like(f"%{digits}%"))
        stmt = stmt.where(or_(*conds))
    if active is not None:
        stmt = stmt.where(Driver.is_active.is_(active))
    if depot:
        stmt = stmt.where(
            exists().where(
                Vehicle.org_id == Driver.org_id,
                Vehicle.id == Driver.default_vehicle_id,
                Vehicle.depot_id == depot,
            )
        )
    rows = list(await session.scalars(stmt.order_by(Driver.name, Driver.id)))
    return await drivers_out(session, claims.org_id, rows)


@router.get("/drivers/{driver_id}", response_model=DriverOut, tags=["drivers"])
async def get_driver(driver_id: uuid.UUID, claims: Console, session: TenantSession) -> DriverOut:
    d = await _get(session, Driver, claims.org_id, driver_id, "driver")
    return (await drivers_out(session, claims.org_id, [d]))[0]


async def set_default_vehicle(
    session: AsyncSession, org_id: uuid.UUID, driver: Driver, vehicle_id: uuid.UUID | None
) -> None:
    """Give the driver this default vehicle, moving it off any other driver."""
    if vehicle_id is not None:
        await _exists_in_org(session, Vehicle, org_id, vehicle_id, "defaultVehicleId", "vehicle")
        others = await session.scalars(
            select(Driver).where(
                Driver.org_id == org_id,
                Driver.default_vehicle_id == vehicle_id,
                Driver.id != driver.id,
            )
        )
        for other in others:
            other.default_vehicle_id = None
        await flush(session)
    driver.default_vehicle_id = vehicle_id
    await flush(session)


@router.post(
    "/drivers",
    response_model=DriverOut,
    status_code=status.HTTP_201_CREATED,
    tags=["drivers"],
)
async def create_driver(body: DriverCreate, claims: Console, session: TenantSession) -> DriverOut:
    user = User(
        org_id=claims.org_id,
        name=body.name,
        role="driver",
        phone=body.phone,
        is_active=body.is_active,
    )
    session.add(user)
    await flush(session)
    driver = Driver(
        org_id=claims.org_id,
        user_id=user.id,
        name=body.name,
        phone=body.phone,
        licence_number=body.licence_number,
        is_active=body.is_active,
    )
    session.add(driver)
    await flush(session)
    if body.default_vehicle_id:
        await set_default_vehicle(session, claims.org_id, driver, body.default_vehicle_id)
    await session.refresh(driver)
    return (await drivers_out(session, claims.org_id, [driver]))[0]


@router.patch("/drivers/{driver_id}", response_model=DriverOut, tags=["drivers"])
async def update_driver(
    driver_id: uuid.UUID,
    body: DriverUpdate,
    claims: Console,
    session: TenantSession,
    now: Now,
) -> DriverOut:
    driver = await _get(session, Driver, claims.org_id, driver_id, "driver")
    sent = body.model_fields_set
    require_fields(body, ["name", "phone", "is_active"])
    user = (
        await session.scalar(
            select(User).where(User.org_id == claims.org_id, User.id == driver.user_id)
        )
        if driver.user_id
        else None
    )
    phone_changed = "phone" in sent and body.phone != driver.phone
    deactivated = "is_active" in sent and driver.is_active and not body.is_active

    for name in ("name", "phone", "licence_number", "is_active"):
        if name in sent:
            setattr(driver, name, getattr(body, name))
    if user is None and driver.phone:
        # A driver created before #10 (no login yet): give them one.
        user = User(
            org_id=claims.org_id, name=driver.name, role="driver", phone=driver.phone,
            is_active=driver.is_active,
        )  # fmt: skip
        session.add(user)
        await flush(session)
        driver.user_id = user.id
    elif user is not None:
        user.name, user.phone, user.is_active = driver.name, driver.phone, driver.is_active
    await flush(session)

    if user is not None and (phone_changed or deactivated):
        await auth_repo.revoke_all_for_user(session, user.id, now)
    if "default_vehicle_id" in sent:
        await set_default_vehicle(session, claims.org_id, driver, body.default_vehicle_id)
    await session.refresh(driver)
    return (await drivers_out(session, claims.org_id, [driver]))[0]


@router.delete(
    "/drivers/{driver_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["drivers"],
    summary="Delete a driver who has never driven a route (admin)",
)
async def delete_driver(
    driver_id: uuid.UUID, claims: Admin, session: TenantSession, now: Now
) -> Response:
    driver = await _get(session, Driver, claims.org_id, driver_id, "driver")
    used = await session.scalar(
        select(
            exists().where(Route.org_id == claims.org_id, Route.driver_id == driver.id)
            | exists().where(GpsPing.org_id == claims.org_id, GpsPing.driver_id == driver.id)
        )
    )
    if used:
        raise in_use("driver")
    user_id = driver.user_id
    await session.delete(driver)
    await flush(session)
    if user_id is not None:
        await auth_repo.revoke_all_for_user(session, user_id, now)
        user = await session.scalar(
            select(User).where(User.org_id == claims.org_id, User.id == user_id)
        )
        if user is not None and user.role == "driver":
            await session.delete(user)  # its refresh tokens go with it (ON DELETE CASCADE)
            await flush(session)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
