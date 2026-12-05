"""Orders and the orders import (#11). Console roles only; drivers get 403.

    POST   /v1/imports                      upload a CSV/XLSX -> staged rows + suggested mapping
    PUT    /v1/imports/{id}/mapping         confirm the mapping -> row-numbered issues
    PATCH  /v1/imports/{id}/rows/{row}      fix a row's cells, or skip/unskip it
    POST   /v1/imports/{id}/commit          import valid rows in the background (202)
    GET    /v1/imports/{id}                 status, counts, issues, geocoding progress
    DELETE /v1/imports/{id}                 discard a staged import
    GET    /v1/orders                       list with tabs, search and paging
    GET    /v1/orders/{id}
    POST   /v1/orders/replan                carried-over / failed orders to a new date (#80)
    POST   /v1/orders/cancel                cancel carried-over / failed orders (#80)
    GET    /v1/orders/template?format=csv|xlsx

Customer names and phones are personal data: they stay in tenant tables (RLS) and are never
logged; staged rows are deleted after the import or when they expire.
"""

from __future__ import annotations

import csv
import io
import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import (
    APIRouter,
    Depends,
    File,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from geoalchemy2 import Geometry
from sqlalchemy import Select, and_, case, cast, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import Now, TenantSession, require_role
from app.auth.tokens import AccessClaims
from app.db.models import Address, ImportJob, ImportRow, Order, Pincode, RouteStop
from app.deps import get_resources, set_org
from app.errors import AppError, field_error
from app.log import get_logger
from app.orders import importer, replan
from app.orders.address import area_of
from app.orders.files import MAX_BYTES, FileError
from app.orders.mapping import FIELDS, TEMPLATE_HEADERS
from app.schemas import (
    CarriedOverFrom,
    GeocodeProgress,
    ImportCommit,
    ImportFieldOut,
    ImportIssue,
    ImportMappingIn,
    ImportOut,
    ImportRowFix,
    LatLng,
    OrderAddressOut,
    OrderList,
    OrderOut,
    OrderRoute,
    OrdersCancelIn,
    OrdersChanged,
    OrdersReplanIn,
    OrderTabCounts,
    PincodeOut,
    PinIn,
)

router = APIRouter()
log = get_logger(__name__)

Console = Annotated[AccessClaims, Depends(require_role("org_admin", "dispatcher"))]
FIELD_OUT = [ImportFieldOut(key=f.key, label=f.label, required=f.required, example=f.example)
             for f in FIELDS]  # fmt: skip


def not_found(what: str) -> AppError:
    return AppError(f"{what} not found", code="not_found", status_code=404)


def conflict(message: str) -> AppError:
    return AppError(message, code="conflict", status_code=409)


async def _job(session: AsyncSession, claims: AccessClaims, job_id: uuid.UUID) -> ImportJob:
    job = await session.scalar(
        select(ImportJob).where(ImportJob.org_id == claims.org_id, ImportJob.id == job_id)
    )
    if job is None:
        raise not_found("import")
    return job


async def import_out(session: AsyncSession, job: ImportJob) -> ImportOut:
    sample = list(
        await session.scalars(
            select(ImportRow.cells)
            .where(ImportRow.org_id == job.org_id, ImportRow.job_id == job.id)
            .order_by(ImportRow.row_number)
            .limit(5)
        )
    )
    issues = await importer.issues(session, job) if job.status == "validated" else []
    return ImportOut(
        id=job.id,
        filename=job.filename,
        file_kind=job.file_kind,
        status=job.status,
        headers=job.headers,
        sample_rows=sample,
        mapping=job.mapping,
        mapping_source=job.mapping_source,
        fields=FIELD_OUT,
        delivery_date=job.delivery_date,
        on_duplicate=job.on_duplicate,
        total_rows=job.total_rows,
        valid_rows=job.valid_rows,
        warning_rows=job.warning_rows,
        error_rows=job.error_rows,
        skipped_rows=job.skipped_rows,
        existing_refs=job.existing_refs,
        created_orders=job.created_orders,
        updated_orders=job.updated_orders,
        unchanged_orders=job.unchanged_orders,
        geocode=GeocodeProgress(
            total=job.geocode_total,
            done=job.geocode_done,
            cached=job.geocode_cached,
            new=job.geocode_new,
            low=job.geocode_low,
            approx=job.geocode_approx,
            failed=job.geocode_failed,
        ),
        issues=[ImportIssue(**i) for i in issues],
        error=job.error,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
    )


# --------------------------------------------------------------------------- imports


@router.post(
    "/imports",
    response_model=ImportOut,
    status_code=status.HTTP_201_CREATED,
    tags=["imports"],
    summary="Upload an orders file (CSV or XLSX)",
)
async def upload(
    request: Request,
    claims: Console,
    session: TenantSession,
    now: Now,
    file: Annotated[UploadFile, File(description="CSV or XLSX, up to 5 MB / 5,000 rows")],
) -> ImportOut:
    data = await file.read(MAX_BYTES + 1)
    try:
        job = await importer.stage(
            session,
            org_id=claims.org_id,
            user_id=claims.user_id,
            filename=file.filename or "orders.csv",
            data=data,
            now=now,
            retention_s=request.app.state.settings.import_retention_s,
        )
    except FileError as exc:
        raise field_error("file", _cap(str(exc)), code="invalid_file", status_code=422) from None
    await session.refresh(job)
    log.info("import staged", job_id=str(job.id), rows=job.total_rows, kind=job.file_kind)
    await request.app.state.jobs.enqueue(
        "purge_import",
        defer_s=request.app.state.settings.import_retention_s,
        org_id=str(claims.org_id),
        job_id=str(job.id),
    )
    return await import_out(session, job)


@router.get("/imports/{job_id}", response_model=ImportOut, tags=["imports"])
async def get_import(job_id: uuid.UUID, claims: Console, session: TenantSession) -> ImportOut:
    return await import_out(session, await _job(session, claims, job_id))


@router.put("/imports/{job_id}/mapping", response_model=ImportOut, tags=["imports"])
async def confirm_mapping(
    job_id: uuid.UUID, body: ImportMappingIn, claims: Console, session: TenantSession
) -> ImportOut:
    job = await _job(session, claims, job_id)
    try:
        await importer.validate(
            session, job, mapping=body.mapping, delivery_date=body.delivery_date
        )
    except importer.ImportStateError as exc:
        raise conflict(_cap(str(exc))) from None
    except ValueError as exc:
        raise field_error("mapping", _cap(str(exc)), code="validation_error", status_code=422)
    await session.flush()
    return await import_out(session, job)


@router.patch("/imports/{job_id}/rows/{row_number}", response_model=ImportOut, tags=["imports"])
async def fix_row(
    job_id: uuid.UUID,
    row_number: int,
    body: ImportRowFix,
    claims: Console,
    session: TenantSession,
) -> ImportOut:
    job = await _job(session, claims, job_id)
    try:
        await importer.fix_row(session, job, row_number, values=body.values, skip=body.skip)
    except importer.ImportStateError as exc:
        raise conflict(_cap(str(exc))) from None
    except LookupError:
        raise not_found("row") from None
    except ValueError as exc:
        raise field_error("values", _cap(str(exc)), code="validation_error", status_code=422)
    await session.flush()
    return await import_out(session, job)


@router.post(
    "/imports/{job_id}/commit",
    response_model=ImportOut,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["imports"],
    summary="Import the valid rows (runs in the background)",
)
async def commit(
    request: Request, job_id: uuid.UUID, body: ImportCommit, claims: Console
) -> ImportOut:
    # Its own transaction, committed before the job is enqueued, so the worker always finds
    # the job "queued" (and an inline queue in tests never waits on this request's locks).
    async with get_resources(request).sessions() as session:
        async with session.begin():
            await set_org(session, claims.org_id)
            job = await _job(session, claims, job_id)
            if job.status != "validated":
                raise conflict("Confirm the column mapping before importing")
            if job.valid_rows + job.warning_rows == 0:
                raise conflict("There are no valid rows to import")
            job.status = "queued"
            job.on_duplicate = body.on_duplicate
        await request.app.state.jobs.enqueue(
            "import_orders", org_id=str(claims.org_id), job_id=str(job_id)
        )
        async with session.begin():
            await set_org(session, claims.org_id)
            return await import_out(session, await _job(session, claims, job_id))


@router.delete("/imports/{job_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["imports"])
async def discard(job_id: uuid.UUID, claims: Console, session: TenantSession) -> Response:
    job = await _job(session, claims, job_id)
    if job.status not in ("staged", "validated"):
        raise conflict("This import has already started")
    await session.delete(job)  # its rows go with it (ON DELETE CASCADE)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _cap(message: str) -> str:
    return message[:1].upper() + message[1:]


# --------------------------------------------------------------------------- template

EXAMPLES = [
    ["ORD-24811", "Neha Gupta", "90000 00003", "A-12, Block C, Saket, New Delhi", "Near PVR",
     "110017", "2", "1250", "09:00-12:00", "", "Call before delivery"],
    ["ORD-24812", "Rohit Malhotra", "+91 90000 00007", "B-45, Sector 18, Noida", "",
     "201301", "1", "0", "10am-1pm", "", ""],
]  # fmt: skip


@router.get("/orders/template", tags=["orders"], summary="Download the orders template")
async def template(claims: Console, format: Literal["csv", "xlsx"] = "xlsx") -> Response:
    headers = [h for h, _ in TEMPLATE_HEADERS]
    if format == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(headers)
        w.writerows(EXAMPLES)
        return Response(
            "﻿" + buf.getvalue(),  # BOM: Excel opens it as UTF-8 (₹ survives)
            media_type="text/csv; charset=utf-8",
            headers={"content-disposition": 'attachment; filename="routewise-orders.csv"'},
        )
    return Response(
        _xlsx_template(headers),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"content-disposition": 'attachment; filename="routewise-orders.xlsx"'},
    )


def _xlsx_template(headers: list[str]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "Orders"
    ws.append(headers)
    for row in EXAMPLES:
        ws.append(row)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for col, width in zip("ABCDEFGHIJK", (12, 18, 16, 40, 18, 9, 7, 9, 14, 13, 28), strict=True):
        ws.column_dimensions[col].width = width
    # Keep phones, pincodes and refs as text (Excel would drop the leading +, or round).
    for col in "ACF":
        for cell in ws[col][1:]:
            cell.number_format = "@"
    ws.freeze_panes = "A2"
    info = wb.create_sheet("Instructions")
    for line in (
        ["How to fill in this template"],
        [],
        ["Address", "Required. House/flat, street, area, city. Put the pincode in its column."],
        ["Pincode", "6 digits. Without it, pins are less accurate."],
        ["Phone", "10-digit mobile; +91 is added. Any spacing is fine."],
        ["COD (₹)", "Amount to collect in rupees, e.g. 1250 or 1,250.50. Blank or 0 = prepaid."],
        ["Time window", "e.g. 09:00-12:00, 10am-1pm or 2-5pm. Blank = any time."],
        ["Delivery date", "e.g. 18/11/2026 (day first). Blank = the date chosen when uploading."],
        ["Units", "Packages for this stop. Blank = 1."],
        ["Order ref", ("Your order or AWB number, unique. Re-uploading the same ref updates "
                       "or skips the order instead of creating a duplicate.")],
        [],
        [("Your own column names are fine too: RouteWise matches common ones (Mobile No, "
          "Consignee, AWB, Amount to collect, Slot...) and lets you confirm them.")],
    ):  # fmt: skip
        info.append(line)
    info["A1"].font = Font(bold=True, size=13)
    info.column_dimensions["A"].width = 16
    info.column_dimensions["B"].width = 90
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


# --------------------------------------------------------------------------- orders

REVIEW = ("low_confidence", "pincode_fallback", "failed")
Tab = Literal["all", "needs_review", "unassigned", "delivered", "failed", "needs_replanning"]
# Tabs that list orders of every date: a carried-over order waits whatever its old date was.
ANY_DATE_TABS = ("needs_replanning",)


def _tab_condition(tab: Tab):
    return {
        "all": None,
        "needs_review": Address.geocode_status.in_(REVIEW),
        "unassigned": and_(Order.plan_id.is_(None), Order.status == "pending"),
        "delivered": Order.status == "delivered",
        "failed": Order.status == "failed",
        "needs_replanning": Order.status == "carried_over",
    }[tab]


def _escape_like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@router.get("/orders", response_model=OrderList, tags=["orders"], summary="List orders")
async def list_orders(
    claims: Console,
    session: TenantSession,
    delivery_date: Annotated[date | None, Query(alias="date")] = None,
    tab: Tab = "all",
    q: Annotated[str | None, Query(max_length=100)] = None,
    from_route: Annotated[uuid.UUID | None, Query(alias="fromRoute")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200, alias="pageSize")] = 25,
) -> OrderList:
    base = (
        select(Order, Address)
        .join(Address, and_(Address.org_id == Order.org_id, Address.id == Order.address_id))
        .where(Order.org_id == claims.org_id)
    )
    if from_route:  # the orders a route left undelivered (the planner links here, #80)
        base = base.where(
            Order.id.in_(
                select(RouteStop.order_id).where(
                    RouteStop.org_id == claims.org_id,
                    RouteStop.route_id == from_route,
                    RouteStop.status.in_(replan.LEFT_STOP_STATUSES),
                )
            )
        )
    if q and (term := q.strip()):
        like = f"%{_escape_like(term)}%"
        digits = "".join(c for c in term if c.isdigit())
        conds = [
            Order.external_ref.ilike(like, escape="\\"),
            Order.customer_name.ilike(like, escape="\\"),
            Address.raw_text.ilike(like, escape="\\"),
        ]
        if len(digits) >= 3:
            conds.append(Order.customer_phone.like(f"%{digits}%"))
        base = base.where(or_(*conds))

    on_date = Order.delivery_date == delivery_date if delivery_date else true()
    counts = await _counts(session, base, delivery_date)
    stmt = base if tab in ANY_DATE_TABS else base.where(on_date)
    if (cond := _tab_condition(tab)) is not None:
        stmt = stmt.where(cond)
    total = await session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    point = cast(Address.location, Geometry)
    rows = await session.execute(
        stmt.add_columns(func.ST_Y(point), func.ST_X(point))
        .order_by(Order.time_window_start_s.asc().nulls_last(), Order.external_ref)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    rows = rows.all()
    left = await replan.last_attempts(
        session, claims.org_id, [o.id for o, *_ in rows if o.status in replan.REPLANNABLE]
    )
    on = await replan.current_routes(
        session, claims.org_id, [o.id for o, *_ in rows if o.plan_id is not None]
    )
    items = [_order_out(o, a, lat, lng, left.get(o.id), on.get(o.id)) for o, a, lat, lng in rows]
    return OrderList(items=items, total=total, page=page, page_size=page_size, counts=counts)


async def _counts(
    session: AsyncSession, base: Select, delivery_date: date | None
) -> OrderTabCounts:
    sub = base.subquery()
    o, a = sub.c, sub.c
    on_date = o.delivery_date == delivery_date if delivery_date else true()

    def n(cond, *, any_date: bool = False) -> object:
        return func.count(case((cond if any_date else and_(on_date, cond), 1)))

    row = (
        await session.execute(
            select(
                n(true()),
                n(a.geocode_status.in_(REVIEW)),
                n(and_(o.plan_id.is_(None), o.status == "pending")),
                n(o.status == "delivered"),
                n(o.status == "failed"),
                n(o.status == "carried_over", any_date=True),
            ).select_from(sub)
        )
    ).one()
    return OrderTabCounts(
        all=row[0], needs_review=row[1], unassigned=row[2], delivered=row[3], failed=row[4],
        needs_replanning=row[5],
    )  # fmt: skip


def _address_out(a: Address, lat: float | None, lng: float | None) -> OrderAddressOut:
    return OrderAddressOut(
        id=a.id,
        text=a.raw_text,
        area=area_of(a.raw_text),
        pincode=a.pincode,
        landmark=a.landmark,
        location=LatLng(lat=lat, lng=lng) if lat is not None and lng is not None else None,
        geocode_status=a.geocode_status,
        geocode_confidence=a.geocode_confidence,
        geocode_reason=a.geocode_reason,
        geocode_provider=a.geocode_provider,
    )


def _order_out(
    o: Order, a: Address, lat: float | None, lng: float | None,
    left: replan.LastAttempt | None = None, on: replan.OnRoute | None = None,
) -> OrderOut:  # fmt: skip
    return OrderOut(
        id=o.id,
        external_ref=o.external_ref,
        customer_name=o.customer_name,
        customer_phone=o.customer_phone,
        address=_address_out(a, lat, lng),
        delivery_date=o.delivery_date,
        demand=o.demand,
        time_window_start_s=o.time_window_start_s,
        time_window_end_s=o.time_window_end_s,
        cod_paise=o.cod_amount_paise,
        status=o.status,
        plan_id=o.plan_id,
        notes=o.notes,
        created_at=o.created_at,
        carried_over_from=CarriedOverFrom(
            date=left.date, plan_id=left.plan_id, route_id=left.route_id, vehicle=left.vehicle,
            driver=left.driver, stop_status=left.stop_status,
        )
        if left
        else None,
        route=OrderRoute(
            plan_id=on.plan_id, date=on.date, route_id=on.route_id, vehicle=on.vehicle,
            driver=on.driver,
        )
        if on
        else None,
    )  # fmt: skip


@router.get("/orders/{order_id}", response_model=OrderOut, tags=["orders"])
async def get_order(order_id: uuid.UUID, claims: Console, session: TenantSession) -> OrderOut:
    point = cast(Address.location, Geometry)
    row = (
        await session.execute(
            select(Order, Address, func.ST_Y(point), func.ST_X(point))
            .join(Address, and_(Address.org_id == Order.org_id, Address.id == Order.address_id))
            .where(Order.org_id == claims.org_id, Order.id == order_id)
        )
    ).first()
    if row is None:
        raise not_found("order")
    left = await replan.last_attempts(session, claims.org_id, [order_id])
    on = await replan.current_routes(session, claims.org_id, [order_id])
    return _order_out(*row, left.get(order_id), on.get(order_id))


@router.post(
    "/orders/replan",
    response_model=OrdersChanged,
    tags=["orders"],
    summary="Move carried-over or failed orders to a new delivery date (#80)",
    responses={409: {"description": "orders_changed"}},
)
async def replan_orders(
    body: OrdersReplanIn, claims: Console, session: TenantSession, now: Now
) -> OrdersChanged:
    n = await replan.change(
        session, org_id=claims.org_id, user_id=claims.user_id, order_ids=body.order_ids,
        kind="replanned", to_date=body.delivery_date, now=now,
    )  # fmt: skip
    return OrdersChanged(updated=n)


@router.post(
    "/orders/cancel",
    response_model=OrdersChanged,
    tags=["orders"],
    summary="Cancel carried-over or failed orders (#80)",
    responses={409: {"description": "orders_changed"}},
)
async def cancel_orders(
    body: OrdersCancelIn, claims: Console, session: TenantSession, now: Now
) -> OrdersChanged:
    n = await replan.change(
        session, org_id=claims.org_id, user_id=claims.user_id, order_ids=body.order_ids,
        kind="cancelled", to_date=None, now=now,
    )  # fmt: skip
    return OrdersChanged(updated=n)


# --------------------------------------------------------------------------- pin review

# Roughly India (with the islands): catches swapped or zero coordinates.
INDIA_LAT, INDIA_LNG = (6.0, 37.5), (68.0, 98.0)


@router.patch(
    "/addresses/{address_id}/pin",
    response_model=OrderAddressOut,
    tags=["orders"],
    summary="Correct a pin (every order at this address, and future imports of it)",
)
async def set_pin(
    address_id: uuid.UUID, body: PinIn, claims: Console, session: TenantSession
) -> OrderAddressOut:
    lat, lng = body.location.lat, body.location.lng
    if not (INDIA_LAT[0] <= lat <= INDIA_LAT[1] and INDIA_LNG[0] <= lng <= INDIA_LNG[1]):
        raise field_error(
            "location", "That point is outside India: check latitude and longitude",
            code="validation_error", status_code=422,
        )  # fmt: skip
    a = await session.scalar(
        select(Address).where(Address.org_id == claims.org_id, Address.id == address_id)
    )
    if a is None:
        raise not_found("address")
    # The org's own address book only: manual pins never go into the shared cache.
    a.location = f"SRID=4326;POINT({lng} {lat})"
    a.geocode_status = "manual"
    a.geocode_reason = None
    a.geocode_confidence = 1.0
    a.geocode_provider = "manual"
    await session.flush()
    log.info("pin corrected", address_id=str(a.id))
    return _address_out(a, lat, lng)


@router.get(
    "/pincodes/{pincode}", response_model=PincodeOut, tags=["orders"], summary="Pincode centroid"
)
async def get_pincode(pincode: str, claims: Console, session: TenantSession) -> PincodeOut:
    point = cast(Pincode.location, Geometry)
    row = (
        await session.execute(
            select(Pincode, func.ST_Y(point), func.ST_X(point)).where(Pincode.pincode == pincode)
        )
    ).first()
    if row is None:
        raise not_found("pincode")
    p, lat, lng = row
    return PincodeOut(
        pincode=p.pincode, district=p.district, state=p.state,
        location=LatLng(lat=lat, lng=lng), source=p.source,
    )  # fmt: skip
