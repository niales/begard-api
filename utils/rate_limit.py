"""Shared rate limiting."""
import os

from fastapi import HTTPException, Request, status
from limits import parse
from slowapi import Limiter
from slowapi.util import get_remote_address

# Behind a reverse proxy every request appears to come from the proxy, so all users
# would share one limit. Set CLIENT_IP_HEADER to a header that your proxy always
# overwrites (e.g. X-Real-IP). Leave it unset when not behind a proxy: clients could
# otherwise send the header themselves to dodge the limits.
CLIENT_IP_HEADER = os.getenv("CLIENT_IP_HEADER", "").strip()


def get_client_ip(request: Request) -> str:
    if CLIENT_IP_HEADER:
        value = request.headers.get(CLIENT_IP_HEADER)
        if value:
            # In a list, only the last entry was added by our own proxy
            return value.split(",")[-1].strip()
    return get_remote_address(request)


limiter = Limiter(key_func=get_client_ip)


def rate_limit(limit: str, scope: str):
    """Per-client rate limit as a dependency, for routers whose endpoints we can't decorate."""
    item = parse(limit)

    async def check(request: Request) -> None:
        if not limiter.limiter.hit(item, scope, get_client_ip(request)):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests. Please try again later.",
            )

    return check
