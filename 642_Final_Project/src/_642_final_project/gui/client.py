"""Thin HTTP client the GUI uses to talk to the FastAPI backend."""

from __future__ import annotations

from typing import Any

import httpx

from ..config import settings


class ApiError(Exception):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status  # HTTP status, or None if the API couldn't be reached


class ApiClient:
    def __init__(self, base_url: str = settings.api_url, timeout: float = 5.0) -> None:
        self._http = httpx.Client(base_url=base_url, timeout=timeout)

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            resp = self._http.request(method, path, **kwargs)
        except httpx.HTTPError as e:
            raise ApiError(f"Cannot reach API at {self._http.base_url}: {e}") from e
        if resp.is_error:
            try:
                detail = resp.json().get("detail", resp.text)
            except ValueError:
                detail = resp.text
            if isinstance(detail, list):  # FastAPI validation errors
                detail = "; ".join(d.get("msg", str(d)) for d in detail)
            raise ApiError(f"{resp.status_code}: {detail}", resp.status_code)
        return None if resp.status_code == 204 else resp.json()

    def health(self) -> dict:
        return self._request("GET", "/health")

    def set_cache(self, enabled: bool) -> dict:
        return self._request("PUT", "/cache", json={"enabled": enabled})

    def users(self) -> list[dict]:
        return self._request("GET", "/users")

    def events(self, category: str | None = None, venue: str | None = None) -> list[dict]:
        params = {k: v for k, v in (("category", category), ("venue", venue)) if v}
        return self._request("GET", "/events", params=params or None)

    def trending(self, limit: int = 10) -> list[dict]:
        return self._request("GET", "/events/trending", params={"limit": limit})

    def ticket_types(self, event_id: int) -> list[dict]:
        return self._request("GET", f"/events/{event_id}/ticket-types")

    def event_details(self, event_id: int) -> dict:
        return self._request("GET", f"/events/{event_id}/details")

    def review_eligibility(self, event_id: int, user_id: int) -> dict:
        return self._request("GET", f"/events/{event_id}/reviews/eligibility", params={"user_id": user_id})

    def add_review(self, event_id: int, user_id: int, rating: int, comment: str) -> dict:
        """Returns the event's updated details document."""
        body = {"user_id": user_id, "rating": rating, "comment": comment}
        return self._request("POST", f"/events/{event_id}/reviews", json=body)

    def create_order(self, user_id: int, ticket_type_id: int, quantity: int, method: str) -> dict:
        body = {
            "user_id": user_id,
            "items": [{"ticket_type_id": ticket_type_id, "quantity": quantity}],
            "payment_method": method,
        }
        return self._request("POST", "/orders", json=body)

    def orders(self, user_id: int) -> list[dict]:
        return self._request("GET", f"/users/{user_id}/orders")

    def venues(self) -> list[dict]:
        return self._request("GET", "/venues")

    # ---- admin (the API checks that user_id belongs to an admin) ----

    def _admin(self, method: str, path: str, user_id: int, **kwargs: Any) -> Any:
        return self._request(method, f"/admin{path}", headers={"X-User-Id": str(user_id)}, **kwargs)

    def admin_sales(self, user_id: int) -> dict:
        return self._admin("GET", "/sales", user_id)

    def admin_report(self, user_id: int, name: str, **params: Any) -> dict:
        """One of the 03_queries.sql reports: {"query", "sql", "rows"}. None-valued params are left out."""
        clean = {k: v for k, v in params.items() if v is not None}
        return self._admin("GET", f"/reports/{name}", user_id, params=clean or None)

    def admin_inventory(self, user_id: int) -> list[dict]:
        return self._admin("GET", "/inventory", user_id)

    def admin_create_event(self, user_id: int, body: dict) -> dict:
        return self._admin("POST", "/events", user_id, json=body)

    def admin_update_event(self, user_id: int, event_id: int, body: dict) -> dict:
        return self._admin("PUT", f"/events/{event_id}", user_id, json=body)

    def admin_event_content(self, user_id: int, event_id: int) -> dict:
        """{"tags": [...], "details": {...}, "review_count": n} from MongoDB."""
        return self._admin("GET", f"/events/{event_id}/content", user_id)

    def admin_delete_event(self, user_id: int, event_id: int) -> None:
        self._admin("DELETE", f"/events/{event_id}", user_id)

    def close(self) -> None:
        self._http.close()
