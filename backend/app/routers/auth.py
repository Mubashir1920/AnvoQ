from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_session_user
from app.auth.security import create_session, hash_password, verify_password
from app.core.limiter import limiter, user_key
from app.db.base import get_db
from app.db.models import OrgMember, PlatformAdmin, ProvisioningEvent, Session, User
from app.schemas.auth import LoginRequest, LoginResponse, ResetPasswordRequest, UserResponse

router = APIRouter(prefix="/auth", tags=["auth"])
_bearer = HTTPBearer()


async def _to_user_response(db: AsyncSession, user: User) -> UserResponse:
    result = await db.execute(select(PlatformAdmin).where(PlatformAdmin.user_id == user.id))
    return UserResponse(
        id=user.id,
        email=user.email,
        name=user.name,
        must_reset_password=user.must_reset_password,
        is_platform_admin=result.scalar_one_or_none() is not None,
    )


@router.post("/login", response_model=LoginResponse)
@limiter.limit("5/minute")
async def login(request: Request, body: LoginRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).where(User.email == body.email))
    user = result.scalar_one_or_none()
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")

    session = await create_session(db, user.id)
    await db.commit()

    return LoginResponse(session_token=session.id, must_reset_password=user.must_reset_password)


@router.get("/me", response_model=UserResponse)
async def me(current_user: User = Depends(get_session_user), db: AsyncSession = Depends(get_db)):
    return await _to_user_response(db, current_user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    credentials: HTTPAuthorizationCredentials = Depends(_bearer),
    current_user: User = Depends(get_session_user),
    db: AsyncSession = Depends(get_db),
):
    session = await db.get(Session, credentials.credentials)
    if session is not None:
        await db.delete(session)
        await db.commit()


@router.post("/reset-password", response_model=UserResponse)
@limiter.limit("5/hour")
@limiter.limit("5/hour", key_func=user_key)
async def reset_password(
    request: Request,
    body: ResetPasswordRequest,
    current_user: User = Depends(get_session_user),
    db: AsyncSession = Depends(get_db),
):
    current_user.password_hash = hash_password(body.new_password)
    current_user.must_reset_password = False
    current_user.password_reset_at = datetime.now(timezone.utc)

    await db.execute(
        update(OrgMember)
        .where(OrgMember.user_id == current_user.id, OrgMember.joined_at.is_(None))
        .values(joined_at=datetime.now(timezone.utc))
    )
    db.add(
        ProvisioningEvent(
            actor_user_id=current_user.id,
            action="password_reset",
            target_user_id=current_user.id,
        )
    )
    await db.commit()
    await db.refresh(current_user)
    return await _to_user_response(db, current_user)
