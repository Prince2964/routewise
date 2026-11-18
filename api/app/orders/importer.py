"""Orders import, step by step (#11a).

1. stage():     read the file, store its rows (import_rows), suggest a column mapping.
2. validate():  apply the confirmed mapping to every row; row-numbered issues; existing refs.
3. fix_row() / skip: correct one cell or leave a row out; everything is revalidated.
4. run_import() (worker job): upsert addresses (the org's address book) and orders in
   batches, then place pins, updating the job's counters as it goes. Staged rows are deleted
   at the end.

Staged rows hold customer names and phones: they are tenant rows under RLS, never logged, and
deleted after the import (or after `import_retention_s`).
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.models import Address, ImportJob, ImportMapping, ImportRow, Order
from app.deps import set_org
from app.geocode import FakeGeocoder, Geocoder, GeocodeResult, LatLng, pincode_centroid
from app.log import get_logger
from app.orders.address import normalize_address
from app.orders.files import read_table
from app.orders.mapping import check_mapping, fingerprint, suggest_mapping
from app.orders.validate import RowResult, cross_check, validate_row

log = get_logger(__name__)

BATCH = 200
ISSUES_LIMIT = 500


class ImportStateError(ValueError):
    """The import isn't in a state that allows this step."""


# --------------------------------------------------------------------------- staging


async def stage(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    filename: str,
    data: bytes,
    now: datetime,
    retention_s: int,
) -> ImportJob:
    table = read_table(data, filename)
    saved = await session.scalar(
        select(ImportMapping).where(
            ImportMapping.org_id == org_id,
            ImportMapping.fingerprint == fingerprint(table.headers),
        )
    )
    mapping, source = suggest_mapping(table.headers), "auto"
    if saved is not None:
        try:
            mapping, source = check_mapping(saved.mapping, len(table.headers)), "saved"
        except ValueError:
            pass
    job = ImportJob(
        org_id=org_id,
        created_by=user_id,
        filename=filename[-200:],
        file_kind="xlsx" if filename.lower().endswith(".xlsx") else "csv",
        status="staged",
        headers=table.headers,
        mapping=mapping,
        mapping_source=source,
        total_rows=len(table.rows),
        expires_at=now + timedelta(seconds=retention_s),
    )
    session.add(job)
    await session.flush()
    rows = [
        {"org_id": org_id, "job_id": job.id, "row_number": n, "cells": cells, "status": "valid"}
        for n, cells in table.rows
    ]
    for i in range(0, len(rows), 1000):
        await session.execute(ImportRow.__table__.insert(), rows[i : i + 1000])
    return job


# --------------------------------------------------------------------------- validation


def _ref_prefix(job: ImportJob) -> str:
    return f"IMP-{job.id.hex[:6].upper()}"


async def validate(
    session: AsyncSession,
    job: ImportJob,
    *,
    mapping: dict[str, int | None] | None = None,
    delivery_date: date | None = None,
    save_mapping: bool = True,
) -> None:
    """(Re)validate every row with the job's mapping. Skipped rows stay skipped."""
    if job.status not in ("staged", "validated"):
        raise ImportStateError("this import has already started")
    if mapping is not None:
        confirmed = check_mapping(mapping, len(job.headers))
        if confirmed != job.mapping:
            job.mapping_source = "user"
        job.mapping = confirmed
    if delivery_date is not None:
        job.delivery_date = delivery_date
    default_date = job.delivery_date or (date.today() + timedelta(days=1))
    job.delivery_date = default_date
    if save_mapping and mapping is not None:
        await _save_mapping(session, job)

    rows = list(
        await session.scalars(
            select(ImportRow)
            .where(ImportRow.org_id == job.org_id, ImportRow.job_id == job.id)
            .order_by(ImportRow.row_number)
        )
    )
    results: list[RowResult] = []
    skipped: set[int] = set()
    for row in rows:
        if row.status == "skipped":
            skipped.add(row.row_number)
        results.append(
            validate_row(
                row.row_number, row.cells, job.mapping,
                default_date=default_date, ref_prefix=_ref_prefix(job),
            )
        )  # fmt: skip
    cross_check([r for r in results if r.row_number not in skipped])
    existing = await _existing_orders(session, job.org_id, results)

    existing_count = 0
    for r in results:
        if r.parsed is None or r.row_number in skipped or r.status == "error":
            continue  # only rows that would be imported count
        status = existing.get(r.parsed["externalRef"])
        if status is not None:
            existing_count += 1
            r.parsed["existingStatus"] = status
            if status != "pending":
                r.warn(
                    "externalRef",
                    f"Order {r.parsed['externalRef']} already exists and is {status}; "
                    "it won't be changed",
                )

    updates = [
        {
            "job_id": job.id,
            "row_number": r.row_number,
            "status": "skipped" if r.row_number in skipped else r.status,
            "issues": r.issues,
            "parsed": r.parsed,
        }
        for r in results
    ]
    for i in range(0, len(updates), 1000):
        await session.execute(update(ImportRow), updates[i : i + 1000])

    counted = [u["status"] for u in updates]
    job.valid_rows = counted.count("valid")
    job.warning_rows = counted.count("warning")
    job.error_rows = counted.count("error")
    job.skipped_rows = counted.count("skipped")
    job.existing_refs = existing_count
    job.status = "validated"


