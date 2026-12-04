"""The eight queries from 03_queries.sql, translated to the Supabase PostgREST API.

Each query has its original SQL right above the function that runs it, with
the hard-coded values from 03_queries.sql turned into parameters (the
defaults are those original values).

How the SQL maps onto PostgREST:

* JOIN       -> an embedded resource with `!inner`, e.g. `venues!inner(name)`.
                `!inner` keeps INNER JOIN semantics: parent rows with no
                matching child are dropped (a plain embed would be a LEFT JOIN).
* WHERE      -> filters such as `.eq("user_id", 3)`; a filter on an embedded
                column (`.eq("venues.name", ...)`) needs that embed to be `!inner`.
* ORDER BY   -> `.order(...)` when the column is a plain column.
* SUM / GROUP BY / HAVING / computed columns / ORDER BY an aggregate / LIMIT
             -> done in Python, step by step. PostgREST can only aggregate
                when `db-aggregates-enabled` is turned on, and Supabase
                leaves it off by default.

Every function returns rows as dicts whose keys are the SQL's output column
names, so the result has the same shape as running the SQL itself.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from typing import Any

Row = dict[str, Any]


def _num(value: Any) -> Decimal:
    """PostgREST sends NUMERIC as a JSON number; go through str so it stays exact,
    and keep the columns' DECIMAL(10,2) scale (95 -> 95.00), as Postgres would print it."""
    return Decimal(str(value)).quantize(Decimal("0.01"))


# --------------------------------------------------------------------------
# Q1: all events at a particular venue
# --------------------------------------------------------------------------
Q1_SQL = """
SELECT e.event_id, e.title, e.category, e.start_time
FROM events e
JOIN venues v ON e.venue_id = v.venue_id
WHERE v.name = :venue_name
ORDER BY e.start_time;
"""


def q1_events_at_venue(db, venue_name: str = "Crypto.com Arena") -> list[Row]:
    rows = (
        db.table("events")
        .select("event_id, title, category, start_time, venues!inner(name)")  # FROM events JOIN venues
        .eq("venues.name", venue_name)                                         # WHERE v.name = :venue_name
        .order("start_time")                                                   # ORDER BY e.start_time
        .execute()
        .data
    )
    # SELECT e.event_id, e.title, e.category, e.start_time  (drop the join-only venues column)
    return [{k: r[k] for k in ("event_id", "title", "category", "start_time")} for r in rows]


# --------------------------------------------------------------------------
# Q2: all tickets purchased by a particular user
# --------------------------------------------------------------------------
Q2_SQL = """
SELECT o.order_id, o.order_date, e.title, t.name AS ticket_type, oi.quantity, oi.unit_price
FROM orders o
JOIN order_items oi ON o.order_id = oi.order_id
JOIN ticket_types t ON oi.ticket_type_id = t.ticket_type_id
JOIN events e ON t.event_id = e.event_id
WHERE o.user_id = :user_id
ORDER BY o.order_date;
"""


def q2_user_tickets(db, user_id: int = 3) -> list[Row]:
    orders = (
        db.table("orders")
        # FROM orders JOIN order_items JOIN ticket_types JOIN events
        .select("order_id, order_date, order_items!inner(quantity, unit_price, ticket_types!inner(name, events!inner(title)))")
        .eq("user_id", user_id)  # WHERE o.user_id = :user_id
        .order("order_date")     # ORDER BY o.order_date
        .execute()
        .data
    )
    # The joins give one output row per order item (PostgREST nests them, so flatten).
    return [
        {
            "order_id": o["order_id"],
            "order_date": o["order_date"],
            "title": oi["ticket_types"]["events"]["title"],
            "ticket_type": oi["ticket_types"]["name"],  # t.name AS ticket_type
            "quantity": oi["quantity"],
            "unit_price": _num(oi["unit_price"]),
        }
        for o in orders
        for oi in o["order_items"]
    ]


