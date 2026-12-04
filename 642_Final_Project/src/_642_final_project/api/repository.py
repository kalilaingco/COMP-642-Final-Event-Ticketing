"""Data-access layer.

The API routes only talk to the `Repository` protocol. Implementations:

* `SupabaseRepository` -- PostgreSQL via the Supabase client (used whenever
  SUPABASE_URL / SUPABASE_KEY are set).
* `InMemoryRepository` -- seeded from 02_seed.sql; used when Supabase isn't
  configured, so the app still runs offline.
"""

from __future__ import annotations

import threading
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol

from ..config import settings
from . import seed
from .schemas import (
    Event,
    EventIn,
    EventSales,
    InventoryRow,
    Order,
    OrderCreate,
    OrderItem,
    SalesReport,
    TicketType,
    User,
    Venue,
)


class NotFoundError(Exception):
    pass


class SoldOutError(Exception):
    """Raised when a purchase would push quantity_sold past quantity_total.

    Mirrors the CHECK (quantity_sold <= quantity_total) constraint that makes
    the transaction in 04_transaction.sql fail.
    """


class ConflictError(Exception):
    """The change would break a business rule (e.g. deleting an event that has sales)."""


class Repository(Protocol):
    name: str

    def list_users(self) -> list[User]: ...
    def list_venues(self) -> list[Venue]: ...
    def list_events(self, category: str | None = None) -> list[Event]: ...
    def get_event(self, event_id: int) -> Event: ...
    def list_ticket_types(self, event_id: int) -> list[TicketType]: ...
    def create_order(self, order: OrderCreate) -> Order: ...
    def list_orders(self, user_id: int) -> list[Order]: ...
    # admin (SupabaseRepository only; the in-memory fallback is read-only for these)
    def get_user(self, user_id: int) -> User: ...
    def has_purchased(self, user_id: int, event_id: int) -> bool: ...
    def sales_report(self) -> SalesReport: ...
    def inventory(self) -> list[InventoryRow]: ...
    def create_event(self, data: EventIn) -> Event: ...
    def update_event(self, event_id: int, data: EventIn) -> Event: ...
    def delete_event(self, event_id: int) -> None: ...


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
        from ..db_timing import timed_supabase_client

        self._db = timed_supabase_client(url, key)  # logs each request's time

    @property
    def client(self):
        """The Supabase client, for the 03_queries.sql reports in queries.py."""
        return self._db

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

    # ---- admin ----

    @staticmethod
    @contextmanager
    def _db_errors() -> Iterator[None]:
        """Turn PostgREST failures (permissions, constraints) into RepositoryError."""
        from postgrest.exceptions import APIError

        try:
            yield
        except APIError as e:
            raise RepositoryError(f"{e.code}: {e.message}") from e

    @staticmethod
    def _event_row(data: EventIn) -> dict:
        return {
            "venue_id": data.venue_id,
            "title": data.title.strip(),
            "category": data.category,
            "start_time": data.start_time.isoformat(),
            "end_time": data.end_time.isoformat(),
            "status": data.status,
        }

    def _require_venue(self, venue_id: int) -> None:
        if not self._db.table("venues").select("venue_id").eq("venue_id", venue_id).execute().data:
            raise NotFoundError(f"Venue {venue_id} not found")

    def get_user(self, user_id: int) -> User:
        rows = (
            self._db.table("users").select("user_id, email, full_name, role").eq("user_id", user_id).execute().data
        )
        if not rows:
            raise NotFoundError(f"User {user_id} not found")
        return User(**rows[0])

    def has_purchased(self, user_id: int, event_id: int) -> bool:
        """Has this user ordered at least one ticket for this event?

        order_items JOIN orders JOIN ticket_types WHERE o.user_id = :user AND t.event_id = :event LIMIT 1
        """
        rows = (
            self._db.table("order_items")
            .select("order_item_id, orders!inner(user_id), ticket_types!inner(event_id)")
            .eq("orders.user_id", user_id)
            .eq("ticket_types.event_id", event_id)
            .limit(1)
            .execute()
            .data
        )
        return bool(rows)

    def sales_report(self) -> SalesReport:
        events = self.list_events()
        types = self._db.table("ticket_types").select("event_id, quantity_total, quantity_sold").execute().data
        items = self._db.table("order_items").select("order_id, quantity, unit_price, ticket_types(event_id)").execute().data

        capacity: dict[int, int] = defaultdict(int)
        sold: dict[int, int] = defaultdict(int)
        for t in types:
            capacity[t["event_id"]] += t["quantity_total"]
            sold[t["event_id"]] += t["quantity_sold"]
        revenue: dict[int, Decimal] = defaultdict(Decimal)
        orders: dict[int, set[int]] = defaultdict(set)
        for i in items:
            eid = i["ticket_types"]["event_id"]
            revenue[eid] += _money(i["unit_price"]) * i["quantity"]
            orders[eid].add(i["order_id"])

        rows = [
            EventSales(
                event_id=e.event_id,
                title=e.title,
                category=e.category,
                start_time=e.start_time,
                status=e.status,
                orders=len(orders[e.event_id]),
                tickets_sold=sold[e.event_id],
                capacity=capacity[e.event_id],
                revenue=revenue[e.event_id],
            )
            for e in events
        ]
        rows.sort(key=lambda r: (r.revenue, r.tickets_sold), reverse=True)
        return SalesReport(
            total_revenue=sum((r.revenue for r in rows), Decimal("0")),
            total_tickets_sold=sum(r.tickets_sold for r in rows),
            total_orders=len({i["order_id"] for i in items}),
            events=rows,
        )

    def inventory(self) -> list[InventoryRow]:
        rows = (
            self._db.table("ticket_types")
            .select("*, events(title, status, start_time)")
            .execute()
            .data
        )
        rows.sort(key=lambda r: (r["events"]["start_time"], r["ticket_type_id"]))
        return [
            InventoryRow(
                ticket_type_id=r["ticket_type_id"],
                event_id=r["event_id"],
                event_title=r["events"]["title"],
                event_status=r["events"]["status"],
                name=r["name"],
                price=_money(r["price"]),
                quantity_total=r["quantity_total"],
                quantity_sold=r["quantity_sold"],
                remaining=r["quantity_total"] - r["quantity_sold"],
            )
            for r in rows
        ]

    def create_event(self, data: EventIn) -> Event:
        self._require_venue(data.venue_id)
        with self._db_errors():
            event_id = self._db.table("events").insert(self._event_row(data)).execute().data[0]["event_id"]
            if data.ticket_types:
                try:
                    self._db.table("ticket_types").insert(
                        [
                            {"event_id": event_id, "name": t.name.strip(), "price": str(t.price),
                             "quantity_total": t.quantity_total}
                            for t in data.ticket_types
                        ]
                    ).execute()
                except Exception:
                    # No multi-statement transactions over PostgREST: undo the event by hand.
                    self._db.table("events").delete().eq("event_id", event_id).execute()
                    raise
        return self.get_event(event_id)

    def update_event(self, event_id: int, data: EventIn) -> Event:
        self.get_event(event_id)
        self._require_venue(data.venue_id)
        existing = {t.ticket_type_id: t for t in self.list_ticket_types(event_id)}

        # Validate everything before writing anything.
        keep: set[int] = set()
        for t in data.ticket_types:
            if t.ticket_type_id is None:
                continue
            current = existing.get(t.ticket_type_id)
            if current is None:
                raise NotFoundError(f"Ticket type {t.ticket_type_id} does not belong to event {event_id}")
            if t.quantity_total < current.quantity_sold:
                raise ConflictError(
                    f"'{current.name}' already has {current.quantity_sold} sold; quantity can't go below that"
                )
            keep.add(t.ticket_type_id)
        removed = [tt for tid, tt in existing.items() if tid not in keep]
        for tt in removed:
            if tt.quantity_sold:
                raise ConflictError(f"Can't remove '{tt.name}': {tt.quantity_sold} ticket(s) already sold")

        with self._db_errors():
            self._db.table("events").update(self._event_row(data)).eq("event_id", event_id).execute()
            for t in data.ticket_types:
                row = {"name": t.name.strip(), "price": str(t.price), "quantity_total": t.quantity_total}
                if t.ticket_type_id is None:
                    self._db.table("ticket_types").insert({**row, "event_id": event_id}).execute()
                else:
                    self._db.table("ticket_types").update(row).eq("ticket_type_id", t.ticket_type_id).execute()
            if removed:
                self._db.table("ticket_types").delete().in_(
                    "ticket_type_id", [tt.ticket_type_id for tt in removed]
                ).execute()
        return self.get_event(event_id)

    def delete_event(self, event_id: int) -> None:
        self.get_event(event_id)
        type_ids = [t.ticket_type_id for t in self.list_ticket_types(event_id)]
        if type_ids:
            sold = self._db.table("order_items").select("quantity").in_("ticket_type_id", type_ids).execute().data
            if sold:
                n = sum(r["quantity"] for r in sold)
                raise ConflictError(
                    f"Event {event_id} has {n} ticket(s) sold, so deleting it would erase order history. "
                    "Set its status to 'cancelled' instead."
                )
        with self._db_errors():
            if type_ids:
                self._db.table("ticket_types").delete().eq("event_id", event_id).execute()
            self._db.table("events").delete().eq("event_id", event_id).execute()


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