async def _save_mapping(session: AsyncSession, job: ImportJob) -> None:
    fp = fingerprint(job.headers)
    saved = await session.scalar(
        select(ImportMapping).where(
            ImportMapping.org_id == job.org_id, ImportMapping.fingerprint == fp
        )
    )
    if saved is None:
        session.add(ImportMapping(org_id=job.org_id, fingerprint=fp, mapping=job.mapping))
    else:
        saved.mapping = job.mapping


async def _existing_orders(
    session: AsyncSession, org_id: uuid.UUID, results: list[RowResult]
) -> dict[str, str]:
    refs = sorted({r.parsed["externalRef"] for r in results if r.parsed})
    found: dict[str, str] = {}
    for i in range(0, len(refs), 1000):
        rows = await session.execute(
            select(Order.external_ref, Order.status).where(
                Order.org_id == org_id, Order.external_ref.in_(refs[i : i + 1000])
            )
        )
        found.update({ref: status for ref, status in rows})
    return found


async def fix_row(
    session: AsyncSession,
    job: ImportJob,
    row_number: int,
    *,
    values: dict[str, str] | None = None,
    skip: bool | None = None,
) -> None:
    """Change cells of one row (by field) and/or skip it, then revalidate the file."""
    if job.status != "validated":
        raise ImportStateError("confirm the column mapping first")
    row = await session.scalar(
        select(ImportRow).where(
            ImportRow.org_id == job.org_id,
            ImportRow.job_id == job.id,
            ImportRow.row_number == row_number,
        )
    )
    if row is None:
        raise LookupError("row not found")
    if values:
        cells = list(row.cells)
        for field_key, value in values.items():
            col = job.mapping.get(field_key)
            if col is None:
                raise ValueError(f"{field_key} isn't mapped to a column")
            cells[col] = value.strip()[:1000]
        row.cells = cells
    if skip is not None:
        row.status = "skipped" if skip else "valid"
    await session.flush()
    await validate(session, job, save_mapping=False)


async def issues(session: AsyncSession, job: ImportJob) -> list[dict[str, Any]]:
    """Row-numbered issues for the console (errors first), with the current cell values."""
    rows = await session.scalars(
        select(ImportRow)
        .where(
            ImportRow.org_id == job.org_id,
            ImportRow.job_id == job.id,
            ImportRow.status.in_(("error", "warning")),
        )
        .order_by(ImportRow.status, ImportRow.row_number)  # "error" < "warning"
        .limit(ISSUES_LIMIT)
    )
    out = []
    for row in rows:
        for issue in row.issues:
            col = job.mapping.get(issue["field"])
            if issue["field"] == "timeWindow" and "timeWindowStart" in job.mapping:
                col = None
            value = row.cells[col] if col is not None and col < len(row.cells) else None
            out.append({"row": row.row_number, **issue, "value": value})
    return out


# --------------------------------------------------------------------------- the import job

Sessions = async_sessionmaker[AsyncSession]


async def _job(session: AsyncSession, org_id: uuid.UUID, job_id: uuid.UUID) -> ImportJob:
    job = await session.scalar(
        select(ImportJob).where(ImportJob.org_id == org_id, ImportJob.id == job_id)
    )
    if job is None:
        raise LookupError("import job not found")
    return job