# --------------------------------------------------------------------------
# Q3: total tickets sold for each event
# Q5: total revenue for each event
# Q7: events with sales over a threshold (03), here with an optional maximum too
# --------------------------------------------------------------------------
Q3_SQL = """
SELECT e.event_id, e.title, SUM(oi.quantity) AS tickets_sold
FROM events e
JOIN ticket_types t ON e.event_id = t.event_id
JOIN order_items oi ON t.ticket_type_id = oi.ticket_type_id
GROUP BY e.event_id, e.title
ORDER BY tickets_sold DESC;
"""

Q5_SQL = """
SELECT e.event_id, e.title, SUM(oi.quantity * oi.unit_price) AS revenue
FROM events e
JOIN ticket_types t ON e.event_id = t.event_id
JOIN order_items oi ON t.ticket_type_id = oi.ticket_type_id
GROUP BY e.event_id, e.title
ORDER BY revenue DESC;
"""

Q7_SQL = """
SELECT e.event_id, e.title, SUM(oi.quantity * oi.unit_price) AS revenue
FROM events e
JOIN ticket_types t ON e.event_id = t.event_id
JOIN order_items oi ON t.ticket_type_id = oi.ticket_type_id
GROUP BY e.event_id, e.title
HAVING SUM(oi.quantity * oi.unit_price) >= :min_revenue   -- 03 used > 3000; each bound is optional
   AND SUM(oi.quantity * oi.unit_price) <= :max_revenue
ORDER BY revenue DESC;
"""


def _event_sales_lines(db) -> list[Row]:
    """events JOIN ticket_types JOIN order_items: one row per order item, with its event.

    Starting from order_items with `!inner` embeds gives exactly the inner-join
    rows; events with no sales never appear, as in the SQL.
    """
    return (
        db.table("order_items")
        .select("quantity, unit_price, ticket_types!inner(event_id, events!inner(event_id, title))")
        .execute()
        .data
    )


def _group_by_event(lines: list[Row], measure) -> dict[tuple[int, str], Decimal | int]:
    """GROUP BY e.event_id, e.title with SUM(measure(row))."""
    totals: dict[tuple[int, str], Any] = defaultdict(int)
    for line in lines:
        event = line["ticket_types"]["events"]
        totals[(event["event_id"], event["title"])] += measure(line)
    return totals


def q3_tickets_sold_per_event(db) -> list[Row]:
    totals = _group_by_event(_event_sales_lines(db), lambda l: l["quantity"])  # SUM(oi.quantity)
    rows = [{"event_id": eid, "title": title, "tickets_sold": n} for (eid, title), n in totals.items()]
    return sorted(rows, key=lambda r: r["tickets_sold"], reverse=True)  # ORDER BY tickets_sold DESC


def q5_revenue_per_event(db) -> list[Row]:
    totals = _group_by_event(
        _event_sales_lines(db), lambda l: l["quantity"] * _num(l["unit_price"])  # SUM(oi.quantity * oi.unit_price)
    )
    rows = [{"event_id": eid, "title": title, "revenue": rev} for (eid, title), rev in totals.items()]
    return sorted(rows, key=lambda r: r["revenue"], reverse=True)  # ORDER BY revenue DESC


def q7_events_by_revenue(
    db, min_revenue: Decimal | None = None, max_revenue: Decimal | None = None
) -> list[Row]:
    """Inclusive bounds, so a filter of 3900-3900 finds an event that made exactly $3,900."""
    # Same GROUP BY / SUM as Q5 (already ORDER BY revenue DESC), then the HAVING clause:
    return [
        r
        for r in q5_revenue_per_event(db)
        if (min_revenue is None or r["revenue"] >= min_revenue)   # >= :min_revenue
        and (max_revenue is None or r["revenue"] <= max_revenue)  # <= :max_revenue
    ]


# --------------------------------------------------------------------------
# Q4: remaining ticket inventory for an event
# --------------------------------------------------------------------------
Q4_SQL = """
SELECT name, quantity_total, quantity_sold, quantity_total - quantity_sold AS remaining
FROM ticket_types
WHERE event_id = :event_id;
"""


