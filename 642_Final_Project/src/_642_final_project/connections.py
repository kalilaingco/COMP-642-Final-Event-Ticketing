"""Live connectivity checks for each datastore.

Run directly:  uv run 642-check
Also used by the API's /health endpoint.
"""

from __future__ import annotations

from dataclasses import dataclass

from .config import settings

TIMEOUT_S = 5


@dataclass
class CheckResult:
    state: str  # "ok" | "error" | "not configured"
    detail: str = ""


def check_supabase() -> CheckResult:
    if not settings.postgres_configured:
        return CheckResult("not configured")
    try:
        from .db_timing import timed_supabase_client

        client = timed_supabase_client(settings.supabase_url, settings.supabase_key)
        # A cheap round-trip through PostgREST to a table from 01_schema.sql.
        resp = client.table("events").select("event_id", count="exact").limit(1).execute()
        return CheckResult("ok", f"events table reachable ({resp.count} rows visible)")
    except Exception as e:  # noqa: BLE001 - report any failure as a check result
        return CheckResult("error", f"{type(e).__name__}: {e}")


def check_mongo() -> CheckResult:
    if not settings.mongo_configured:
        return CheckResult("not configured")
    try:
        from pymongo import MongoClient

        from .db_timing import MONGO_LISTENERS

        with MongoClient(
            settings.mongo_uri, serverSelectionTimeoutMS=TIMEOUT_S * 1000, event_listeners=MONGO_LISTENERS
        ) as client:
            client.admin.command("ping")
            if not settings.mongo_db:
                return CheckResult("ok", "ping succeeded (MONGO_DB not set)")
            names = client[settings.mongo_db].list_collection_names()
            return CheckResult("ok", f"ping succeeded; db '{settings.mongo_db}' has {len(names)} collection(s)")
    except Exception as e:  # noqa: BLE001
        return CheckResult("error", f"{type(e).__name__}: {e}")


def check_redis() -> CheckResult:
    if not settings.redis_configured:
        return CheckResult("not configured")
    try:
        from .db_timing import TimedRedis

        client = TimedRedis.from_url(settings.redis_url, socket_timeout=TIMEOUT_S)
        client.ping()
        return CheckResult("ok", "ping succeeded")
    except Exception as e:  # noqa: BLE001
        return CheckResult("error", f"{type(e).__name__}: {e}")


def check_all() -> dict[str, CheckResult]:
    return {"postgres": check_supabase(), "mongo": check_mongo(), "redis": check_redis()}


def main() -> None:
    """Entry point for `642-check`."""
    labels = {"postgres": "PostgreSQL (Supabase)", "mongo": "MongoDB", "redis": "Redis"}
    failed = False
    for key, result in check_all().items():
        mark = {"ok": "OK  ", "error": "FAIL", "not configured": "--  "}[result.state]
        print(f"[{mark}] {labels[key]:<22} {result.detail or result.state}")
        failed |= result.state == "error"
    raise SystemExit(1 if failed else 0)
