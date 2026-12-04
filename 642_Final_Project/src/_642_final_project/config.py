"""Central configuration, read from environment variables.

Copy `.env.example` to `.env` (or set these in your shell) once the real
datastores are ready. Anything left blank stays "not configured" and the API
falls back to the in-memory repository.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# Project-root .env (next to pyproject.toml). Real environment variables win.
load_dotenv(Path(__file__).resolve().parents[2] / ".env", override=False)


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _supabase_base_url(url: str) -> str:
    """supabase-py wants the project URL; it appends /rest/v1 itself."""
    url = url.rstrip("/")
    return url.removesuffix("/rest/v1")


@dataclass(frozen=True)
class Settings:
    # Where the GUI finds the FastAPI backend.
    api_url: str = _env("API_URL", "http://127.0.0.1:8000")

    # PostgreSQL via Supabase (relational data: users, events, orders, ...)
    supabase_url: str = _supabase_base_url(_env("SUPABASE_URL"))
    supabase_key: str = _env("SUPABASE_KEY")

    # MongoDB (document data, e.g. event reviews / activity logs)
    mongo_uri: str = _env("MONGO_URI")
    mongo_db: str = _env("MONGO_DB")

    # Redis (caching, seat holds, rate limiting)
    redis_url: str = _env("REDIS_URL")

    # The dedicated ADMIN account (02_seed.sql): the GUI's ADMIN entry; it can't write reviews.
    admin_email: str = _env("ADMIN_EMAIL", "admin@tickets.com")

    @property
    def postgres_configured(self) -> bool:
        return bool(self.supabase_url and self.supabase_key)

    @property
    def mongo_configured(self) -> bool:
        return bool(self.mongo_uri)

    @property
    def redis_configured(self) -> bool:
        return bool(self.redis_url)


settings = Settings()
