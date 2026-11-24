"""Liveness and readiness probes. Unversioned: load balancers and orchestrators call them.

- GET /health: the process is up, and the commit it was started from. Touches no dependencies,
  so a database outage doesn't get healthy containers restarted.
- GET /ready: Postgres and Redis answer, checked concurrently with a per-check timeout.
  200 when all pass, 503 otherwise.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app import __version__
from app.build_info import COMMIT, COMMIT_TIME
from app.deps import Resources
from app.log import get_logger
from app.schemas import CheckResult, HealthResponse, ReadyResponse

Check = Callable[[], Awaitable[object]]

router = APIRouter(tags=["health"])
log = get_logger("app.health")


class UnsafeDatabaseRole(RuntimeError):
    """The API is connected as a role that would bypass row-level security."""


ROLE_CHECK = text(
    """
    SELECT r.rolsuper, r.rolbypassrls,
           EXISTS (SELECT 1 FROM pg_tables t
                   WHERE t.schemaname = 'public' AND t.tableowner = current_user) AS owns_tables
    FROM pg_roles r WHERE r.rolname = current_user
    """
)


def role_problems(rolsuper: bool, rolbypassrls: bool, owns_tables: bool) -> list[str]:
    return [
        problem
        for problem, bad in (
            ("is a superuser", rolsuper),
            ("has BYPASSRLS", rolbypassrls),
            ("owns tables (owners can bypass RLS)", owns_tables),
        )
        if bad
    ]


def default_checks(resources: Resources, *, strict_role: bool = False) -> dict[str, Check]:
    """`strict_role` (prod): the database check fails if the API's role would bypass RLS.
    Otherwise that is only logged, so local tools can still connect as other roles."""

    async def database() -> None:
        async with resources.engine.connect() as conn:
            row = (await conn.execute(ROLE_CHECK)).one()
        problems = role_problems(*row)
        if problems:
            message = "database role would bypass row-level security: " + ", ".join(problems)
            if strict_role:
                raise UnsafeDatabaseRole(message)
            log.error(message)

    async def redis() -> None:
        await resources.redis.ping()

    return {"database": database, "redis": redis}


async def _run(name: str, check: Check, timeout_s: float) -> CheckResult:
    started = time.perf_counter()
    error: str | None = None
    try:
        await asyncio.wait_for(check(), timeout=timeout_s)
    except TimeoutError:
        error = "timeout"
    except Exception as exc:  # noqa: BLE001 - any failure means "not ready"; details go to the log
        error = type(exc).__name__
        log.warning("readiness check failed", check=name, error=error, detail=str(exc))
    ms = round((time.perf_counter() - started) * 1000, 1)
    return CheckResult(status="error" if error else "ok", duration_ms=ms, error=error)


async def run_checks(checks: Mapping[str, Check], timeout_s: float) -> ReadyResponse:
    names = list(checks)
    results = await asyncio.gather(*(_run(n, checks[n], timeout_s) for n in names))
    by_name = dict(zip(names, results, strict=True))
    ok = all(r.status == "ok" for r in results)
    return ReadyResponse(status="ok" if ok else "unavailable", checks=by_name)


@router.get("/health", response_model=HealthResponse, summary="Liveness")
async def health() -> HealthResponse:
    return HealthResponse(status="ok", version=__version__, commit=COMMIT, commit_time=COMMIT_TIME)


@router.get(
    "/ready",
    response_model=ReadyResponse,
    summary="Readiness: Postgres and Redis",
    responses={503: {"model": ReadyResponse, "description": "A dependency is down"}},
)
async def ready(request: Request) -> JSONResponse:
    state = request.app.state
    result = await run_checks(state.ready_checks, state.settings.ready_timeout_s)
    return JSONResponse(
        result.model_dump(by_alias=True, exclude_none=True),
        status_code=200 if result.status == "ok" else 503,
    )
