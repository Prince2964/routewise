"""GPS history retention (#88).

Phone GPS pings (`gps_pings`, a Timescale hypertable, #17) are personal data under the DPDP
Act 2023. Each org keeps them `orgs.gps_retention_days` (90 by default, 1 to 3650) after they
were recorded; older ones are deleted.

Runs every day in the worker (arq cron, 03:00 IST, beside the delivery-photo purge) and on
demand with `python -m app.cli purge-gps`. The orgs to visit come from `gps_cleanup_orgs()`, a
SECURITY DEFINER function that returns org IDs only; each org's delete runs under RLS.

The delete is a time-range delete on the hypertable (`time < cutoff` for one org), so Timescale
only touches the chunks that old. `drop_chunks` would be faster but drops every org's rows in a
chunk at once and needs the table owner, so it isn't used while orgs have different settings.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import GpsPing, Org
from app.deps import set_org
from app.log import get_logger

log = get_logger("app.gps_retention")


@dataclass
class Purged:
    orgs: int = 0
    pings: int = 0


async def purge_expired(sessions: async_sessionmaker[AsyncSession], *, now: datetime) -> Purged:
    """Every org's pings older than its retention."""
    async with sessions() as s, s.begin():
        orgs = (
            await s.scalars(text("SELECT org_id FROM gps_cleanup_orgs(:as_of)"), {"as_of": now})
        ).all()
    total = Purged()
    for org_id in orgs:
        total.pings += await purge_org(sessions, org_id, now=now)
        total.orgs += 1
    log.info("gps cleanup", orgs=total.orgs, pings=total.pings)
    return total


async def purge_org(
    sessions: async_sessionmaker[AsyncSession], org_id: uuid.UUID, *, now: datetime
) -> int:
    """One org's expired pings (under RLS). Returns how many were deleted."""
    async with sessions() as s, s.begin():
        await set_org(s, org_id)
        days = await s.scalar(select(Org.gps_retention_days).where(Org.id == org_id))
        if days is None:
            return 0
        cutoff = now - timedelta(days=days)
        result = await s.execute(
            delete(GpsPing).where(GpsPing.org_id == org_id, GpsPing.time < cutoff)
        )
        return result.rowcount or 0
