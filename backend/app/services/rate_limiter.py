from fastapi import HTTPException, status, Request
from app.core.config import settings
from app.core.logging import get_logger
from app.services.redis_client import get_redis_client

logger = get_logger("rate_limiter")

# Atomic Lua script: increments the per-IP counter and sets a 60s TTL on
# the first request in each window, avoiding a TOCTOU race condition.
_RATE_LIMIT_LUA = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
    redis.call('EXPIRE', KEYS[1], ARGV[1])
end
return current
"""


def rate_limit(request: Request, bucket: str = "upload", limit: int | None = None):
    """Raise 429 if the requesting IP has exceeded its per-minute budget.

    Buckets are counted separately: a patient's browser polls /status every
    couple of seconds while a report is processed, and that polling must not
    use up the (much smaller) upload allowance — or vice versa.
    """
    limit = limit if limit is not None else settings.RATE_LIMIT_PER_MINUTE
    r = get_redis_client()
    # Prefer X-Forwarded-For when behind a reverse proxy (e.g. Nginx).
    # Take only the first, leftmost IP to avoid header spoofing by the client.
    forwarded_for = request.headers.get("X-Forwarded-For", "")
    if forwarded_for:
        client_ip = forwarded_for.split(",")[0].strip()
    else:
        client_ip = request.client.host if request.client else "unknown"
    key = f"rate:{bucket}:{client_ip}"
    window_seconds = 60

    try:
        current_count = r.eval(_RATE_LIMIT_LUA, 1, key, window_seconds)
    except Exception as e:
        # Fail open: a Redis outage must not take down status polling and
        # result pages for patients who are already mid-analysis.
        logger.warning(f"Rate limiter unavailable, allowing request: {e}")
        return

    if int(current_count) > limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests — please wait a minute and try again.",
            headers={"Retry-After": str(window_seconds)},
        )
