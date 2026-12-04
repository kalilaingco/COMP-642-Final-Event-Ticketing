# Event Ticketing — COMP 642 Final Project

Desktop GUI (CustomTkinter, light/dark mode) → FastAPI backend → datastores.

```
CTk GUI ──────HTTP──▶ FastAPI ──▶ Repository ──▶ PostgreSQL (Supabase)   users, events, orders
                                            ├──▶ MongoDB                 (planned: reviews / activity logs)
                                            └──▶ Redis                   event cache (60 s TTL), trending views
```

The GUI never talks to a database directly. Right now the API uses an
in-memory repository seeded from `../02_seed.sql`, so everything runs with no
database setup.

## Run

In two terminals from this folder:

```sh
uv run 642-api            # FastAPI on http://127.0.0.1:8000  (interactive docs at /docs)
uv run 642-final-project  # the GUI
```

## Layout

```
src/_642_final_project/
  config.py          env-var settings (see .env.example)
  api/main.py        FastAPI routes
  api/schemas.py     Pydantic models (mirror 01_schema.sql)
  api/repository.py  Repository protocol + InMemoryRepository
  api/seed.py        sample data from 02_seed.sql
  gui/client.py      httpx client for the API
  gui/app.py         CustomTkinter window (tables are ttk.Treeview styled to match)
```

## Reviews

Select an event you have tickets for and a **Write a review** button appears
under Reviews in the details panel (stars + comment). Reviews are stored in the
event's MongoDB document. Before the event starts a review is "pre-event",
afterwards "post-event"; writing again in the same phase edits your earlier
review. The ADMIN account can't review, and neither can users without tickets
(`GET /events/{id}/reviews/eligibility`, `POST /events/{id}/reviews`).

## Admin

The **ADMIN** entry at the top of the user menu acts as the first admin-role
user in `users`. With it selected, the "My Orders" tab becomes **Admin
Dashboard**: ticket sales per event, Revenue (per-event revenue with a
min/max filter, plus monthly revenue), ticket inventory (low / sold-out
flagged), Customers (sorted by tickets bought or total paid), and Manage
Events (create, edit, delete, including ticket types and the event's MongoDB
content: tags plus the category details, edited as JSON in the form's
"Details (MongoDB)" tab; reviews are left alone).

The queries from `../03_queries.sql` live in `api/queries.py`: each one's SQL
sits above the PostgREST code that runs it. They're used by Browse Events'
venue filter (Q1), the Customers view (Q6), and the Revenue view (Q7, Q8),
and all eight are at `/admin/reports/*`.

The API side is `api/admin.py` (`/admin/sales`, `/admin/inventory`,
`POST/PUT/DELETE /admin/events`). Every request needs an `X-User-Id` header
for an admin user. Writes go to PostgreSQL, then the event's MongoDB document
is synced, the Redis cache is cleared, and deleted events leave the trending
set. Events with sales can't be deleted (that would erase order history):
set their status to cancelled instead. Ticket types with sales can't be
removed or reduced below the number sold.

## Datastores

Copy `.env.example` → `.env` and fill in credentials, then check them with
`uv run 642-check`.

- **PostgreSQL (Supabase):** when `SUPABASE_URL`/`SUPABASE_KEY` are set the API
  uses `SupabaseRepository`; otherwise it falls back to in-memory sample data.
  Purchases call the `create_order()` Postgres function, so run
  `../05_create_order_function.sql` once in the Supabase SQL editor.
- **MongoDB:** the `event_content` collection (one document per event, linked by
  `eventId`) feeds `GET /events/{id}/details` and the GUI's Event Details window.
- **Redis:** read-through event cache (`api/cache.py`, 60 s TTL) for
  `GET /events`, `/events/{id}`, `/events/{id}/ticket-types` and
  `/events/{id}/details`. Each response has an `X-Cache` header: `HIT`, `MISS`,
  or `BYPASS` (Redis unset or down: data comes straight from Postgres/MongoDB).
  Placing an order clears the cached ticket-type lists so sold counts stay accurate.
  The GUI's switch beside the Redis status (or `PUT /cache {"enabled": false}`)
  turns caching off/on at runtime; either change clears the cache.
- **Trending (Redis sorted set `trending:events`, `api/trending.py`):** every
  event view (`GET /events/{id}` or `/events/{id}/details`, which the GUI calls
  when you select an event) does `ZINCRBY`. Each event's `viewed` field is its
  live count, and `GET /events/trending?limit=10` returns the most-viewed
  events in order (the GUI's **Trending Events** tab). Views are always
  counted: the Redis switch only turns the cache off, not trending.
