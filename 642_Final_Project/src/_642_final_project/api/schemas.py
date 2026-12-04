"""Pydantic models shared by the API. Field names mirror 01_schema.sql."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


class User(BaseModel):
    user_id: int
    email: str
    full_name: str
    role: Literal["customer", "admin"] = "customer"


class Venue(BaseModel):
    venue_id: int
    name: str
    address: str
    city: str
    capacity: int


class Event(BaseModel):
    event_id: int
    venue_id: int
    venue_name: str
    title: str
    category: str
    start_time: datetime
    end_time: datetime
    status: str = "scheduled"
    viewed: int = 0  # live view count from the Redis sorted set (trending.py)


class TicketType(BaseModel):
    ticket_type_id: int
    event_id: int
    name: str
    price: Decimal
    quantity_total: int
    quantity_sold: int

    @property
    def remaining(self) -> int:
        return self.quantity_total - self.quantity_sold


class OrderItemIn(BaseModel):
    ticket_type_id: int
    quantity: int = Field(gt=0)


class OrderCreate(BaseModel):
    user_id: int
    items: list[OrderItemIn] = Field(min_length=1)
    payment_method: Literal["card", "paypal", "apple_pay"] = "card"


class OrderItem(BaseModel):
    ticket_type_id: int
    event_title: str
    ticket_name: str
    quantity: int
    unit_price: Decimal


class Order(BaseModel):
    order_id: int
    user_id: int
    order_date: datetime
    total_amount: Decimal
    status: str
    items: list[OrderItem]


class ReviewIn(BaseModel):
    user_id: int
    rating: int = Field(ge=1, le=5)
    comment: str = Field(min_length=1, max_length=1000)

    @model_validator(mode="after")
    def _strip(self) -> ReviewIn:
        self.comment = self.comment.strip()
        if not self.comment:
            raise ValueError("comment can't be blank")
        return self


class ReviewEligibility(BaseModel):
    can_review: bool
    reason: str = ""  # why not, when can_review is False
    review_type: Literal["pre-event", "post-event"]  # what a review written now would be
    existing: dict | None = None  # the user's review of that type, if they already wrote one


class Health(BaseModel):
    api: str = "ok"
    repository: str
    postgres: str
    mongo: str
    redis: str
    redis_cache: bool  # whether the API currently reads/writes the Redis event cache


class CacheState(BaseModel):
    enabled: bool


# ---------- admin ----------

class TicketTypeIn(BaseModel):
    """A ticket type in an event form. With ticket_type_id it updates that row; without, it's new."""

    ticket_type_id: int | None = None
    name: str = Field(min_length=1, max_length=50)
    price: Decimal = Field(ge=0, max_digits=10, decimal_places=2)
    quantity_total: int = Field(gt=0)


# MongoDB event_content fields the admin can't set through `details`: the ones
# copied from PostgreSQL on every save, plus tags (own field) and customer reviews.
CONTENT_RESERVED_KEYS = frozenset(
    {"_id", "eventId", "venueId", "title", "category", "startTime", "endTime", "status", "tags", "reviews"}
)


def _check_keys(value: Any, path: str = "details") -> None:
    """No '$' operators or dotted/NUL field names anywhere in the document."""
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str) or not k or k.startswith("$") or "." in k or "\x00" in k:
                raise ValueError(f"{path}: field name {k!r} isn't allowed (no '$', '.', or empty names)")
            _check_keys(v, f"{path}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            _check_keys(v, f"{path}[{i}]")


class EventContentIn(BaseModel):
    """Editable part of the event's MongoDB document."""

    tags: list[str] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)  # category-specific: performers, schedule, teams, ...

    @model_validator(mode="after")
    def _check(self) -> EventContentIn:
        seen: dict[str, None] = {}
        for tag in self.tags:
            if tag.strip():
                seen.setdefault(tag.strip(), None)
        self.tags = list(seen)  # trimmed, blanks dropped, duplicates removed, order kept
        clash = sorted(CONTENT_RESERVED_KEYS & self.details.keys())
        if clash:
            raise ValueError(f"details can't set {', '.join(clash)} (managed elsewhere)")
        _check_keys(self.details)
        return self


class EventContent(EventContentIn):
    """What the admin editor loads: the editable fields plus how many reviews exist."""

    review_count: int = 0


class EventIn(BaseModel):
    """Create/update body. On update, existing ticket types left out of the list are deleted (only if unsold)."""

    venue_id: int
    title: str = Field(min_length=1, max_length=150)
    category: Literal["concert", "conference", "sports"]
    start_time: datetime
    end_time: datetime
    status: Literal["scheduled", "postponed", "cancelled", "completed"] = "scheduled"
    ticket_types: list[TicketTypeIn] = Field(default_factory=list)
    # MongoDB tags/details; None leaves the document's content untouched.
    content: EventContentIn | None = None

    @model_validator(mode="after")
    def _check(self) -> EventIn:
        if self.end_time <= self.start_time:
            raise ValueError("end_time must be after start_time")
        names = [t.name.strip().lower() for t in self.ticket_types]
        if len(names) != len(set(names)):
            raise ValueError("ticket type names must be unique within an event")
        return self


class EventSales(BaseModel):
    event_id: int
    title: str
    category: str
    start_time: datetime
    status: str
    orders: int
    tickets_sold: int
    capacity: int  # sum of quantity_total over the event's ticket types
    revenue: Decimal


class SalesReport(BaseModel):
    total_revenue: Decimal
    total_tickets_sold: int
    total_orders: int
    events: list[EventSales]  # highest revenue first


class InventoryRow(BaseModel):
    ticket_type_id: int
    event_id: int
    event_title: str
    event_status: str
    name: str
    price: Decimal
    quantity_total: int
    quantity_sold: int
    remaining: int
