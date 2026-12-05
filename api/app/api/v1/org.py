"""The org's settings (#88). Console roles read them; only an org admin changes them.

GET   /v1/org/settings
PATCH /v1/org/settings    org admin: retention periods (1 to 3650 days)
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from app.auth.deps import TenantSession, require_role
from app.auth.tokens import AccessClaims
from app.db.models import Org
from app.log import get_logger
from app.schemas import OrgSettings, OrgSettingsPatch

router = APIRouter(tags=["org"])
log = get_logger(__name__)
Console = Annotated[AccessClaims, Depends(require_role("org_admin", "dispatcher"))]
Admin = Annotated[AccessClaims, Depends(require_role("org_admin"))]


def _out(org: Org) -> OrgSettings:
    return OrgSettings(
        gps_retention_days=org.gps_retention_days,
        pod_photo_retention_days=org.pod_photo_retention_days,
    )


@router.get("/org/settings", response_model=OrgSettings, summary="The org's settings")
async def get_settings(claims: Console, session: TenantSession) -> OrgSettings:
    org = await session.get(Org, claims.org_id)
    assert org is not None  # the token's org (RLS shows only it)
    return _out(org)


@router.patch("/org/settings", response_model=OrgSettings, summary="Change the org's settings")
async def patch_settings(
    body: OrgSettingsPatch, claims: Admin, session: TenantSession
) -> OrgSettings:
    org = await session.get(Org, claims.org_id)
    assert org is not None
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    for field, value in changes.items():
        setattr(org, field, value)
    await session.flush()
    log.info("org settings changed", user_id=str(claims.user_id), fields=sorted(changes))
    return _out(org)
