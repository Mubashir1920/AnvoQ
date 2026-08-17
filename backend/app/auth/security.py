import secrets
import uuid
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import Session

_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except VerifyMismatchError:
        return False


def generate_otp() -> str:
    """Cryptographically random one-time password shown once, out-of-band
    (build-spec-updates.md §5.3) — never `random`, never uuid4 string ops."""
    return secrets.token_urlsafe(16)


async def create_session(db: AsyncSession, user_id: uuid.UUID) -> Session:
    settings = get_settings()
    session = Session(
        id=secrets.token_urlsafe(32),
        user_id=user_id,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=settings.session_expire_minutes),
    )
    db.add(session)
    await db.flush()
    return session
