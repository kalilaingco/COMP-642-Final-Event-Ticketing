"""Admin endpoints: sales, inventory, and event create/update/delete.

Every request must carry `X-User-Id` for a user whose role is 'admin'
(01_schema.sql). PostgreSQL is the source of truth; after each write the
event's MongoDB document is kept in step, the Redis event cache is cleared,
and a deleted event's trending views are dropped.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from pymongo.errors import PyMongoError

from . import queries as q
from .cache import EventCache, get_event_cache
from .event_content import EventContentStore, get_event_content_store
from .repository import ConflictError, NotFoundError, Repository, RepositoryError, get_repository
from .schemas import Event, EventContent, EventContentIn, EventIn, InventoryRow, SalesReport, User
from .trending import Trending, get_trending

log = logging.getLogger(__name__)

Repo = Annotated[Repository, Depends(get_repository)]
Cache = Annotated[EventCache, Depends(get_event_cache)]
ContentStore = Annotated[EventContentStore | None, Depends(get_event_content_store)]
Views = Annotated[Trending, Depends(get_trending)]


def require_admin(repo: Repo, x_user_id: Annotated[int | None, Header()] = None) -> User:
    if x_user_id is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "X-User-Id header required")
    try:
        user = repo.get_user(x_user_id)
    except NotFoundError as e:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(e)) from e
    if user.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"{user.full_name} is not an admin")
    return user


router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin)])


def _http(e: Exception) -> HTTPException:
    if isinstance(e, NotFoundError):
        return HTTPException(status.HTTP_404_NOT_FOUND, str(e))
    if isinstance(e, ConflictError):
        return HTTPException(status.HTTP_409_CONFLICT, str(e))
    return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e))


def _sync_mongo(store: EventContentStore | None, event: Event, content: EventContentIn | None) -> None:
    """Bring the event's MongoDB document in line after a PostgreSQL write.

    PostgreSQL already holds the change, so it isn't undone. If the admin sent
    details and they couldn't be saved, say so (503); a failure to copy only the
    synced fields is just logged.
    """
    if store is None:
        if content is not None:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                f"Event {event.event_id} was saved, but MongoDB isn't configured so its details weren't.",
            )
        return
    try:
        store.sync_event(event, content)
    except PyMongoError as e:
        log.warning("MongoDB sync failed for event %s: %s", event.event_id, e)
        if content is not None:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                f"Event {event.event_id} was saved, but its MongoDB details weren't: {e}",
            ) from e


@router.get("/sales", response_model=SalesReport)
def sales(repo: Repo) -> SalesReport:
    """Revenue, orders and tickets sold per event (from order_items / ticket_types)."""
    return repo.sales_report()


@router.get("/inventory", response_model=list[InventoryRow])
def inventory(repo: Repo) -> list[InventoryRow]:
    """Every ticket type with total / sold / remaining."""
    return repo.inventory()


@router.post("/events", response_model=Event, status_code=status.HTTP_201_CREATED)
def create_event(data: EventIn, repo: Repo, cache: Cache, store: ContentStore) -> Event:
    try:
        event = repo.create_event(data)
    except (NotFoundError, ConflictError, RepositoryError) as e:
        raise _http(e) from e
    cache.clear()
    _sync_mongo(store, event, data.content)
    return event


@router.put("/events/{event_id}", response_model=Event)
def update_event(event_id: int, data: EventIn, repo: Repo, cache: Cache, store: ContentStore) -> Event:
    try:
        event = repo.update_event(event_id, data)
    except (NotFoundError, ConflictError, RepositoryError) as e:
        raise _http(e) from e
    cache.clear()
    _sync_mongo(store, event, data.content)
    cache.clear()  # again, so a details request made mid-sync can't leave old content cached
    return event


@router.get("/events/{event_id}/content", response_model=EventContent)
def get_event_content(event_id: int, repo: Repo, store: ContentStore) -> EventContent:
    """The event's editable MongoDB content (tags + category details), read fresh: no cache, no view counted."""
    try:
        repo.get_event(event_id)
    except NotFoundError as e:
        raise _http(e) from e
    if store is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "MongoDB is not configured")
    try:
        return store.get_content(event_id)
    except PyMongoError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, f"MongoDB error: {e}") from e


