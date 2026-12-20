"""Short-TTL cache for dashboard aggregates and model metadata.

Keys embed a scope version number; writes that change the underlying data bump the version, so stale entries are
never read again and simply expire. PostgreSQL remains authoritative; a Redis outage only disables caching.
"""

import json
import logging
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from typing import Any, TypeVar, cast

import redis

from app.config import get_settings
from app.core import metrics
from app.core.redis import get_redis

log = logging.getLogger("resolveai.cache")
T = TypeVar("T")


def _version_key(scope: str) -> str:
    return f"cache:v:{scope}"


def invalidate(*scopes: str) -> None:
    try:
        r = get_redis()
        for scope in scopes:
            r.incr(_version_key(scope))
    except redis.RedisError:
        log.warning("cache invalidation failed", extra={"scopes": list(scopes)})


def cached(scope: str, key: str, producer: Callable[[], T], ttl: int | None = None) -> tuple[T, str]:
    """Returns (value, 'HIT'|'MISS'|'BYPASS')."""
    s = get_settings()
    if not s.cache_enabled:
        return producer(), "BYPASS"
    try:
        r = get_redis()
        version = r.get(_version_key(scope)) or "0"
        full_key = f"cache:{scope}:{version}:{key}"
        raw = r.get(full_key)
        if raw is not None:
            metrics.observe_cache("HIT")
            return json.loads(cast(str, raw)), "HIT"
    except redis.RedisError:
        return producer(), "BYPASS"
    value = producer()
    metrics.observe_cache("MISS")
    try:
        r.set(full_key, json.dumps(value, default=_default), ex=ttl or s.analytics_cache_ttl_seconds)
    except redis.RedisError:
        pass
    return value, "MISS"


def _default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    return str(value)


def to_jsonable(value: Any) -> Any:
    """Numbers stay numbers (PostgreSQL numeric -> float); dates become ISO strings."""
    return json.loads(json.dumps(value, default=_default))
