import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user, get_org_member, require_role
from app.auth.security import generate_otp, hash_password
from app.core.limiter import limiter, user_key
from app.db.base import get_db
from app.db.models import Organization, OrgMember, ProvisioningEvent, User
from app.schemas.org import MemberInviteRequest, MemberInviteResponse, MemberResponse, OrgResponse

router = APIRouter(prefix="/orgs", tags=["orgs"])


@router.get("", response_model=list[OrgResponse])
async def list_my_orgs(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Organization).join(OrgMember, OrgMember.org_id == Organization.id).where(
            OrgMember.user_id == current_user.id
        )
    )
    return result.scalars().all()


@router.get("/{org_id}/members", response_model=list[MemberResponse])
async def list_members(
    org_id: uuid.UUID,
    _: OrgMember = Depends(get_org_member),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(OrgMember, User).join(User, User.id == OrgMember.user_id).where(OrgMember.org_id == org_id)
    )
    return [
        MemberResponse(
            id=member.id,
            user_id=user.id,
            email=user.email,
            name=user.name,
            role=member.role,
            created_at=member.created_at,
        )
        for member, user in result.all()
    ]


@router.post("/{org_id}/members", response_model=MemberInviteResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit("10/hour", key_func=user_key)
async def invite_member(
    request: Request,
    org_id: uuid.UUID,
    body: MemberInviteRequest,
    inviter: OrgMember = Depends(require_role("org_admin")),
    db: AsyncSession = Depends(get_db),
):
    existing = await db.execute(select(User).where(User.email == body.email))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="A user with that email already exists")

    otp = generate_otp()
    user = User(
        email=body.email,
        name=body.name,
        password_hash=hash_password(otp),
        must_reset_password=True,
        invited_by=inviter.user_id,
    )
    db.add(user)
    await db.flush()

    member = OrgMember(org_id=org_id, user_id=user.id, role="member", invited_at=datetime.now(timezone.utc))
    db.add(member)
    db.add(
        ProvisioningEvent(
            actor_user_id=inviter.user_id,
            action="member_invited",
            target_org_id=org_id,
            target_user_id=user.id,
            metadata_={"email": body.email},
        )
    )
    await db.commit()
    await db.refresh(member)

    return MemberInviteResponse(
        id=member.id,
        user_id=user.id,
        email=user.email,
        name=user.name,
        role=member.role,
        created_at=member.created_at,
        one_time_password=otp,
    )
