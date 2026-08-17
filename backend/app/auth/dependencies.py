import uuid
from datetime import datetime, timezone

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import get_db
from app.db.models import OrgMember, PlatformAdmin, Session, User

_bearer = HTTPBearer()


async def get_session_user(
    credentials: HTTPAuthorizationCredentials = Depends(_bearer),
    db: AsyncSession = Depends(get_db),
) -> User:
    # Joined in one round trip rather than two sequential db.get() calls —
    # this dependency runs on nearly every request, so it's the single
    # highest-leverage place to cut a query (build-spec.md §API latency).
    # The join also means a session row with no matching user can't occur
    # (users.id is an FK target of sessions.user_id), so that used to be an
    # unreachable "User not found" branch — folded into the same 401 below.
    result = await db.execute(
        select(Session, User).join(User, User.id == Session.user_id).where(Session.id == credentials.credentials)
    )
    row = result.first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired session")

    session, user = row
    if session.revoked_at is not None or session.expires_at < datetime.now(timezone.utc):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired session")
    return user


async def get_current_user(user: User = Depends(get_session_user)) -> User:
    """The single choke point every route besides /auth/me, /auth/logout, and
    /auth/reset-password goes through — centralizes the must_reset_password
    invariant so new routes can't accidentally bypass it (build-spec-updates.md
    §4.3, §6.4)."""
    if user.must_reset_password:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="password_reset_required")
    return user


async def get_org_member(
    org_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> OrgMember:
    """Verifies current_user belongs to org_id (path param) and returns their membership row."""
    result = await db.execute(
        select(OrgMember).where(OrgMember.org_id == org_id, OrgMember.user_id == current_user.id)
    )
    member = result.scalar_one_or_none()
    if member is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not a member of this organization")
    return member


def require_role(*roles: str):
    """Dependency factory: raises 403 unless the org member's role is in `roles`."""

    async def _check(member: OrgMember = Depends(get_org_member)) -> OrgMember:
        if member.role not in roles:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role for this action")
        return member

    return _check


async def require_platform_admin(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> User:
    """Platform-level authority, outside any org. Checked against the
    separate platform_admins table (not a users.is_platform_admin flag) so
    tenant-scoped queries can never accidentally leak it."""
    result = await db.execute(select(PlatformAdmin).where(PlatformAdmin.user_id == current_user.id))
    if result.scalar_one_or_none() is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Platform admin only")
    return current_user
