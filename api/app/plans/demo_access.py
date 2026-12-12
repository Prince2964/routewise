"""Who may change a demo org's plans (#20).

The public demo's "Try the demo" account is a dispatcher. The plans the simulator drives
(`demo_kind` "live") are view only for it: no optimize, edits, undo, driver changes, publish,
unpublish or delete. It changes practice plans (`demo_kind` "practice") instead, which never
reach a driver's app, the simulator, Live Ops or Analytics; a plan it creates is one. The org
admin (the owner) may change any plan. Outside demo orgs nothing changes.
"""

from __future__ import annotations

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Org, Plan
from app.errors import AppError

VIEW_ONLY_MESSAGE = "Live demo plan, view only. Try editing in the practice plan."

# Plans that are not the demo's own operations: practice plans (never on the road) and visitor
# plans (#146: people trying the driver app). The simulator never drives them, Analytics never
# counts them, and the seed doesn't take them for "today's plan".
NOT_OPERATIONS = ("practice", "visitor")


def operational(demo_kind: ColumnElement[str | None]) -> ColumnElement[bool]:
    """SQL: the plan is part of the (demo) org's operations (NULL counts)."""
    return func.coalesce(demo_kind, "").not_in(NOT_OPERATIONS)


async def org_is_demo(s: AsyncSession, plan_org_id: object) -> bool:
    return bool(await s.scalar(select(Org.is_demo).where(Org.id == plan_org_id)))


def view_only_in(is_demo: bool, plan: Plan, role: str) -> bool:
    return is_demo and role != "org_admin" and plan.demo_kind != "practice"


async def view_only(s: AsyncSession, plan: Plan, role: str) -> bool:
    if role == "org_admin" or plan.demo_kind == "practice":
        return False
    return await org_is_demo(s, plan.org_id)


async def require_changeable(s: AsyncSession, plan: Plan, role: str) -> None:
    """403 `demo_view_only` for a live demo plan and a visitor."""
    if await view_only(s, plan, role):
        raise AppError(VIEW_ONLY_MESSAGE, code="demo_view_only", status_code=403)


async def kind_for_new_plan(s: AsyncSession, org_id: object, role: str) -> str | None:
    """A plan a visitor creates in a demo org is a practice plan."""
    if role != "org_admin" and await org_is_demo(s, org_id):
        return "practice"
    return None
