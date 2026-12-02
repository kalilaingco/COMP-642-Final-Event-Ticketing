"""Data-access layer.

The API routes only talk to the `Repository` protocol. Implementations:

* `SupabaseRepository` -- PostgreSQL via the Supabase client (used whenever
  SUPABASE_URL / SUPABASE_KEY are set).
* `InMemoryRepository` -- seeded from 02_seed.sql; used when Supabase isn't
  configured, so the app still runs offline.
"""

from __future__ import annotations

import threading
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol

from ..config import settings
from . import seed
from .schemas import Event, Order, OrderCreate, OrderItem, TicketType, User, Venue


class NotFoundError(Exception):
    pass


class SoldOutError(Exception):
    """Raised when a purchase would push quantity_sold past quantity_total.

    Mirrors the CHECK (quantity_sold <= quantity_total) constraint that makes
    the transaction in 04_transaction.sql fail.
    """


class Repository(Protocol):
    name: str

    def list_users(self) -> list[User]: ...
    def list_venues(self) -> list[Venue]: ...
    def list_events(self, category: str | None = None) -> list[Event]: ...
    def get_event(self, event_id: int) -> Event: ...
    def list_ticket_types(self, event_id: int) -> list[TicketType]: ...
    def create_order(self, order: OrderCreate) -> Order: ...
    def list_orders(self, user_id: int) -> list[Order]: ...


class InMemoryRepository:
    """Thread-safe in-memory stand-in for PostgreSQL."""

    name = "in-memory"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._users = {u.user_id: u for u in seed.USERS}
        self._venues = {v.venue_id: v for v in seed.VENUES}
        self._events = {e.event_id: e for e in seed.events(self._venues)}
        self._ticket_types = {t.ticket_type_id: t for t in seed.TICKET_TYPES}
        self._orders: dict[int, Order] = {}
        self._next_order_id = 1

    def list_users(self) -> list[User]:
        return list(self._users.values())

    def list_venues(self) -> list[Venue]:
        return list(self._venues.values())

    def list_events(self, category: str | None = None) -> list[Event]:
        events = self._events.values()
        if category:
            events = [e for e in events if e.category == category]
        return sorted(events, key=lambda e: e.start_time)

    def get_event(self, event_id: int) -> Event:
        try:
            return self._events[event_id]
        except KeyError:
            raise NotFoundError(f"Event {event_id} not found") from None

    def list_ticket_types(self, event_id: int) -> list[TicketType]:
        self.get_event(event_id)
        return [t for t in self._ticket_types.values() if t.event_id == event_id]

    def create_order(self, order: OrderCreate) -> Order:
        # All-or-nothing, like the BEGIN ... COMMIT block in 04_transaction.sql.
        with self._lock:
            if order.user_id not in self._users:
                raise NotFoundError(f"User {order.user_id} not found")

            items: list[OrderItem] = []
            for item in order.items:
                tt = self._ticket_types.get(item.ticket_type_id)
                if tt is None:
                    raise NotFoundError(f"Ticket type {item.ticket_type_id} not found")
                if tt.quantity_sold + item.quantity > tt.quantity_total:
                    raise SoldOutError(
                        f"Only {tt.remaining} '{tt.name}' tickets left, "
                        f"requested {item.quantity}"
                    )
                items.append(
                    OrderItem(
                        ticket_type_id=tt.ticket_type_id,
                        event_title=self._events[tt.event_id].title,
                        ticket_name=tt.name,
                        quantity=item.quantity,
                        unit_price=tt.price,
                    )
                )

            # Validation passed -> apply every change.
            for item in order.items:
                self._ticket_types[item.ticket_type_id].quantity_sold += item.quantity

            new_order = Order(
                order_id=self._next_order_id,
                user_id=order.user_id,
                order_date=datetime.now(),
                total_amount=sum((i.unit_price * i.quantity for i in items), Decimal("0")),
                status="paid",
                items=items,
            )
            self._orders[new_order.order_id] = new_order
            self._next_order_id += 1
            return new_order

    def list_orders(self, user_id: int) -> list[Order]:
        if user_id not in self._users:
            raise NotFoundError(f"User {user_id} not found")
        return sorted(
            (o for o in self._orders.values() if o.user_id == user_id),
            key=lambda o: o.order_date,
            reverse=True,
        )


def _money(value: Any) -> Decimal:
    """PostgREST returns NUMERIC as JSON numbers; normalise to 2-dp Decimals."""
    return Decimal(str(value)).quantize(Decimal("0.01"))


class RepositoryError(Exception):
    """Unexpected datastore failure (misconfiguration, missing function, ...)."""


