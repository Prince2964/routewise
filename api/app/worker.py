"""The background worker: `python -m app.worker` (or `arq app.worker.WorkerSettings`).

Runs the jobs in app.jobs.JOBS from the Redis queue. It connects to Postgres as the app role,
like the API, so row-level security applies inside every job.
"""

from __future__ import annotations

import asyncio
import selectors
import signal
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC
from typing import Any, ClassVar

from arq.connections import RedisSettings
from arq.cron import cron
from arq.worker import Worker, func

from app.auth.sms import ConsoleSmsSender, create_sms_sender
from app.build_info import COMMIT
from app.config import get_settings
from app.deps import create_resources
from app.jobs import JOBS, purge_gps, purge_pod_photos
from app.log import configure_logging, get_logger
from app.plans.runner import fail_stale_jobs, write_worker_heartbeat
from app.storage import create_photo_store

log = get_logger("app.worker")
HEARTBEAT_EVERY_S = 10
HEARTBEAT_TTL_S = 600
_settings = get_settings()


async def startup(ctx: dict[str, Any]) -> None:
    configure_logging(_settings.log_level, _settings.log_format)
    ctx["settings"] = _settings
    ctx["resources"] = create_resources(_settings)
    ctx["sms_sender"] = create_sms_sender(_settings)  # customers' delivery codes (#16)
    ctx["demo_sms_sender"] = ConsoleSmsSender()  # demo orgs never reach a real gateway
    ctx["photo_store"] = create_photo_store(_settings)  # photo retention (#16)
    # OR-Tools is CPU-bound: solve in separate processes (one per start, run in parallel) so
    # this worker's other jobs and heartbeats keep running.
    ctx["solver_pool"] = ProcessPoolExecutor(max_workers=_settings.optimize_starts)
    # "A worker is alive", for the API's stale-job check; refreshed until shutdown.
    redis = ctx["resources"].redis
    await write_worker_heartbeat(redis, _settings.redis_key_prefix, HEARTBEAT_TTL_S)
    ctx["heartbeat_task"] = asyncio.get_running_loop().create_task(_heartbeat(redis))
    # Running jobs a previous worker left behind (crash, deploy) would otherwise stay "running".
    # Queued ones are kept: this worker will pick them up.
    async with ctx["resources"].sessions() as s, s.begin():
        stale = await fail_stale_jobs(s, _settings.optimize_stale_s, fail_queued=False)
    # The job list says which code this worker runs: an old worker still running elsewhere
    # would take jobs it doesn't know and drop them.
    log.info("worker startup", env=_settings.app_env, commit=COMMIT, geocoder=_settings.geocoder,
             stale_jobs_failed=stale, jobs=sorted(JOBS))  # fmt: skip


async def _heartbeat(redis: Any) -> None:
    while True:
        await asyncio.sleep(HEARTBEAT_EVERY_S)
        try:
            await write_worker_heartbeat(redis, _settings.redis_key_prefix, HEARTBEAT_TTL_S)
        except Exception as exc:  # noqa: BLE001 - keep beating through a Redis blip
            log.warning("worker heartbeat failed", error=type(exc).__name__)


async def shutdown(ctx: dict[str, Any]) -> None:
    ctx["heartbeat_task"].cancel()
    ctx["solver_pool"].shutdown(cancel_futures=True)
    await ctx["resources"].aclose()
    log.info("worker shutdown")


class WorkerSettings:
    functions: ClassVar[list] = [func(job, name=name, timeout=3600) for name, job in JOBS.items()]
    # Daily at 21:30 UTC (03:00 IST): delivery photos past retention, stale codes (#16), and
    # GPS pings past retention (#88).
    cron_jobs: ClassVar[list] = [
        cron(purge_pod_photos, hour={21}, minute={30}, run_at_startup=False, timeout=3600),
        cron(purge_gps, hour={21}, minute={30}, run_at_startup=False, timeout=3600),
    ]
    timezone = UTC
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(str(_settings.redis_url))
    max_jobs = 4
    max_tries = 1  # an import that failed halfway is reported, not silently re-run


class _Worker(Worker):
    """arq's Worker, closable where there are no POSIX signals.

    With `handle_signals=False` (Windows: no SIGUSR1, and asyncio has no signal handlers),
    arq's `close()` reports the shutdown as SIGUSR1, which Windows doesn't have: Ctrl+C then
    crashed with AttributeError. Report it as SIGINT instead; the rest of close() (wait for
    running jobs, on_shutdown, close the pool) is arq's own."""

    async def close(self) -> None:
        if not self._handle_signals and not hasattr(signal, "SIGUSR1"):
            self.handle_sig(signal.SIGINT)
            self._handle_signals = True  # done: arq's close() mustn't signal again
        await super().close()


def main() -> None:
    async def run() -> None:
        worker = _Worker(
            functions=WorkerSettings.functions,
            cron_jobs=WorkerSettings.cron_jobs,
            timezone=WorkerSettings.timezone,
            on_startup=startup,
            on_shutdown=shutdown,
            redis_settings=WorkerSettings.redis_settings,
            max_jobs=WorkerSettings.max_jobs,
            max_tries=WorkerSettings.max_tries,
            handle_signals=sys.platform != "win32",
        )
        try:
            await worker.async_run()
        finally:
            await worker.close()

    # Psycopg's async mode needs a selector loop; Windows defaults to Proactor.
    factory = (
        (lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()))
        if sys.platform == "win32"
        else None
    )
    try:
        asyncio.run(run(), loop_factory=factory)
    except KeyboardInterrupt:  # Ctrl+C: the worker has closed (finally above); no traceback
        log.info("worker stopped")


if __name__ == "__main__":
    main()
