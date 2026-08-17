from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require_platform_admin
from app.auth.security import generate_otp, hash_password
from app.db.base import get_db
from app.db.models import Organization, OrgMember, ProvisioningEvent, User
from app.schemas.admin import AdminOrgCreateRequest, AdminOrgCreateResponse, AdminOrgListItem

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/orgs", response_model=list[AdminOrgListItem])
async def list_orgs(
    _: User = Depends(require_platform_admin),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Organization, func.count(OrgMember.id))
        .outerjoin(OrgMember, OrgMember.org_id == Organization.id)
        .group_by(Organization.id)
        .order_by(Organization.created_at.desc())
    )
    return [
        AdminOrgListItem(id=org.id, name=org.name, created_at=org.created_at, member_count=count)
        for org, count in result.all()
    ]


@router.post("/orgs", response_model=AdminOrgCreateResponse, status_code=status.HTTP_201_CREATED)
async def create_org(
    body: AdminOrgCreateRequest,
    platform_admin: User = Depends(require_platform_admin),
    db: AsyncSession = Depends(get_db),
):
    existing = await db.execute(select(User).where(User.email == body.admin_email))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="A user with that email already exists")

    org = Organization(name=body.org_name)
    db.add(org)
    await db.flush()

    otp = generate_otp()
    admin = User(
        email=body.admin_email,
        name=body.admin_name,
        password_hash=hash_password(otp),
        must_reset_password=True,
        invited_by=platform_admin.id,
    )
    db.add(admin)
    await db.flush()

    db.add(OrgMember(org_id=org.id, user_id=admin.id, role="org_admin"))
    db.add(
        ProvisioningEvent(
            actor_user_id=platform_admin.id,
            action="org_created",
            target_org_id=org.id,
            target_user_id=admin.id,
            metadata_={"org_name": body.org_name, "admin_email": body.admin_email},
        )
    )
    await db.commit()
    await db.refresh(org)

    return AdminOrgCreateResponse(
        organization=AdminOrgListItem(id=org.id, name=org.name, created_at=org.created_at, member_count=1),
        admin_email=body.admin_email,
        one_time_password=otp,
    )
