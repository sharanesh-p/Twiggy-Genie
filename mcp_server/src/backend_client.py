"""Async HTTP client communicating with the Twiggy Commerce Backend REST API."""

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)


class BackendClientError(Exception):
    """Clean, user-safe error raised when the Commerce Backend rejects or fails a request."""

    def __init__(
        self,
        message: str,
        status_code: int | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        self.message = message
        self.status_code = status_code
        self.payload = payload
        super().__init__(message)


class TwiggyBackendClient:
    """Thin REST client wrapping Twiggy Commerce Backend endpoints.

    Authentication tokens are strictly request-scoped and passed only via the
    Authorization header — never stored globally, logged, or placed in query/body.
    """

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
        auth_token: str | None = None,
    ) -> Any:
        headers: dict[str, str] = {}
        if auth_token:
            cleaned = auth_token.strip()
            if cleaned:
                headers["Authorization"] = f"Bearer {cleaned}"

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
                    headers=headers,
                )
        except httpx.TimeoutException as exc:
            logger.warning("Backend timeout for %s %s", method, path)
            raise BackendClientError(
                "Twiggy Commerce Backend request timed out. Please try again."
            ) from exc
        except httpx.RequestError as exc:
            logger.error("Backend connection failure for %s %s: %s", method, path, type(exc).__name__)
            raise BackendClientError(
                "Unable to reach Twiggy Commerce Backend. Ensure the backend service is running."
            ) from exc

        if 200 <= response.status_code < 300:
            try:
                return response.json()
            except ValueError as exc:
                logger.error("Malformed JSON response from %s %s", method, path)
                raise BackendClientError(
                    "Twiggy Commerce Backend returned an unexpected response format."
                ) from exc

        if 400 <= response.status_code < 500:
            detail, payload = self._extract_error_detail_and_payload(response)
            raise BackendClientError(
                detail,
                status_code=response.status_code,
                payload=payload,
            )

        logger.error("Backend server error %s for %s %s", response.status_code, method, path)
        raise BackendClientError(
            "Twiggy Commerce Backend encountered an internal error. Please try again later.",
            status_code=response.status_code,
        )

    @staticmethod
    def _extract_error_detail_and_payload(
        response: httpx.Response,
    ) -> tuple[str, dict[str, Any] | None]:
        try:
            payload = response.json()
        except ValueError:
            return f"Request rejected by commerce backend (HTTP {response.status_code}).", None

        if not isinstance(payload, dict):
            return f"Request rejected by commerce backend (HTTP {response.status_code}).", None

        detail = payload.get("detail")
        if isinstance(detail, str) and detail.strip():
            return detail.strip(), payload
        if isinstance(detail, list) and detail:
            first = detail[0]
            if isinstance(first, dict) and "msg" in first:
                loc = ".".join(str(part) for part in first.get("loc", []))
                msg = f"Validation error ({loc}): {first['msg']}" if loc else str(first["msg"])
                return msg, payload
        return f"Request rejected by commerce backend (HTTP {response.status_code}).", payload

    @classmethod
    def _extract_error_detail(cls, response: httpx.Response) -> str:
        detail, _payload = cls._extract_error_detail_and_payload(response)
        return detail

    # Discovery endpoints (optionally authenticated via request-scoped Bearer header)

    async def search_restaurants(
        self,
        *,
        search: str | None = None,
        cuisine: str | None = None,
        location: str | None = None,
        auth_token: str | None = None,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {}
        if search and search.strip():
            params["search"] = search.strip()
        if cuisine and cuisine.strip():
            params["cuisine"] = cuisine.strip()
        if location and location.strip():
            params["location"] = location.strip()
        return await self._request(
            "GET",
            "/api/restaurants",
            params=params,
            auth_token=auth_token,
        )

    async def search_food_items(
        self,
        *,
        query: str,
        cuisine: str | None = None,
        location: str | None = None,
        auth_token: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"query": query.strip()}
        if cuisine and cuisine.strip():
            params["cuisine"] = cuisine.strip()
        if location and location.strip():
            params["location"] = location.strip()
        return await self._request(
            "GET",
            "/api/restaurants/food-search",
            params=params,
            auth_token=auth_token,
        )

    async def get_restaurant(
        self,
        restaurant_id: int,
        *,
        auth_token: str | None = None,
    ) -> dict[str, Any]:
        return await self._request(
            "GET",
            f"/api/restaurants/{restaurant_id}",
            auth_token=auth_token,
        )

    async def get_restaurant_menu(
        self,
        restaurant_id: int,
        *,
        auth_token: str | None = None,
    ) -> list[dict[str, Any]]:
        return await self._request(
            "GET",
            f"/api/restaurants/{restaurant_id}/menu",
            auth_token=auth_token,
        )

    # Authenticated user-scoped commerce endpoints (JWT verified by backend)

    async def add_cart_item(
        self,
        *,
        menu_item_id: int,
        quantity: int,
        restaurant_id: int | None = None,
        auth_token: str,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "menu_item_id": menu_item_id,
            "quantity": quantity,
        }
        if restaurant_id is not None:
            body["restaurant_id"] = restaurant_id
        return await self._request(
            "POST",
            "/api/cart/items",
            json_body=body,
            auth_token=auth_token,
        )

    async def get_cart(self, *, auth_token: str) -> dict[str, Any]:
        return await self._request(
            "GET",
            "/api/cart/me",
            auth_token=auth_token,
        )

    async def preview_order(
        self,
        *,
        delivery_address: str,
        auth_token: str,
        origin_lat: float | None = None,
        origin_lng: float | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"delivery_address": delivery_address}
        if origin_lat is not None:
            body["origin_lat"] = origin_lat
        if origin_lng is not None:
            body["origin_lng"] = origin_lng
        return await self._request(
            "POST",
            "/api/orders/preview",
            json_body=body,
            auth_token=auth_token,
        )

    async def create_order(
        self,
        *,
        confirmation_id: str,
        auth_token: str,
        delivery_address: str | None = None,
        high_value_confirmation_token: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"confirmation_id": confirmation_id}
        if delivery_address and delivery_address.strip():
            body["delivery_address"] = delivery_address.strip()
        if high_value_confirmation_token and high_value_confirmation_token.strip():
            body["high_value_confirmation_token"] = high_value_confirmation_token.strip()
        return await self._request(
            "POST",
            "/api/orders",
            json_body=body,
            auth_token=auth_token,
        )

    async def get_order(
        self,
        *,
        order_id: int,
        auth_token: str,
    ) -> dict[str, Any]:
        return await self._request(
            "GET",
            f"/api/orders/{order_id}",
            auth_token=auth_token,
        )

    async def cancel_order(
        self,
        *,
        order_id: int,
        auth_token: str,
        note: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {}
        if note and note.strip():
            body["note"] = note.strip()
        return await self._request(
            "POST",
            f"/api/orders/{order_id}/cancel",
            json_body=body or None,
            auth_token=auth_token,
        )
