"""Retention for proof of delivery (#16).

- **Photos** are deleted from object storage `orgs.pod_photo_retention_days` (90 by default)
  after the delivery (`pod.captured_at`). The rest of the proof of delivery stays: the `pod`
  row keeps the outcome, times, cash and code status, its `photo_key` is cleared and
  `photo_deleted_at` says when.
- **Delivery codes** left behind (a stop that never got an outcome) are deleted after
  `CODE_MAX_AGE`.

Runs every day in the worker (an arq cron job, 03:00 IST) and on demand with
`python -m app.cli purge-pod-photos`. The orgs to visit come from `pod_cleanup_orgs()`, a
SECURITY DEFINER function that returns org IDs only; everything else runs per org under RLS,
like any job.

The object goes first, then the key: a photo is deleted from the store before its key is
cleared, so a store failure leaves the key in place to retry the next day, never an orphaned
object that nothing points to.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import DeliveryCode, Org, Pod
from app.deps import set_org
from app.log import get_logger
from app.storage import PhotoStore, StorageUnavailable

log = get_logger("app.driver.retention")

BATCH = 500
CODE_MAX_AGE = timedelta(days=2)


@dataclass
class Purged:
    orgs: int = 0
    photos: int = 0
    failed: int = 0  # still there: the store refused or couldn't be reached (retried next run)
    codes: int = 0

    def add(self, other: Purged) -> None:
        self.orgs += other.orgs
        self.photos += other.photos
        self.failed += other.failed
        self.codes += other.codes


async def purge_expired(
    sessions: async_sessionmaker[AsyncSession], store: PhotoStore, *, now: datetime
) -> Purged:
    """Every org's expired photos and stale delivery codes."""
    async with sessions() as s, s.begin():
        orgs = (
            await s.scalars(
                text("SELECT org_id FROM pod_cleanup_orgs(:as_of, :age)"),
                {"as_of": now, "age": int(CODE_MAX_AGE.total_seconds())},
            )
        ).all()
    total = Purged()
    for org_id in orgs:
        total.add(await purge_org(sessions, store, org_id, now=now))
    log.info(
        "pod cleanup", orgs=total.orgs, photos=total.photos, failed=total.failed,
        codes=total.codes,
    )  # fmt: skip
    return total


async def purge_org(
    sessions: async_sessionmaker[AsyncSession],
    store: PhotoStore,
    org_id: uuid.UUID,
    *,
    now: datetime,
) -> Purged:
    done = Purged(orgs=1)
    while True:
        async with sessions() as s, s.begin():
            await set_org(s, org_id)
            days = await s.scalar(select(Org.pod_photo_retention_days).where(Org.id == org_id))
            if days is None:
                return done
            rows = (
                await s.execute(
                    select(Pod.id, Pod.photo_key)
                    .where(
                        Pod.org_id == org_id,
                        Pod.photo_key.is_not(None),
                        Pod.captured_at < now - timedelta(days=days),
                    )
                    .order_by(Pod.captured_at, Pod.id)
                    .limit(BATCH)
                )
            ).all()
        if not rows:
            break
        try:
            gone = await store.delete([key for _, key in rows])
        except StorageUnavailable as exc:
            log.warning("photo store unavailable", org_id=str(org_id), error=str(exc)[:200])
            done.failed += len(rows)
            break
        ids = [pod_id for pod_id, key in rows if key in gone]
        if ids:
            async with sessions() as s, s.begin():
                await set_org(s, org_id)
                await s.execute(
                    update(Pod)
                    .where(Pod.org_id == org_id, Pod.id.in_(ids))
                    .values(photo_key=None, photo_deleted_at=now)
                )
        done.photos += len(ids)
        done.failed += len(rows) - len(ids)
        if len(ids) < len(rows) or len(rows) < BATCH:
            break  # the rest failed (retried next run), or that was the last batch

    async with sessions() as s, s.begin():
        await set_org(s, org_id)
        res = await s.execute(
            delete(DeliveryCode).where(
                DeliveryCode.org_id == org_id, DeliveryCode.created_at < now - CODE_MAX_AGE
            )
        )
        done.codes = res.rowcount or 0
    if done.photos or done.failed or done.codes:
        log.info(
            "pod cleanup for org", org_id=str(org_id), photos=done.photos, failed=done.failed,
            codes=done.codes,
        )  # fmt: skip
    return done
