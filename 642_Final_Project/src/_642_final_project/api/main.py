"""FastAPI backend. Run with:  uv run 642-api   (docs at /docs)"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, status
from pymongo.errors import PyMongoError

from ..connections import check_all
from .event_content import EventContentStore, get_event_content_store
from .repository import NotFoundError, Repository, RepositoryError, SoldOutError, get_repository
from .schemas import Event, Health, Order, OrderCreate, TicketType, User, Venue

app = FastAPI(title="Event Ticketing API", version="0.1.0")

Repo = Annotated[Repository, Depends(get_repository)]
ContentStore = Annotated[EventContentStore | None, Depends(get_event_content_store)]


@app.get("/health", response_model=Health)
def health(repo: Repo) -> Health:
    """Pings each configured datastore (state is "ok", "error" or "not configured")."""
    checks = check_all()
    return Health(
        repository=repo.name,
        postgres=checks["postgres"].state,
        mongo=checks["mongo"].state,
        redis=checks["redis"].state,
    )


@app.get("/users", response_model=list[User])
def list_users(repo: Repo) -> list[User]:
    return repo.list_users()


@app.get("/venues", response_model=list[Venue])
def list_venues(repo: Repo) -> list[Venue]:
    return repo.list_venues()


@app.get("/events", response_model=list[Event])
def list_events(repo: Repo, category: str | None = None) -> list[Event]:
    return repo.list_events(category)


@app.get("/events/{event_id}", response_model=Event)
def get_event(event_id: int, repo: Repo) -> Event:
    try:
        return repo.get_event(event_id)
    except NotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e


@app.get("/events/{event_id}/ticket-types", response_model=list[TicketType])
def list_ticket_types(event_id: int, repo: Repo) -> list[TicketType]:
    try:
        return repo.list_ticket_types(event_id)
    except NotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e


@app.get("/events/{event_id}/details")
def get_event_details(event_id: int, repo: Repo, store: ContentStore) -> dict[str, Any]:
    """The event's MongoDB document, with reviewer names filled in from PostgreSQL.

    The document's shape varies by category, so it's returned as-is.
    """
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


@app.post("/orders", response_model=Order, status_code=status.HTTP_201_CREATED)
def create_order(order: OrderCreate, repo: Repo) -> Order:
    try:
        return repo.create_order(order)
    except NotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    except SoldOutError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    except RepositoryError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e)) from e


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
