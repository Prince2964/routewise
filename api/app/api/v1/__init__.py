"""Everything under /v1.

Feature routers (auth, orgs, orders, ...) are added to ROUTERS and mounted by `build_router`,
which `create_app` calls. Health checks stay unversioned in app.api.health.
"""

from fastapi import APIRouter

ROUTERS: list[APIRouter] = []


def build_router() -> APIRouter:
    router = APIRouter(prefix="/v1")
    for r in ROUTERS:
        router.include_router(r)
    return router