def make_geocoder(settings: Settings, sessions: Sessions, org_id: uuid.UUID) -> Geocoder | None:
    if settings.geocoder == "fake":

        async def centroid(pincode: str) -> LatLng | None:
            async with sessions() as s, s.begin():
                await set_org(s, org_id)
                return await pincode_centroid(s, pincode)

        return FakeGeocoder(centroid)
    return None  # "pincode": centroid only


async def run_import(
    sessions: Sessions,
    settings: Settings,
    org_id: uuid.UUID,
    job_id: uuid.UUID,
    *,
    now: Callable[[], datetime],
    geocoder: Geocoder | None = None,
    on_progress: Callable[[], Awaitable[None]] | None = None,
) -> None:
    """The worker job. Each batch is its own transaction (scoped to the org), so progress is
    visible while it runs and a failure keeps what was already imported."""
    try:
        address_ids = await _import_rows(sessions, org_id, job_id, now)
        await _geocode(sessions, settings, org_id, job_id, address_ids, geocoder, on_progress)
        async with sessions() as s, s.begin():
            await set_org(s, org_id)
            job = await _job(s, org_id, job_id)
            job.status = "done"
            job.finished_at = now()
            await s.execute(
                delete(ImportRow).where(ImportRow.org_id == org_id, ImportRow.job_id == job_id)
            )
        log.info("import done", job_id=str(job_id), org_id=str(org_id))
    except Exception as exc:
        # Never log row data: only the error type.
        log.exception("import failed", job_id=str(job_id), error=type(exc).__name__)
        async with sessions() as s, s.begin():
            await set_org(s, org_id)
            job = await _job(s, org_id, job_id)
            job.status = "failed"
            job.error = "The import stopped unexpectedly. Orders imported so far were kept."
            job.finished_at = now()
        raise


async def _import_rows(
    sessions: Sessions, org_id: uuid.UUID, job_id: uuid.UUID, now: Callable[[], datetime]
) -> list[uuid.UUID]:
    async with sessions() as s, s.begin():
        await set_org(s, org_id)
        job = await _job(s, org_id, job_id)
        if job.status != "queued":
            raise ImportStateError(f"job is {job.status}")
        job.status, job.started_at = "importing", now()
        on_duplicate = job.on_duplicate
        numbers = list(
            await s.scalars(
                select(ImportRow.row_number)
                .where(
                    ImportRow.org_id == org_id,
                    ImportRow.job_id == job_id,
                    ImportRow.status.in_(("valid", "warning")),
                )
                .order_by(ImportRow.row_number)
            )
        )

    address_ids: list[uuid.UUID] = []
    for i in range(0, len(numbers), BATCH):
        async with sessions() as s, s.begin():
            await set_org(s, org_id)
            rows = list(
                await s.scalars(
                    select(ImportRow).where(
                        ImportRow.org_id == org_id,
                        ImportRow.job_id == job_id,
                        ImportRow.row_number.in_(numbers[i : i + BATCH]),
                    )
                )
            )
            created, updated, unchanged, ids = await _upsert_batch(
                s, org_id, [r.parsed for r in rows], on_duplicate
            )
            address_ids.extend(ids)
            job = await _job(s, org_id, job_id)
            job.created_orders += created
            job.updated_orders += updated
            job.unchanged_orders += unchanged
    return list(dict.fromkeys(address_ids))


