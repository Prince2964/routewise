"""The background worker: `python -m app.worker` (or `arq app.worker.WorkerSettings`).

Runs the jobs in app.jobs.JOBS from the Redis queue. It connects to Postgres as the app role,
like the API, so row-level security applies inside every job.
"""

from __future__ import annotations

import asyncio
import selectors
import sys
from typing import Any, ClassVar

from arq.connections import RedisSettings
from arq.worker import Worker, func

from app.config import get_settings
from app.deps import create_resources
from app.jobs import JOBS
from app.log import configure_logging, get_logger

log = get_logger("app.worker")
_settings = get_settings()


async def startup(ctx: dict[str, Any]) -> None:
    configure_logging(_settings.log_level, _settings.log_format)
    ctx["settings"] = _settings
    ctx["resources"] = create_resources(_settings)
    log.info("worker startup", env=_settings.app_env, geocoder=_settings.geocoder)


async def shutdown(ctx: dict[str, Any]) -> None:
    await ctx["resources"].aclose()
    log.info("worker shutdown")


class WorkerSettings:
    functions: ClassVar[list] = [func(job, name=name, timeout=3600) for name, job in JOBS.items()]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(str(_settings.redis_url))
    max_jobs = 4
    max_tries = 1  # an import that failed halfway is reported, not silently re-run


def main() -> None:
    async def run() -> None:
        worker = Worker(
            functions=WorkerSettings.functions,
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
    asyncio.run(run(), loop_factory=factory)


if __name__ == "__main__":
    main()
