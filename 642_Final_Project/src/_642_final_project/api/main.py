"""FastAPI backend. Run with:  uv run 642-api   (docs at /docs)"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any
from urllib.parse import unquote

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from pymongo.errors import PyMongoError

from ..config import settings
from ..connections import check_all
from ..db_timing import request_window
from . import admin, queries
from . import cache as keys
from .cache import EventCache, get_event_cache
from .event_content import EventContentStore, get_event_content_store
from .repository import NotFoundError, Repository, RepositoryError, SoldOutError, get_repository
from .schemas import (
    CacheState,
    Event,
    Health,
    Order,
    OrderCreate,
    ReviewEligibility,
    ReviewIn,
    TicketType,
    User,
    Venue,
)
from .trending import Trending, TrendingUnavailable, get_trending

app = FastAPI(title="Event Ticketing API", version="0.1.0")
app.include_router(admin.router)  # /admin/* (sales, inventory, events, reports)


@app.middleware("http")
async def log_db_time(request: Request, call_next):
    """Log one line per request: first query sent -> last query returned (see db_timing.py)."""
    label = f"{request.method} {request.url.path}" + (f"?{unquote(request.url.query)}" if request.url.query else "")
    with request_window(label):
        return await call_next(request)


Repo = Annotated[Repository, Depends(get_repository)]
ContentStore = Annotated[EventContentStore | None, Depends(get_event_content_store)]
Cache = Annotated[EventCache, Depends(get_event_cache)]
Views = Annotated[Trending, Depends(get_trending)]


@app.get("/health", response_model=Health)
def health(repo: Repo, cache: Cache) -> Health:
    """Pings each configured datastore (state is "ok", "error" or "not configured")."""
    checks = check_all()
    return Health(
        repository=repo.name,
        postgres=checks["postgres"].state,
        mongo=checks["mongo"].state,
        redis=checks["redis"].state,
        redis_cache=cache.active,
    )


@app.get("/cache", response_model=CacheState)
def get_cache_state(cache: Cache) -> CacheState:
    return CacheState(enabled=cache.active)


@app.put("/cache", response_model=CacheState)
def set_cache_state(state: CacheState, cache: Cache) -> CacheState:
    """Switch the Redis event cache on or off at runtime (clears cached entries either way)."""
    if state.enabled and not cache.configured:
        raise HTTPException(status.HTTP_409_CONFLICT, "Redis is not configured (set REDIS_URL)")
    cache.set_enabled(state.enabled)
    return CacheState(enabled=cache.active)


@app.get("/users", response_model=list[User])
def list_users(repo: Repo) -> list[User]:
    return repo.list_users()


@app.get("/venues", response_model=list[Venue])
def list_venues(repo: Repo) -> list[Venue]:
    return repo.list_venues()


@app.get("/events", response_model=list[Event])
def list_events(
    repo: Repo,
    cache: Cache,
    views: Views,
    response: Response,
    category: str | None = None,
    venue: str | None = None,
) -> list[Event]:
    """Events, optionally filtered by category and/or venue name (venue uses Q1, see queries.py)."""
    events, response.headers["X-Cache"] = cache.get_or_load(
        keys.events_key(category, venue), list[Event], lambda: _load_events(repo, category, venue)
    )
    return views.with_views(events)


def _load_events(repo: Repository, category: str | None, venue: str | None) -> list[Event]:
    events = repo.list_events(category)
    if not venue:
        return events
    db = getattr(repo, "client", None)
    if db is None:  # in-memory fallback has no PostgREST client
        return [e for e in events if e.venue_name == venue]
    # Q1 (events JOIN venues WHERE v.name = :venue ORDER BY start_time) decides which
    # events match and their order; the full Event rows come from the list above.
    by_id = {e.event_id: e for e in events}
    return [by_id[r["event_id"]] for r in queries.q1_events_at_venue(db, venue) if r["event_id"] in by_id]


# Declared before /events/{event_id} so "trending" isn't parsed as an id.
@app.get("/events/trending", response_model=list[Event])
def trending_events(
    repo: Repo, cache: Cache, views: Views, limit: Annotated[int, Query(ge=1, le=50)] = 10
) -> list[Event]:
    """Most-viewed events, highest first (Redis sorted set). `viewed` is the popularity score."""
    all_events, _ = cache.get_or_load(keys.events_key(None), list[Event], lambda: repo.list_events(None))
    try:
        return views.top(all_events, limit)
    except TrendingUnavailable as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e)) from e


@app.get("/events/{event_id}", response_model=Event)
def get_event(event_id: int, repo: Repo, cache: Cache, views: Views, response: Response) -> Event:
    try:
        event, response.headers["X-Cache"] = cache.get_or_load(
            keys.event_key(event_id), Event, lambda: repo.get_event(event_id)
        )
        return event.model_copy(update={"viewed": views.record_view(event_id)})
    except NotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e


@app.get("/events/{event_id}/ticket-types", response_model=list[TicketType])
def list_ticket_types(event_id: int, repo: Repo, cache: Cache, response: Response) -> list[TicketType]:
    try:
        types, response.headers["X-Cache"] = cache.get_or_load(
            keys.ticket_types_key(event_id), list[TicketType], lambda: repo.list_ticket_types(event_id)
        )
        return types
    except NotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e


@app.get("/events/{event_id}/details")
def get_event_details(
    event_id: int, repo: Repo, store: ContentStore, cache: Cache, views: Views, response: Response
) -> dict[str, Any]:
    """The event's MongoDB document, with reviewer names filled in from PostgreSQL.

    The document's shape varies by category, so it's returned as-is.
    The finished (name-enriched) document is what gets cached. Each call counts
    as a view; `viewed` (the live count) is added after the cache lookup.
    """
    doc, response.headers["X-Cache"] = cache.get_or_load(
        keys.details_key(event_id), dict[str, Any], lambda: _load_event_details(event_id, repo, store)
    )
    return {**doc, "viewed": views.record_view(event_id)}


def _load_event_details(event_id: int, repo: Repository, store: EventContentStore | None) -> dict[str, Any]:
    try:
        repo.get_event(event_id)
    except NotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    if store is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "MongoDB is not configured")
    try:
        doc = store.get(event_id)
    except PyMongoError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, f"MongoDB error: {e}") from e
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No details document for event {event_id}")

    names = {u.user_id: u.full_name for u in repo.list_users()}
    for review in doc.get("reviews") or []:
        uid = review.get("userId")
        review["userName"] = names.get(uid, f"User {uid}")
    return doc


# ---------- reviews (stored in the event's MongoDB document) ----------


def _review_check(event_id: int, user_id: int, repo: Repository) -> ReviewEligibility:
    """Who may review: anyone who bought tickets to the event, except the ADMIN account.

    The review type follows the clock, like the existing data: before the event
    starts it's a "pre-event" review, afterwards a "post-event" one.
    """
    try:
        event = repo.get_event(event_id)
        user = repo.get_user(user_id)
    except NotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    review_type = "pre-event" if event.start_time > datetime.now() else "post-event"
    if user.email == settings.admin_email:
        return ReviewEligibility(can_review=False, reason="Admins can't write reviews.", review_type=review_type)
    if not repo.has_purchased(user_id, event_id):
        return ReviewEligibility(
            can_review=False, reason="Only customers with tickets to this event can review it.", review_type=review_type
        )
    return ReviewEligibility(can_review=True, review_type=review_type)


@app.get("/events/{event_id}/reviews/eligibility", response_model=ReviewEligibility)
def review_eligibility(
    event_id: int, user_id: int, repo: Repo, store: ContentStore, cache: Cache, response: Response
) -> ReviewEligibility:
    """Can this user review this event right now? Includes their existing review of that type, if any.

    Cached per (event, user). Placing an order or posting a review drops the
    affected entries; the 60 s TTL bounds the pre-/post-event switch at start time.
    """
    try:
        check, response.headers["X-Cache"] = cache.get_or_load(
            keys.eligibility_key(event_id, user_id),
            ReviewEligibility,
            lambda: _load_review_eligibility(event_id, user_id, repo, store),
        )
    except PyMongoError:
        # Eligibility still stands; the GUI just won't prefill. Not cached, so the
        # existing review shows up once MongoDB answers again.
        check = _review_check(event_id, user_id, repo)
    return check


def _load_review_eligibility(
    event_id: int, user_id: int, repo: Repository, store: EventContentStore | None
) -> ReviewEligibility:
    check = _review_check(event_id, user_id, repo)
    if check.can_review and store is not None:
        check.existing = store.get_review(event_id, user_id, check.review_type)  # PyMongoError: caller handles
    return check


@app.post("/events/{event_id}/reviews")
def add_review(event_id: int, review: ReviewIn, repo: Repo, store: ContentStore, cache: Cache) -> dict[str, Any]:
    """Add a review (or replace the user's earlier one of the same type). Returns the updated details document."""
    check = _review_check(event_id, review.user_id, repo)
    if not check.can_review:
        raise HTTPException(status.HTTP_403_FORBIDDEN, check.reason)
    if store is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "MongoDB is not configured")
    doc = {"userId": review.user_id, "rating": review.rating, "comment": review.comment, "reviewType": check.review_type}
    try:
        saved = store.save_review(event_id, doc)
    except PyMongoError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, f"MongoDB error: {e}") from e
    if not saved:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No details document for event {event_id}")
    cache.invalidate_details(event_id)
    cache.invalidate_eligibility(review.user_id, event_id)  # its `existing` review changed
    return _load_event_details(event_id, repo, store)  # fresh, with reviewer names; doesn't count as a view


@app.post("/orders", response_model=Order, status_code=status.HTTP_201_CREATED)
def create_order(order: OrderCreate, repo: Repo, cache: Cache) -> Order:
    try:
        created = repo.create_order(order)
    except NotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    except SoldOutError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    except RepositoryError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e)) from e
    # Sold counts changed, so cached ticket-type lists are stale.
    cache.invalidate_ticket_types()
    # The buyer may now hold tickets to events they couldn't review before.
    cache.invalidate_eligibility(order.user_id)
    return created


@app.get("/users/{user_id}/orders", response_model=list[Order])
def list_orders(user_id: int, repo: Repo) -> list[Order]:
    try:
        return repo.list_orders(user_id)
    except NotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e


def run() -> None:
    """Entry point for `642-api`."""
    import uvicorn

    uvicorn.run("_642_final_project.api.main:app", host="127.0.0.1", port=8000, reload=True)
