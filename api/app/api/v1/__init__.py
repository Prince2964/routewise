"""Everything under /v1.

Feature routers (auth, orgs, orders, ...) are added to ROUTERS and mounted by `build_router`,
which `create_app` calls. Health checks stay unversioned in app.api.health.
"""

from fastapi import APIRouter

from app.api.v1 import (
    analytics,
    auth,
    driver,
    fleet,
    live,
    me,
    orders,
    org,
    plans,
    track,
    tracking,
    users,
)

ROUTERS: list[APIRouter] = [
    auth.router,
    me.router,
    driver.router,
    users.router,
    fleet.router,
    orders.router,
    plans.router,
    tracking.router,
    live.router,
    analytics.router,
    track.router,
    org.router,
]


def build_router() -> APIRouter:
    router = APIRouter(prefix="/v1")
    for r in ROUTERS:
        router.include_router(r)
    return router