class SupabaseRepository:
    """PostgreSQL via Supabase (PostgREST). Table/column names follow 01_schema.sql."""

    name = "supabase"

    # Nested select: orders -> order_items -> ticket_types -> events
    _ORDER_SELECT = (
        "order_id, user_id, order_date, total_amount, status, "
        "order_items(ticket_type_id, quantity, unit_price, ticket_types(name, events(title)))"
    )

    def __init__(self, url: str, key: str) -> None:
        from supabase import create_client

        self._db = create_client(url, key)

    # ---- mapping helpers ----

    @staticmethod
    def _event(row: dict) -> Event:
        venue = row.pop("venues", None) or {}
        return Event(**row, venue_name=venue.get("name", ""))

    @staticmethod
    def _ticket_type(row: dict) -> TicketType:
        return TicketType(**{**row, "price": _money(row["price"])})

    @staticmethod
    def _order(row: dict) -> Order:
        items = [
            OrderItem(
                ticket_type_id=i["ticket_type_id"],
                event_title=i["ticket_types"]["events"]["title"],
                ticket_name=i["ticket_types"]["name"],
                quantity=i["quantity"],
                unit_price=_money(i["unit_price"]),
            )
            for i in sorted(row.pop("order_items"), key=lambda i: i["ticket_type_id"])
        ]
        return Order(**{**row, "total_amount": _money(row["total_amount"])}, items=items)

    def _require_user(self, user_id: int) -> None:
        rows = self._db.table("users").select("user_id").eq("user_id", user_id).execute().data
        if not rows:
            raise NotFoundError(f"User {user_id} not found")

    # ---- Repository protocol ----

    def list_users(self) -> list[User]:
        rows = self._db.table("users").select("user_id, email, full_name, role").order("user_id").execute().data
        return [User(**r) for r in rows]

    def list_venues(self) -> list[Venue]:
        rows = self._db.table("venues").select("*").order("venue_id").execute().data
        return [Venue(**r) for r in rows]

    def list_events(self, category: str | None = None) -> list[Event]:
        query = self._db.table("events").select("*, venues(name)")
        if category:
            query = query.eq("category", category)
        return [self._event(r) for r in query.order("start_time").execute().data]

    def get_event(self, event_id: int) -> Event:
        rows = self._db.table("events").select("*, venues(name)").eq("event_id", event_id).execute().data
        if not rows:
            raise NotFoundError(f"Event {event_id} not found")
        return self._event(rows[0])

    def list_ticket_types(self, event_id: int) -> list[TicketType]:
        self.get_event(event_id)
        rows = (
            self._db.table("ticket_types").select("*").eq("event_id", event_id).order("ticket_type_id").execute().data
        )
        return [self._ticket_type(r) for r in rows]

    def create_order(self, order: OrderCreate) -> Order:
        from postgrest.exceptions import APIError

        # All writes happen inside the create_order() Postgres function
        # (05_create_order_function.sql) so the purchase is one transaction.
        try:
            order_id = (
                self._db.rpc(
                    "create_order",
                    {
                        "p_user_id": order.user_id,
                        "p_items": [i.model_dump() for i in order.items],
                        "p_payment_method": order.payment_method,
                    },
                )
                .execute()
                .data
            )
        except APIError as e:
            if e.code == "P0002":
                raise NotFoundError(e.message) from e
            if e.code == "23514":  # our RAISE, or the table's CHECK constraint
                raise SoldOutError(e.message) from e
            if e.code == "PGRST202":
                raise RepositoryError(
                    "create_order() function is missing in Supabase -- "
                    "run 05_create_order_function.sql in the SQL editor"
                ) from e
            raise RepositoryError(f"{e.code}: {e.message}") from e

        rows = self._db.table("orders").select(self._ORDER_SELECT).eq("order_id", order_id).execute().data
        return self._order(rows[0])

    def list_orders(self, user_id: int) -> list[Order]:
        self._require_user(user_id)
        rows = (
            self._db.table("orders")
            .select(self._ORDER_SELECT)
            .eq("user_id", user_id)
            .order("order_date", desc=True)
            .execute()
            .data
        )
        return [self._order(r) for r in rows]


_repository: Repository | None = None


def get_repository() -> Repository:
    """FastAPI dependency: Supabase when configured, otherwise in-memory sample data."""
    global _repository
    if _repository is None:
        if settings.postgres_configured:
            _repository = SupabaseRepository(settings.supabase_url, settings.supabase_key)
        #else:
            #_repository = InMemoryRepository()
    return _repository
