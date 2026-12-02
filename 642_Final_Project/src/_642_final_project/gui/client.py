"""Thin HTTP client the GUI uses to talk to the FastAPI backend."""

from __future__ import annotations

from typing import Any

import httpx

from ..config import settings


class ApiError(Exception):
    pass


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
            raise ApiError(f"{resp.status_code}: {detail}")
        return resp.json()

    def health(self) -> dict:
        return self._request("GET", "/health")

    def users(self) -> list[dict]:
        return self._request("GET", "/users")

    def events(self, category: str | None = None) -> list[dict]:
        params = {"category": category} if category else None
        return self._request("GET", "/events", params=params)

    def ticket_types(self, event_id: int) -> list[dict]:
        return self._request("GET", f"/events/{event_id}/ticket-types")

    def event_details(self, event_id: int) -> dict:
        return self._request("GET", f"/events/{event_id}/details")

    def create_order(self, user_id: int, ticket_type_id: int, quantity: int, method: str) -> dict:
        body = {
            "user_id": user_id,
            "items": [{"ticket_type_id": ticket_type_id, "quantity": quantity}],
            "payment_method": method,
        }
        return self._request("POST", "/orders", json=body)

    def orders(self, user_id: int) -> list[dict]:
        return self._request("GET", f"/users/{user_id}/orders")

    def close(self) -> None:
        self._http.close()
