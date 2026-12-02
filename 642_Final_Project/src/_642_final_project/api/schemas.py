"""Pydantic models shared by the API. Field names mirror 01_schema.sql."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field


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


class Health(BaseModel):
    api: str = "ok"
    repository: str
    postgres: str
    mongo: str
    redis: str