def q4_event_inventory(db, event_id: int = 6) -> list[Row]:
    rows = (
        db.table("ticket_types")
        .select("name, quantity_total, quantity_sold")  # SELECT name, quantity_total, quantity_sold
        .eq("event_id", event_id)                       # WHERE event_id = :event_id
        .execute()
        .data
    )
    # quantity_total - quantity_sold AS remaining (PostgREST can't compute columns)
    return [{**r, "remaining": r["quantity_total"] - r["quantity_sold"]} for r in rows]


# --------------------------------------------------------------------------
# Q6: customers who bought the most tickets
#
# Extends 03's Q6 for the Admin Dashboard's Customers view: adds total_paid,
# lets the caller pick the sort column, and makes LIMIT optional (None = every
# customer). With sort_by="total_tickets" and limit=5 it is exactly 03's Q6.
# --------------------------------------------------------------------------
Q6_SQL = """
SELECT u.user_id, u.full_name,
       SUM(oi.quantity) AS total_tickets,
       SUM(oi.quantity * oi.unit_price) AS total_paid
FROM users u
JOIN orders o ON u.user_id = o.user_id
JOIN order_items oi ON o.order_id = oi.order_id
GROUP BY u.user_id, u.full_name
ORDER BY :sort_by DESC   -- total_tickets (03's Q6) or total_paid
LIMIT :limit;            -- optional
"""

Q6_SORTS = ("total_tickets", "total_paid")


def q6_top_customers(db, limit: int | None = 5, sort_by: str = "total_tickets") -> list[Row]:
    if sort_by not in Q6_SORTS:
        raise ValueError(f"sort_by must be one of {Q6_SORTS}")
    lines = (
        db.table("order_items")
        # FROM users JOIN orders JOIN order_items (starting from order_items keeps the inner-join rows)
        .select("quantity, unit_price, orders!inner(user_id, users!inner(user_id, full_name))")
        .execute()
        .data
    )
    tickets: dict[tuple[int, str], int] = defaultdict(int)
    paid: dict[tuple[int, str], Decimal] = defaultdict(Decimal)
    for line in lines:  # GROUP BY u.user_id, u.full_name
        user = line["orders"]["users"]
        key = (user["user_id"], user["full_name"])
        tickets[key] += line["quantity"]                            # SUM(oi.quantity)
        paid[key] += line["quantity"] * _num(line["unit_price"])    # SUM(oi.quantity * oi.unit_price)
    rows = [
        {"user_id": uid, "full_name": name, "total_tickets": tickets[(uid, name)], "total_paid": paid[(uid, name)]}
        for (uid, name) in tickets
    ]
    rows.sort(key=lambda r: r[sort_by], reverse=True)  # ORDER BY :sort_by DESC
    return rows if limit is None else rows[:limit]     # LIMIT :limit


# --------------------------------------------------------------------------
# Q8: monthly ticket revenue
# --------------------------------------------------------------------------
Q8_SQL = """
SELECT DATE_TRUNC('month', payment_date) AS month, SUM(amount) AS revenue
FROM payments
WHERE status = 'succeeded'
GROUP BY month
ORDER BY month;
"""


def q8_monthly_revenue(db) -> list[Row]:
    payments = (
        db.table("payments")
        .select("payment_date, amount")  # FROM payments
        .eq("status", "succeeded")       # WHERE status = 'succeeded'
        .execute()
        .data
    )
    totals: dict[datetime, Decimal] = defaultdict(Decimal)
    for p in payments:
        # DATE_TRUNC('month', payment_date): first instant of that month
        month = datetime.fromisoformat(p["payment_date"]).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        totals[month] += _num(p["amount"])  # GROUP BY month ... SUM(amount)
    return [{"month": m, "revenue": totals[m]} for m in sorted(totals)]  # ORDER BY month
