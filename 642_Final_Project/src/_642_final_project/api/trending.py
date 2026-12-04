"""Trending events: a Redis sorted set of view counts.

    key     trending:events
    member  event_id
    score   number of views

Every event view (GET /events/{id} and GET /events/{id}/details, which the GUI
calls when an event is selected) runs ZINCRBY. GET /events/trending reads the
top N with ZREVRANGE ... WITHSCORES, and each Event's `viewed` field is filled
from ZSCORE/ZMSCORE. View counts are never cached, so they are always live.

This shares the event cache's Redis connection but NOT its on/off switch:
views are always counted while Redis is configured, even with caching turned
off. Only when Redis isn't configured (or is unreachable) are views skipped,
`viewed` reads 0, and the trending endpoint returns 503.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Annotated

from fastapi import Depends

from .cache import EventCache, get_event_cache
from .schemas import Event

log = logging.getLogger(__name__)

KEY = "trending:events"


class TrendingUnavailable(Exception):
    pass


class Trending:
    def __init__(self, cache: EventCache) -> None:
        self._cache = cache

    @property
    def _redis(self):
        return self._cache.client  # ignores the cache on/off switch on purpose

    def record_view(self, event_id: int) -> int:
        """Add one view; returns the new count (0 if Redis is off or failing)."""
        r = self._redis
        if r is None:
            return 0
        try:
            return int(r.zincrby(KEY, 1, event_id))
        except Exception as e:  # noqa: BLE001 - a failed view count must not break the request
            log.warning("ZINCRBY failed for event %s: %s", event_id, e)
            return 0

    def remove(self, event_id: int) -> None:
        """Forget a deleted event's views."""
        r = self._redis
        if r is None:
            return
        try:
            r.zrem(KEY, event_id)
        except Exception as e:  # noqa: BLE001
            log.warning("ZREM failed for event %s: %s", event_id, e)

    def with_views(self, events: Iterable[Event]) -> list[Event]:
        """Copies of `events` with `viewed` filled in (one ZMSCORE round-trip)."""
        events = list(events)
        r = self._redis
        if r is None or not events:
            return events
        try:
            scores = r.zmscore(KEY, [e.event_id for e in events])
        except Exception as e:  # noqa: BLE001
            log.warning("ZMSCORE failed: %s", e)
            return events
        return [e.model_copy(update={"viewed": int(s or 0)}) for e, s in zip(events, scores, strict=True)]

    def top(self, all_events: Iterable[Event], limit: int) -> list[Event]:
        """The `limit` most-viewed events, highest first, with `viewed` set."""
        r = self._redis
        if r is None:
            raise TrendingUnavailable("Redis is not configured (set REDIS_URL), so trending is unavailable")
        try:
            # Ask for a few extra in case an id in the set no longer exists in PostgreSQL.
            ranked = r.zrevrange(KEY, 0, limit + 9, withscores=True)
        except Exception as e:  # noqa: BLE001
            raise TrendingUnavailable(f"Redis error: {e}") from e
        by_id = {e.event_id: e for e in all_events}
        out: list[Event] = []
        for member, score in ranked:
            event = by_id.get(int(member))
            if event is not None:
                out.append(event.model_copy(update={"viewed": int(score)}))
            if len(out) == limit:
                break
        return out


def get_trending(cache: Annotated[EventCache, Depends(get_event_cache)]) -> Trending:
    """FastAPI dependency."""
    return Trending(cache)