@router.delete("/events/{event_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_event(event_id: int, repo: Repo, cache: Cache, store: ContentStore, views: Views) -> None:
    try:
        repo.delete_event(event_id)
    except (NotFoundError, ConflictError, RepositoryError) as e:
        raise _http(e) from e
    if store is not None:
        try:
            store.delete(event_id)
        except PyMongoError as e:
            log.warning("MongoDB delete failed for event %s: %s", event_id, e)
    views.remove(event_id)
    cache.clear()


# ---------- reports: the 03_queries.sql queries (see queries.py) ----------


def _db(repo: Repo):
    db = getattr(repo, "client", None)
    if db is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Reports need the Supabase repository")
    return db


def _report(name: str, sql: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Rows plus the SQL they implement, so clients can show the query alongside the result."""
    return {"query": name, "sql": sql.strip(), "rows": rows}


@router.get("/reports/venue-events")
def report_venue_events(repo: Repo, venue: str = "Crypto.com Arena") -> dict[str, Any]:
    """Q1: all events at a particular venue."""
    return _report("Q1", q.Q1_SQL, q.q1_events_at_venue(_db(repo), venue))


@router.get("/reports/user-tickets")
def report_user_tickets(repo: Repo, user_id: int = 3) -> dict[str, Any]:
    """Q2: all tickets purchased by a particular user."""
    return _report("Q2", q.Q2_SQL, q.q2_user_tickets(_db(repo), user_id))


@router.get("/reports/tickets-sold")
def report_tickets_sold(repo: Repo) -> dict[str, Any]:
    """Q3: total tickets sold for each event."""
    return _report("Q3", q.Q3_SQL, q.q3_tickets_sold_per_event(_db(repo)))


@router.get("/reports/event-inventory")
def report_event_inventory(repo: Repo, event_id: int = 6) -> dict[str, Any]:
    """Q4: remaining ticket inventory for an event."""
    return _report("Q4", q.Q4_SQL, q.q4_event_inventory(_db(repo), event_id))


@router.get("/reports/revenue")
def report_revenue(repo: Repo) -> dict[str, Any]:
    """Q5: total revenue for each event."""
    return _report("Q5", q.Q5_SQL, q.q5_revenue_per_event(_db(repo)))


@router.get("/reports/top-customers")
def report_top_customers(
    repo: Repo,
    limit: Annotated[int | None, Query(ge=1, le=1000)] = 5,
    sort_by: Literal["total_tickets", "total_paid"] = "total_tickets",
) -> dict[str, Any]:
    """Q6: top customers by tickets bought (or total paid). Defaults match 03 (LIMIT 5); see /reports/customers for all."""
    return _report("Q6", q.Q6_SQL, q.q6_top_customers(_db(repo), limit, sort_by))


@router.get("/reports/customers")
def report_customers(
    repo: Repo, sort_by: Literal["total_tickets", "total_paid"] = "total_tickets"
) -> dict[str, Any]:
    """Q6 without the LIMIT: every customer who has bought tickets (Admin Dashboard > Customers)."""
    return _report("Q6", q.Q6_SQL, q.q6_top_customers(_db(repo), None, sort_by))


@router.get("/reports/high-revenue")
def report_high_revenue(
    repo: Repo, min_revenue: Decimal | None = None, max_revenue: Decimal | None = None
) -> dict[str, Any]:
    """Q7: events whose revenue is within [min_revenue, max_revenue]; either bound optional (03 used > 3000)."""
    if min_revenue is not None and max_revenue is not None and min_revenue > max_revenue:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "min_revenue can't be more than max_revenue")
    return _report("Q7", q.Q7_SQL, q.q7_events_by_revenue(_db(repo), min_revenue, max_revenue))


@router.get("/reports/monthly-revenue")
def report_monthly_revenue(repo: Repo) -> dict[str, Any]:
    """Q8: monthly ticket revenue."""
    return _report("Q8", q.Q8_SQL, q.q8_monthly_revenue(_db(repo)))
