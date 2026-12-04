"""MongoDB access for flexible per-event content (the `event_content` collection).

Each document is linked to a PostgreSQL event by `eventId` and holds fields
that vary by category: performers/concertDetails for concerts,
speakers/schedule/conferenceDetails for conferences, teams/gameDetails/gameStats
for sports, plus tags and reviews for everything.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from ..config import settings

if TYPE_CHECKING:
    from .schemas import Event, EventContent, EventContentIn

COLLECTION = "event_content"
TIMEOUT_MS = 5000


class EventContentStore:
    def __init__(self, uri: str, db_name: str, collection: str = COLLECTION) -> None:
        from pymongo import MongoClient

        from ..db_timing import MONGO_LISTENERS

        # One client per process: it pools connections and is thread-safe.
        self._client = MongoClient(uri, serverSelectionTimeoutMS=TIMEOUT_MS, event_listeners=MONGO_LISTENERS)
        self._col = self._client[db_name][collection]

    def get(self, event_id: int) -> dict[str, Any] | None:
        return self._col.find_one({"eventId": event_id}, {"_id": 0})

    @staticmethod
    def _date(dt: datetime) -> dict[str, str]:
        # Existing documents store dates as Extended-JSON-style {"$date": "...Z"} objects; match them.
        return {"$date": dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")}

    def get_content(self, event_id: int) -> EventContent:
        """The admin-editable part of the document (empty if there is no document yet)."""
        from .schemas import CONTENT_RESERVED_KEYS, EventContent

        doc = self._col.find_one({"eventId": event_id}, {"_id": 0}) or {}
        return EventContent(
            tags=doc.get("tags") or [],
            details={k: v for k, v in doc.items() if k not in CONTENT_RESERVED_KEYS},
            review_count=len(doc.get("reviews") or []),
        )

    def sync_event(self, event: Event, content: EventContentIn | None = None) -> None:
        """Copy an event's PostgreSQL fields into its document, creating it if needed.

        With `content`, also replace the tags and the category-specific details:
        detail fields missing from `content.details` are removed. Without it, the
        document's content is left untouched. Reviews are never changed here.
        """
        from .schemas import CONTENT_RESERVED_KEYS

        update: dict[str, dict] = {
            "$set": {
                "venueId": event.venue_id,
                "title": event.title,
                "category": event.category,
                "startTime": self._date(event.start_time),
                "endTime": self._date(event.end_time),
                "status": event.status,
            },
            "$setOnInsert": {"eventId": event.event_id, "reviews": []},
        }
        if content is None:
            update["$setOnInsert"]["tags"] = []
        else:
            update["$set"]["tags"] = content.tags
            update["$set"].update(content.details)
            current = self._col.find_one({"eventId": event.event_id}, {"_id": 0}) or {}
            removed = [k for k in current if k not in CONTENT_RESERVED_KEYS and k not in content.details]
            if removed:
                update["$unset"] = {k: "" for k in removed}
        self._col.update_one({"eventId": event.event_id}, update, upsert=True)

    def get_review(self, event_id: int, user_id: int, review_type: str) -> dict[str, Any] | None:
        doc = self._col.find_one({"eventId": event_id}, {"_id": 0, "reviews": 1}) or {}
        return next(
            (r for r in doc.get("reviews") or [] if r.get("userId") == user_id and r.get("reviewType") == review_type),
            None,
        )

    def save_review(self, event_id: int, review: dict[str, Any]) -> bool:
        """Add the review, or replace this user's earlier review of the same type.

        Returns False if the event has no document to hold it.
        """
        match = {"userId": review["userId"], "reviewType": review["reviewType"]}
        replaced = self._col.update_one(
            {"eventId": event_id, "reviews": {"$elemMatch": match}},
            {"$set": {"reviews.$[mine]": review}},
            array_filters=[{"mine.userId": match["userId"], "mine.reviewType": match["reviewType"]}],
        )
        if replaced.matched_count:
            return True
        return self._col.update_one({"eventId": event_id}, {"$push": {"reviews": review}}).matched_count == 1

    def delete(self, event_id: int) -> None:
        self._col.delete_one({"eventId": event_id})


_store: EventContentStore | None = None


def get_event_content_store() -> EventContentStore | None:
    """FastAPI dependency; None when MongoDB isn't configured."""
    global _store
    if _store is None and settings.mongo_configured and settings.mongo_db:
        _store = EventContentStore(settings.mongo_uri, settings.mongo_db)
    return _store
