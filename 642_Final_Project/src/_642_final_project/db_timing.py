"""Log, once per API request, how long its database work took.

    DB:       GET /events/2/details  ·  6 queries (postgres 2, mongo 1, redis 3)  ·  574.2 ms

The time runs from the moment the request's FIRST query is sent until its LAST
query has returned its results, across PostgreSQL, MongoDB and Redis. Requests
that never touch a database print nothing.

How it works:

* `request_window()` (wrapped around each request by the middleware in
  api/main.py) opens a timing window in a ContextVar. FastAPI copies the
  context into the worker thread that runs a sync endpoint, so every query
  made while handling that request lands in the same window.
* Each driver reports its queries' start/end times into the window:
    - PostgreSQL (Supabase/PostgREST): an httpx transport around the Supabase
      client (`timed_supabase_client`), timed until the whole body has arrived.
    - MongoDB: pymongo command monitoring (`MONGO_LISTENERS`); connection
      housekeeping such as the login handshake is ignored.
    - Redis: a `redis.Redis` subclass that times `execute_command` (`TimedRedis`).

Set LOG_DB_TIMING=0 in .env to turn it off.
"""

from __future__ import annotations

import logging
import os
import sys
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

import httpx
import redis
from pymongo import monitoring

from . import config  # noqa: F401 - loads .env so LOG_DB_TIMING is visible below

log = logging.getLogger("db.timing")
if not log.handlers:
    _handler = logging.StreamHandler(sys.stderr)
    _handler.setFormatter(logging.Formatter("DB:       %(message)s"))  # lines up with uvicorn's "INFO:     "
    log.addHandler(_handler)
    log.propagate = False
log.setLevel(logging.INFO if os.environ.get("LOG_DB_TIMING", "1").strip() != "0" else logging.WARNING)


# ---------- the per-request window ----------


@dataclass
class _Window:
    first_sent: float | None = None      # when the first query went out
    last_returned: float | None = None   # when the last query's results were in
    queries: Counter = field(default_factory=Counter)  # store -> number of queries


_window: ContextVar[_Window | None] = ContextVar("db_timing_window", default=None)


def _record(store: str, sent: float, returned: float) -> None:
    w = _window.get()
    if w is None:  # a query outside any request (e.g. `642-check`): nothing to add it to
        return
    w.first_sent = sent if w.first_sent is None else min(w.first_sent, sent)
    w.last_returned = returned if w.last_returned is None else max(w.last_returned, returned)
    w.queries[store] += 1


@contextmanager
def request_window(label: str) -> Iterator[None]:
    """Collect every query made inside this block, then log first-sent -> last-returned once."""
    w = _Window()
    token = _window.set(w)
    try:
        yield
    finally:
        _window.reset(token)
        if w.first_sent is not None:
            ms = (w.last_returned - w.first_sent) * 1000
            n = sum(w.queries.values())
            breakdown = ", ".join(f"{store} {count}" for store, count in w.queries.items())
            log.info("%s  ·  %d quer%s (%s)  ·  %.1f ms", label, n, "y" if n == 1 else "ies", breakdown, ms)


# ---------- PostgreSQL via Supabase (PostgREST over HTTP) ----------


class _TimingTransport(httpx.BaseTransport):
    def __init__(self, inner: httpx.BaseTransport) -> None:
        self._inner = inner

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        sent = time.perf_counter()
        response = self._inner.handle_request(request)
        response.read()  # results are "returned" once the whole body has arrived
        _record("postgres", sent, time.perf_counter())
        return response

    def close(self) -> None:
        self._inner.close()


def timed_supabase_client(url: str, key: str):
    """create_client() whose PostgREST requests are timed."""
    from supabase import ClientOptions, create_client

    http = httpx.Client(transport=_TimingTransport(httpx.HTTPTransport()), timeout=120)
    return create_client(url, key, options=ClientOptions(httpx_client=http))


# ---------- MongoDB ----------


class _MongoTimer(monitoring.CommandListener):
    # Connection housekeeping, not data retrieval.
    _SKIP = {"saslStart", "saslContinue", "authenticate", "getnonce", "hello", "ismaster", "isMaster", "endSessions"}

    def __init__(self) -> None:
        self._sent: dict[int, float] = {}  # request_id -> perf_counter when sent

    def started(self, event: monitoring.CommandStartedEvent) -> None:
        if event.command_name not in self._SKIP:
            self._sent[event.request_id] = time.perf_counter()

    def succeeded(self, event: monitoring.CommandSucceededEvent) -> None:
        self._finish(event.request_id)

    def failed(self, event: monitoring.CommandFailedEvent) -> None:
        self._finish(event.request_id)

    def _finish(self, request_id: int) -> None:
        sent = self._sent.pop(request_id, None)
        if sent is not None:
            _record("mongo", sent, time.perf_counter())


MONGO_LISTENERS = [_MongoTimer()]


# ---------- Redis ----------


class TimedRedis(redis.Redis):
    """redis.Redis whose commands are timed."""

    def execute_command(self, *args, **options):
        sent = time.perf_counter()
        try:
            return super().execute_command(*args, **options)
        finally:
            _record("redis", sent, time.perf_counter())
