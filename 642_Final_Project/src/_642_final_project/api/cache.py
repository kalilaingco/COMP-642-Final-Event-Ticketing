"""Redis read-through cache for event data (cache-aside, 60 s TTL).

Each cached endpoint asks the cache first. On a miss it loads the data from
the real source (PostgreSQL via the repository, MongoDB for details), stores
the JSON in Redis with a TTL, and returns it. Responses carry an `X-Cache`
header: HIT, MISS, or BYPASS when Redis is not configured, unreachable, or
switched off at runtime (PUT /cache, the GUI's Redis toggle).

If Redis fails mid-request the API keeps working: the error is logged and the
data comes straight from the source.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from functools import lru_cache
from typing import Any, TypeVar

from pydantic import TypeAdapter

from ..config import settings

log = logging.getLogger(__name__)

T = TypeVar("T")

TTL_SECONDS = 60
PREFIX = "event_cache"
TIMEOUT_S = 2


def events_key(category: str | None, venue: str | None = None) -> str:
    key = f"{PREFIX}:events:{'category:' + category if category else 'all'}"
    return f"{key}:venue:{venue}" if venue else key


def event_key(event_id: int) -> str:
    return f"{PREFIX}:event:{event_id}"


def ticket_types_key(event_id: int) -> str:
    return f"{PREFIX}:event:{event_id}:ticket-types"


def details_key(event_id: int) -> str:
    return f"{PREFIX}:event:{event_id}:details"


def eligibility_key(event_id: int, user_id: int) -> str:
    return f"{PREFIX}:event:{event_id}:eligibility:user:{user_id}"


@lru_cache
def _adapter(type_: Any) -> TypeAdapter:
    return TypeAdapter(type_)


class EventCache:
    def __init__(self, url: str | None, ttl: int = TTL_SECONDS) -> None:
        self.ttl = ttl
        self.enabled = True  # runtime on/off switch; meaningless when Redis isn't configured
        self._redis = None
        if url:
            from ..db_timing import TimedRedis

            # Thread-safe with a connection pool; sync endpoints run in a threadpool.
            # TimedRedis logs each command's time.
            self._redis = TimedRedis.from_url(url, socket_timeout=TIMEOUT_S, socket_connect_timeout=TIMEOUT_S)

    @property
    def configured(self) -> bool:
        return self._redis is not None

    @property
    def client(self):
        """The raw Redis client (None when not configured); shared with trending.py."""
        return self._redis

    @property
    def active(self) -> bool:
        return self.configured and self.enabled

    def set_enabled(self, enabled: bool) -> None:
        """Turn caching on/off. Clears cached entries so nothing stale is served after re-enabling."""
        self.enabled = enabled
        self.clear()

    def clear(self) -> None:
        self._delete_matching(f"{PREFIX}:*")

    def get_or_load(self, key: str, type_: Any, loader: Callable[[], T]) -> tuple[T, str]:
        """Return (value, status) where status is "HIT", "MISS" or "BYPASS".

        Exceptions raised by `loader` (e.g. NotFoundError) propagate and
        nothing is cached, so 404s are never stored.
        """
        if not self.active:
            return loader(), "BYPASS"

        adapter = _adapter(type_)
        try:
            raw = self._redis.get(key)
        except Exception as e:  # noqa: BLE001 - any Redis failure falls back to the source
            log.warning("Redis GET %s failed, bypassing cache: %s", key, e)
            return loader(), "BYPASS"

        if raw is not None:
            return adapter.validate_json(raw), "HIT"

        value = loader()
        try:
            self._redis.set(key, adapter.dump_json(value), ex=self.ttl)
        except Exception as e:  # noqa: BLE001
            log.warning("Redis SET %s failed: %s", key, e)
        return value, "MISS"

    def invalidate_details(self, event_id: int) -> None:
        """Drop one event's cached details document (its reviews changed)."""
        self._delete_matching(details_key(event_id))

    def invalidate_ticket_types(self) -> None:
        """Drop every cached ticket-type list (sold counts change when an order is placed)."""
        self._delete_matching(f"{PREFIX}:event:*:ticket-types")

    def invalidate_eligibility(self, user_id: int, event_id: int | None = None) -> None:
        """Drop a user's cached review-eligibility answers: for one event (they reviewed it)
        or for every event (they placed an order, so they may now hold tickets)."""
        if event_id is not None:
            self._delete_matching(eligibility_key(event_id, user_id))
        else:
            self._delete_matching(f"{PREFIX}:event:*:eligibility:user:{user_id}")

    def _delete_matching(self, pattern: str) -> None:
        # Runs even while caching is switched off, so entries never outlive a change.
        if self._redis is None:
            return
        try:
            keys = list(self._redis.scan_iter(match=pattern))
            if keys:
                self._redis.delete(*keys)
        except Exception as e:  # noqa: BLE001
            log.warning("Redis invalidation failed: %s", e)


@lru_cache(maxsize=1)
def get_event_cache() -> EventCache:
    """FastAPI dependency: one shared cache (pass-through when REDIS_URL is unset)."""
    return EventCache(settings.redis_url if settings.redis_configured else None)
