"""Fixed-window rate limits stored in Redis. Exceeding a limit returns 429 with Retry-After."""

import logging
import time

import redis

from app.config import get_settings
from app.core.errors import RateLimited
from app.core.redis import get_redis

log = logging.getLogger("resolveai.ratelimit")

LIMITS: dict[str, tuple[int, int]] = {
    # name: (max requests, window seconds)
    "login_ip": (20, 60),
    "login_email": (5, 60),
    "refresh": (30, 60),
    "register": (10, 3600),
    "search": (120, 60),
    "predict": (60, 60),
    "tickets_create": (20, 60),
    "upload": (20, 60),
    "reports": (10, 60),
    "write": (120, 60),
}


def check(name: str, identity: str) -> None:
    s = get_settings()
    if not s.rate_limit_enabled:
        return
    limit, window = LIMITS[name]
    bucket = int(time.time() // window)
    key = f"rl:{name}:{identity}:{bucket}"
    try:
        r = get_redis()
        pipe = r.pipeline()
        pipe.incr(key)
        pipe.expire(key, window + 1)
        count = int(pipe.execute()[0])
    except redis.RedisError:
        # Availability over strictness: a Redis outage must not lock everyone out; it is logged.
        log.warning("rate limiter unavailable", extra={"limit": name})
        return
    if count > limit:
        retry_after = window - int(time.time() % window)
        raise RateLimited("Too many requests, try again later", headers={"Retry-After": str(max(retry_after, 1))})
