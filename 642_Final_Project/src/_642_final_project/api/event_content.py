"""MongoDB access for flexible per-event content (the `event_content` collection).

Each document is linked to a PostgreSQL event by `eventId` and holds fields
that vary by category: performers/concertDetails for concerts,
speakers/schedule/conferenceDetails for conferences, teams/gameDetails/gameStats
for sports, plus tags and reviews for everything.
"""

from __future__ import annotations

from typing import Any

from ..config import settings

COLLECTION = "event_content"
TIMEOUT_MS = 5000


class EventContentStore:
    def __init__(self, uri: str, db_name: str, collection: str = COLLECTION) -> None:
        from pymongo import MongoClient

        # One client per process: it pools connections and is thread-safe.
        self._client = MongoClient(uri, serverSelectionTimeoutMS=TIMEOUT_MS)
        self._col = self._client[db_name][collection]

    def get(self, event_id: int) -> dict[str, Any] | None:
        return self._col.find_one({"eventId": event_id}, {"_id": 0})


_store: EventContentStore | None = None


def get_event_content_store() -> EventContentStore | None:
    """FastAPI dependency; None when MongoDB isn't configured."""
    global _store
    if _store is None and settings.mongo_configured and settings.mongo_db:
        _store = EventContentStore(settings.mongo_uri, settings.mongo_db)
    return _store
