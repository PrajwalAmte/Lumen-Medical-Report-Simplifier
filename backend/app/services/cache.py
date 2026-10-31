"""Redis cache for finished results.  Best-effort: a Redis outage only costs a DB read."""

import json
from typing import Optional

from app.core.logging import get_logger
from app.services.redis_client import get_redis_client

logger = get_logger(__name__)

DEFAULT_TTL_SEC = 60 * 60 * 24 * 7


def _key(job_id: str) -> str:
    return f"result:{job_id}"


def get_cached_result(job_id: str) -> Optional[dict]:
    try:
        value = get_redis_client().get(_key(job_id))
        return json.loads(value) if value else None
    except Exception as exc:
        logger.warning("Cache get failed for %s: %s", job_id, exc)
        return None


def set_cached_result(job_id: str, result: dict, ttl_sec: int = DEFAULT_TTL_SEC) -> None:
    try:
        get_redis_client().setex(_key(job_id), ttl_sec, json.dumps(result))
    except Exception as exc:
        logger.warning("Cache set failed for %s: %s", job_id, exc)
