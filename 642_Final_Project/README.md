# Event Ticketing — COMP 642 Final Project

Desktop GUI (CustomTkinter, light/dark mode) → FastAPI backend → datastores.

```
CTk GUI ──────HTTP──▶ FastAPI ──▶ Repository ──▶ PostgreSQL (Supabase)   users, events, orders
                                            ├──▶ MongoDB                 (planned: reviews / activity logs)
                                            └──▶ Redis                   (planned: caching / seat holds)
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

## Datastores

Copy `.env.example` → `.env` and fill in credentials, then check them with
`uv run 642-check`.

- **PostgreSQL (Supabase):** when `SUPABASE_URL`/`SUPABASE_KEY` are set the API
  uses `SupabaseRepository`; otherwise it falls back to in-memory sample data.
  Purchases call the `create_order()` Postgres function, so run
  `../05_create_order_function.sql` once in the Supabase SQL editor.
- **MongoDB:** the `event_content` collection (one document per event, linked by
  `eventId`) feeds `GET /events/{id}/details` and the GUI's Event Details window.
- **Redis:** connection is checked by `/health`; not used for data yet.
