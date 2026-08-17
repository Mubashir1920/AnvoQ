from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address

limiter = Limiter(key_func=get_remote_address)


def user_key(request: Request) -> str:
    """Rate-limit key for authenticated endpoints. slowapi's key_func only
    receives the raw Request (dependencies haven't resolved yet), so the raw
    bearer token stands in for user identity — unique per logged-in session,
    which is what invitation/reset-password limits need to key on
    (build-spec-updates.md §5.4)."""
    return request.headers.get("authorization", "anonymous")
