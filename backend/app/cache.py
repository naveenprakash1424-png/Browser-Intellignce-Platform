"""
Thin caching layer over Redis, used to avoid re-querying SQLite for
frequently-read analytics/dashboard data (Phase 6 "Caching" responsibility).

Uses the same Redis instance as Celery (REDIS_URL) but its own key prefix,
so cache keys never collide with Celery's broker/result keys.
"""

import json
import os
from datetime import date, datetime
from typing import Any

import redis

REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")

_client = redis.from_url(REDIS_URL, decode_responses=True)

# Default time-to-live for cached entries, in seconds.
DEFAULT_TTL = 60


def _json_default(obj: Any):
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    raise TypeError(f"Object of type {type(obj)} is not JSON serializable")


def cache_get(key: str) -> Any | None:
    """Return the cached value for `key`, or None on a miss / Redis being down."""
    try:
        raw = _client.get(key)
    except redis.exceptions.RedisError:
        # Cache is an optimization, not a hard dependency -- a Redis outage
        # should degrade to "always hit the DB", not break the API.
        return None
    return json.loads(raw) if raw is not None else None


def cache_set(key: str, value: Any, ttl: int = DEFAULT_TTL) -> None:
    try:
        _client.setex(key, ttl, json.dumps(value, default=_json_default))
    except redis.exceptions.RedisError:
        pass


def cache_delete(*keys: str) -> None:
    if not keys:
        return
    try:
        _client.delete(*keys)
    except redis.exceptions.RedisError:
        pass


def cache_delete_pattern(pattern: str) -> None:
    """Delete every key matching a glob pattern, e.g. 'cache:history:3:*'."""
    try:
        keys = list(_client.scan_iter(match=pattern))
        if keys:
            _client.delete(*keys)
    except redis.exceptions.RedisError:
        pass


# ---- key helpers (keep key naming consistent between writers/readers) -----

def history_key(user_id: int, limit: int) -> str:
    return f"cache:history:{user_id}:{limit}"


def stats_key(user_id: int) -> str:
    return f"cache:stats:{user_id}"


def reports_key(user_id: int, limit: int) -> str:
    return f"cache:reports:{user_id}:{limit}"


def history_pattern(user_id: int) -> str:
    return f"cache:history:{user_id}:*"


def reports_pattern(user_id: int) -> str:
    return f"cache:reports:{user_id}:*"
