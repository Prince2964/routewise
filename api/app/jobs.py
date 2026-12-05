"""Background jobs (#11, reused by #12's optimizer): an arq queue on Redis, and the worker.

    python -m app.worker          # runs the jobs below

The API enqueues by name with `JobQueue.enqueue(name, **kwargs)`. Every job carries its org,
and each transaction inside it sets that org (RLS), exactly like a request.

Tests use `InlineQueue`, which runs the job in the same process before returning.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import delete, select

from app import gps_retention, tracking_link
from app.config import Settings
from app.db.models import ImportJob, ImportRow
from app.deps import Resources, set_org
from app.driver.codes import send_route_codes
from app.driver.retention import purge_expired
from app.geocode.factory import make_geocoder
from app.log import get_logger
from app.orders.importer import run_import
from app.plans.runner import run_optimize

log = get_logger(__name__)


def utc_now() -> datetime:
    return datetime.now(UTC)


# --------------------------------------------------------------------------- the jobs
# Signature: (ctx, **kwargs). ctx carries "resources", "settings", "sms_sender",
# "demo_sms_sender" and "photo_store" (and "now" in tests).


async def import_orders(ctx: dict[str, Any], *, org_id: str, job_id: str) -> None:
    resources: Resources = ctx["resources"]
    settings: Settings = ctx["settings"]
    org, job = uuid.UUID(org_id), uuid.UUID(job_id)
    await run_import(
        resources.sessions,
        settings,
        org,
        job,
        now=ctx.get("now", utc_now),
        geocoder=ctx.get("geocoder")
        or make_geocoder(settings, resources.sessions, org, redis=resources.redis),
    )


async def purge_import(ctx: dict[str, Any], *, org_id: str, job_id: str) -> None:
    """Delete a staged import's rows (personal data) once it has expired unused."""
    resources: Resources = ctx["resources"]
    org, job_uuid = uuid.UUID(org_id), uuid.UUID(job_id)
    async with resources.sessions() as s, s.begin():
        await set_org(s, org)
        job = await s.scalar(
            select(ImportJob).where(ImportJob.org_id == org, ImportJob.id == job_uuid)
        )
        if job is None or job.status in ("queued", "importing", "geocoding"):
            return
        await s.execute(
            delete(ImportRow).where(ImportRow.org_id == org, ImportRow.job_id == job_uuid)
        )
        if job.status in ("staged", "validated"):
            await s.delete(job)


async def optimize_plan(
    ctx: dict[str, Any],
    *,
    org_id: str,
    job_id: str,
    time_limit_s: float | None = None,
    keep_edits: bool = False,
) -> None:
    resources: Resources = ctx["resources"]
    await run_optimize(
        resources.sessions,
        ctx["settings"],
        uuid.UUID(org_id),
        uuid.UUID(job_id),
        now=ctx.get("now", utc_now),
        pool=ctx.get("solver_pool"),
        osrm_fetch=ctx.get("osrm_fetch"),
        time_limit=time_limit_s,
        keep_edits=keep_edits,
    )


async def send_delivery_codes(ctx: dict[str, Any], *, org_id: str, route_id: str) -> None:
    """Text each customer on a route that just started their delivery code (#16)."""
    resources: Resources = ctx["resources"]
    await send_route_codes(
        resources.sessions, ctx["settings"], uuid.UUID(org_id), uuid.UUID(route_id),
        sms=ctx["sms_sender"], demo_sms=ctx["demo_sms_sender"], now=ctx.get("now", utc_now)(),
    )  # fmt: skip


async def send_tracking_links(ctx: dict[str, Any], *, org_id: str, route_id: str) -> None:
    """Text each customer on a route that just started their tracking link (#18)."""
    resources: Resources = ctx["resources"]
    await tracking_link.send_route_links(
        resources.sessions, ctx["settings"], uuid.UUID(org_id), uuid.UUID(route_id),
        sms=ctx["sms_sender"], demo_sms=ctx["demo_sms_sender"], now=ctx.get("now", utc_now)(),
    )  # fmt: skip


async def notify_next_stop(ctx: dict[str, Any], *, org_id: str, route_id: str) -> None:
    """A stop was done: tell the route's next customer they're next (#18)."""
    resources: Resources = ctx["resources"]
    await tracking_link.notify_next(
        resources.sessions, ctx["settings"], uuid.UUID(org_id), uuid.UUID(route_id),
        sms=ctx["sms_sender"], demo_sms=ctx["demo_sms_sender"], now=ctx.get("now", utc_now)(),
    )  # fmt: skip


async def purge_pod_photos(ctx: dict[str, Any]) -> None:
    """Daily (worker cron): delete delivery photos past each org's retention, and stale codes."""
    resources: Resources = ctx["resources"]
    await purge_expired(resources.sessions, ctx["photo_store"], now=ctx.get("now", utc_now)())


async def purge_gps(ctx: dict[str, Any]) -> None:
    """Daily (worker cron): delete GPS pings past each org's retention (#88)."""
    resources: Resources = ctx["resources"]
    await gps_retention.purge_expired(resources.sessions, now=ctx.get("now", utc_now)())


JOBS: dict[str, Callable[..., Awaitable[None]]] = {
    "import_orders": import_orders,
    "purge_import": purge_import,
    "optimize_plan": optimize_plan,
    "send_delivery_codes": send_delivery_codes,
    "send_tracking_links": send_tracking_links,
    "notify_next_stop": notify_next_stop,
    "purge_pod_photos": purge_pod_photos,
    "purge_gps": purge_gps,
}


# --------------------------------------------------------------------------- queues


class JobQueue(Protocol):
    async def enqueue(self, name: str, *, defer_s: int | None = None, **kwargs: Any) -> None: ...

    async def aclose(self) -> None: ...


class ArqQueue:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._pool: Any = None

    async def enqueue(self, name: str, *, defer_s: int | None = None, **kwargs: Any) -> None:
        from arq import create_pool
        from arq.connections import RedisSettings

        if name not in JOBS:
            raise KeyError(name)
        if self._pool is None:
            self._pool = await create_pool(RedisSettings.from_dsn(str(self._settings.redis_url)))
        await self._pool.enqueue_job(name, _defer_by=defer_s, **kwargs)

    async def aclose(self) -> None:
        if self._pool is not None:
            await self._pool.aclose()


class InlineQueue:
    """Runs jobs immediately in-process (tests). Deferred jobs are recorded, not run."""

    def __init__(self, ctx: dict[str, Any] | None = None) -> None:
        self.ctx = ctx or {}
        self.deferred: list[tuple[str, dict]] = []
        self.ran: list[tuple[str, dict]] = []

    def bind(self, resources: Resources, settings: Settings, **extra: Any) -> None:
        self.ctx.setdefault("resources", resources)
        self.ctx.setdefault("settings", settings)
        for k, v in extra.items():
            self.ctx.setdefault(k, v)

    async def enqueue(self, name: str, *, defer_s: int | None = None, **kwargs: Any) -> None:
        if defer_s:
            self.deferred.append((name, kwargs))
            return
        self.ran.append((name, kwargs))
        await JOBS[name](self.ctx, **kwargs)

    async def aclose(self) -> None:
        return None
