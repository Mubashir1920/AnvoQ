from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address


def client_ip(request: Request) -> str:
    """Behind Vercel's proxy, request.client.host isn't the end user, so every
    caller would share one rate-limit bucket. Vercel sets x-real-ip to the
    client's address (overwriting any client-supplied value); fall back to
    the socket address for local runs, where the header is absent."""
    return request.headers.get("x-real-ip") or get_remote_address(request)


limiter = Limiter(key_func=client_ip)


def user_key(request: Request) -> str:
    """Rate-limit key for authenticated endpoints. slowapi's key_func only
    receives the raw Request (dependencies haven't resolved yet), so the raw
    bearer token stands in for user identity — unique per logged-in session,
    which is what invitation/reset-password limits need to key on
    (build-spec-updates.md §5.4)."""
    return request.headers.get("authorization", "anonymous")
