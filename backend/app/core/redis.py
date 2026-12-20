"""Shared Redis clients (cache, rate limits, live events). PostgreSQL stays authoritative."""

from functools import lru_cache

import redis
import redis.asyncio as aioredis

from app.config import get_settings


@lru_cache
def get_redis() -> redis.Redis:
    return redis.Redis.from_url(get_settings().redis_url, decode_responses=True, socket_timeout=2, socket_connect_timeout=2)


def get_async_redis() -> aioredis.Redis:
    return aioredis.Redis.from_url(get_settings().redis_url, decode_responses=True)


def reset_redis() -> None:
    get_redis.cache_clear()
