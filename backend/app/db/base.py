from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.config import get_settings


class Base(DeclarativeBase):
    pass


_settings = get_settings()

# Explicit pool sizing rather than SQLAlchemy's bare defaults: DATABASE_URL
# points at Supabase's session pooler (the direct host is IPv6-only and
# unreachable from this network), so each connection here holds open one
# pooler session for its lifetime — pool_size + max_overflow is a hard cap
# on that, kept conservative to fit comfortably under the pooler's own
# client-connection limit. pool_recycle guards against the pooler silently
# dropping connections that sit idle longer than it allows.
#
# pool_pre_ping is deliberately OFF: measured directly against this pooler,
# it roughly doubled every request's DB latency (1.25s vs 0.64s avg for the
# same warm-connection query — it adds a full extra round trip on every
# checkout, and each round trip here costs ~200-300ms). pool_recycle already
# bounds how stale a pooled connection can get before being proactively
# swapped, and the residual gap — a query landing on a connection the pooler
# dropped in between recycles — is exactly what the app's retry logic
# (GET auto-retry in frontend/lib/api.ts) and error handling (build-spec.md
# §5.5) now absorb, instead of the app needing to avoid it via pre_ping.
engine = create_async_engine(
    _settings.database_url,
    pool_size=_settings.db_pool_size,
    max_overflow=_settings.db_max_overflow,
    pool_recycle=_settings.db_pool_recycle_seconds,
)
async_session_factory = async_sessionmaker(engine, expire_on_commit=False)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with async_session_factory() as session:
        yield session
