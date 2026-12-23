"""Async HTTP client communicating with the Twiggy Commerce Backend REST API."""

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)


class BackendClientError(Exception):
    """Clean, user-safe error raised when the Commerce Backend rejects or fails a request."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        self.message = message
        self.status_code = status_code
        super().__init__(message)


class TwiggyBackendClient:
    """Thin REST client wrapping Twiggy Commerce Backend endpoints."""

    def __init__(
        self,
        base_url: str,
        timeout: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._transport = transport

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        try:
            async with httpx.AsyncClient(
                base_url=self.base_url,
                timeout=self.timeout,
                transport=self._transport,
            ) as client:
                response = await client.request(
                    method=method,
                    url=path,
                    params=params,
                    json=json_body,
                )
        except httpx.RequestError as exc:
            logger.error("Backend connection failure for %s %s: %s", method, path, exc)
            raise BackendClientError(
                "Unable to reach Twiggy Commerce Backend. Ensure the backend service is running."
            ) from exc

        if 200 <= response.status_code < 300:
            return response.json()

        if 400 <= response.status_code < 500:
            detail = self._extract_error_detail(response)
            raise BackendClientError(detail, status_code=response.status_code)

        logger.error(
            "Backend server error %s for %s %s: %s",
            response.status_code,
            method,
            path,
            response.text,
        )
        raise BackendClientError(
            "Twiggy Commerce Backend encountered an internal error. Please try again later.",
            status_code=response.status_code,
        )

    @staticmethod
    def _extract_error_detail(response: httpx.Response) -> str:
        try:
            payload = response.json()
        except ValueError:
            return f"Request rejected by commerce backend (HTTP {response.status_code})."

        detail = payload.get("detail")
        if isinstance(detail, str) and detail.strip():
            return detail.strip()
        if isinstance(detail, list) and detail:
            first = detail[0]
            if isinstance(first, dict) and "msg" in first:
                loc = ".".join(str(part) for part in first.get("loc", []))
                return f"Validation error ({loc}): {first['msg']}" if loc else str(first["msg"])
        return f"Request rejected by commerce backend (HTTP {response.status_code})."

    async def search_restaurants(
        self,
        *,
        search: str | None = None,
        cuisine: str | None = None,
        location: str | None = None,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {}
        if search and search.strip():
            params["search"] = search.strip()
        if cuisine and cuisine.strip():
            params["cuisine"] = cuisine.strip()
        if location and location.strip():
            params["location"] = location.strip()
        return await self._request("GET", "/api/restaurants", params=params)

    async def search_food_items(
        self,
        *,
        query: str,
        cuisine: str | None = None,
        location: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"query": query.strip()}
        if cuisine and cuisine.strip():
            params["cuisine"] = cuisine.strip()
        if location and location.strip():
            params["location"] = location.strip()
        return await self._request("GET", "/api/restaurants/food-search", params=params)

    async def get_restaurant(self, restaurant_id: int) -> dict[str, Any]:
        return await self._request("GET", f"/api/restaurants/{restaurant_id}")

    async def get_restaurant_menu(self, restaurant_id: int) -> list[dict[str, Any]]:
        return await self._request("GET", f"/api/restaurants/{restaurant_id}/menu")

    async def add_cart_item(
        self,
        *,
        user_id: str,
        menu_item_id: int,
        quantity: int,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/api/cart/items",
            json_body={
                "user_id": user_id,
                "menu_item_id": menu_item_id,
                "quantity": quantity,
            },
        )

    async def get_cart(self, user_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/api/cart/{user_id}")

    async def update_cart_item(
        self,
        *,
        user_id: str,
        cart_item_id: int,
        quantity: int,
    ) -> dict[str, Any]:
        return await self._request(
            "PATCH",
            f"/api/cart/items/{cart_item_id}",
            json_body={"user_id": user_id, "quantity": quantity},
        )

    async def remove_cart_item(
        self,
        *,
        user_id: str,
        cart_item_id: int,
    ) -> dict[str, Any]:
        return await self._request(
            "DELETE",
            f"/api/cart/items/{cart_item_id}",
            params={"user_id": user_id},
        )

    async def create_order(
        self,
        *,
        user_id: str,
        delivery_address: str,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/api/orders",
            json_body={"user_id": user_id, "delivery_address": delivery_address},
        )

    async def get_order(
        self,
        *,
        order_id: int,
        user_id: str,
    ) -> dict[str, Any]:
        return await self._request(
            "GET",
            f"/api/orders/{order_id}",
            params={"user_id": user_id},
        )

    async def list_user_orders(self, user_id: str) -> list[dict[str, Any]]:
        return await self._request("GET", f"/api/orders/user/{user_id}")