async def _upsert_batch(
    s: AsyncSession, org_id: uuid.UUID, items: list[dict], on_duplicate: str
) -> tuple[int, int, int, list[uuid.UUID]]:
    keys = {p["addressKey"] for p in items}
    addresses = {
        a.address_key: a
        for a in await s.scalars(
            select(Address).where(Address.org_id == org_id, Address.address_key.in_(keys))
        )
    }
    for p in items:
        if p["addressKey"] not in addresses:
            a = Address(
                org_id=org_id,
                raw_text=p["address"],
                normalized_text=normalize_address(p["address"], p["pincode"]),
                address_key=p["addressKey"],
                pincode=p["pincode"],
                landmark=p["landmark"],
                geocode_status="pending",
            )
            s.add(a)
            addresses[p["addressKey"]] = a
    await s.flush()

    refs = [p["externalRef"] for p in items]
    existing = {
        o.external_ref: o
        for o in await s.scalars(
            select(Order).where(Order.org_id == org_id, Order.external_ref.in_(refs))
        )
    }
    created = updated = unchanged = 0
    touched: list[uuid.UUID] = []
    for p in items:
        values = {
            "customer_name": p["customerName"],
            "customer_phone": p["customerPhone"],
            "address_id": addresses[p["addressKey"]].id,
            "delivery_date": date.fromisoformat(p["deliveryDate"]),
            "demand": p["demand"],
            "time_window_start_s": p["windowStart"],
            "time_window_end_s": p["windowEnd"],
            "cod_amount_paise": p["codPaise"],
            "notes": p["notes"],
        }
        order = existing.get(p["externalRef"])
        if order is None:
            s.add(Order(org_id=org_id, external_ref=p["externalRef"], **values))
            created += 1
        elif on_duplicate == "update" and order.status == "pending":
            for k, v in values.items():
                setattr(order, k, v)
            updated += 1
        else:
            unchanged += 1
            continue
        touched.append(addresses[p["addressKey"]].id)
    await s.flush()
    return created, updated, unchanged, touched


async def _geocode(
    sessions: Sessions,
    settings: Settings,
    org_id: uuid.UUID,
    job_id: uuid.UUID,
    address_ids: list[uuid.UUID],
    geocoder: Geocoder | None,
    on_progress: Callable[[], Awaitable[None]] | None,
) -> None:
    async with sessions() as s, s.begin():
        await set_org(s, org_id)
        job = await _job(s, org_id, job_id)
        job.status = "geocoding"
        job.geocode_total = len(address_ids)
        pending = set(
            await s.scalars(
                select(Address.id).where(
                    Address.org_id == org_id,
                    Address.id.in_(address_ids),
                    Address.geocode_status == "pending",
                )
            )
        ) if address_ids else set()  # fmt: skip
        # Already located (an earlier import, or a pin a dispatcher fixed): reused, free.
        job.geocode_cached = len(address_ids) - len(pending)
        job.geocode_done = job.geocode_cached

    todo = [a for a in address_ids if a in pending]
    for i in range(0, len(todo), 25):
        async with sessions() as s, s.begin():
            await set_org(s, org_id)
            counts = {"new": 0, "low": 0, "approx": 0, "failed": 0}
            for a in await s.scalars(
                select(Address).where(Address.org_id == org_id, Address.id.in_(todo[i : i + 25]))
            ):
                outcome = await _locate(s, settings, a, geocoder)
                counts[outcome] += 1
                if outcome == "low":
                    counts["new"] += 1
            job = await _job(s, org_id, job_id)
            job.geocode_new += counts["new"]
            job.geocode_low += counts["low"]
            job.geocode_approx += counts["approx"]
            job.geocode_failed += counts["failed"]
            job.geocode_done += counts["new"] + counts["approx"] + counts["failed"]
        if on_progress:
            await on_progress()


async def _locate(
    s: AsyncSession, settings: Settings, a: Address, geocoder: Geocoder | None
) -> str:
    """Place one address: provider result, else the pincode centroid, else failed."""
    result: GeocodeResult | None = None
    if geocoder is not None:
        query = ", ".join(p for p in (a.raw_text, a.landmark) if p)
        result = await geocoder.geocode(query, a.pincode)
    if result is not None:
        a.location = _point(result.location)
        a.geocode_confidence = result.confidence
        a.geocode_provider = result.provider
        ok = result.confidence >= settings.geocode_min_confidence
        a.geocode_status = "ok" if ok else "low_confidence"
        return "new" if ok else "low"
    centroid = await pincode_centroid(s, a.pincode)
    if centroid is not None:
        a.location = _point(centroid)
        a.geocode_confidence = None
        a.geocode_provider = "pincode"
        a.geocode_status = "pincode_fallback"
        return "approx"
    a.geocode_status = "failed"
    return "failed"


def _point(p: LatLng) -> str:
    return f"SRID=4326;POINT({p.lng} {p.lat})"  # PostGIS order: lng, lat
