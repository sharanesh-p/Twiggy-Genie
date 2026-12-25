"""Twiggy MCP Server exposing the 8 canonical authenticated ordering tools over Streamable HTTP."""

import json
import logging
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field
from starlette.requests import Request
from starlette.responses import JSONResponse

from src.backend_client import BackendClientError, TwiggyBackendClient
from src.config import get_mcp_settings

logger = logging.getLogger(__name__)

# Cap matching_items returned over Streamable HTTP so broad queries (e.g. "veg")
# stay safely below the MCP Python SDK's 1 MiB (1,048,576-byte) SSE event limit.
MAX_SEARCH_MATCHING_ITEMS = 50


def _require_non_empty(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ToolError(f"{field_name} must not be empty.")
    return cleaned


def _extract_bearer_token(ctx: Context) -> str:
    """Extract a request-scoped Authorization Bearer token via the official MCP SDK Context.

    Never reads global mutable state, never logs token values, and never accepts
    caller-supplied user IDs as proof of identity. The backend independently
    verifies the JWT signature, expiry, token type, and subject.
    """
    headers = ctx.headers
    if not headers:
        raise ToolError("Authentication required. Provide an Authorization: Bearer <token> header.")

    raw_auth = headers.get("authorization") or headers.get("Authorization")
    if not raw_auth or not isinstance(raw_auth, str):
        raise ToolError("Authentication required. Provide an Authorization: Bearer <token> header.")

    parts = raw_auth.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise ToolError("Invalid Authorization header. Expected format: Bearer <token>.")

    return parts[1].strip()


def _format_restaurant_summary(restaurant: dict[str, Any]) -> dict[str, Any]:
    return {
        "restaurant_id": restaurant["id"],
        "name": restaurant["name"],
        "description": restaurant["description"],
        "cuisine_type": restaurant["cuisine_type"],
        "city": restaurant.get("city"),
        "location": restaurant["location"],
        "rating": restaurant["rating"],
        "delivery_time": restaurant["delivery_time"],
        "is_open": restaurant.get("is_open", restaurant["is_available"]),
        "is_available": restaurant["is_available"],
        "image_url": restaurant.get("image_url"),
    }


def _format_menu_item(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "menu_item_id": item["id"],
        "name": item["name"],
        "description": item["description"],
        "category": item["category"],
        "price": item["price"],
        "veg_type": item.get("veg_type"),
        "is_vegetarian": item["is_vegetarian"],
        "jain_friendly": item.get("jain_friendly"),
        "spice_level": item.get("spice_level"),
        "allergens": item.get("allergens") or [],
        "allergens_verified": bool(item.get("allergens_verified", False)),
        "prep_minutes": item.get("prep_minutes"),
        "rating": item.get("rating"),
        "is_available": item["is_available"],
        "image_url": item.get("image_url"),
    }


def create_mcp_server(
    backend_client: TwiggyBackendClient | None = None,
) -> MCPServer:
    """Create and configure the Twiggy MCP Server with the 8 required competition tools."""
    settings = get_mcp_settings()
    client = backend_client or TwiggyBackendClient(
        base_url=settings.backend_base_url,
        timeout=settings.mcp_request_timeout,
    )

    server = MCPServer(
        name=settings.mcp_server_name,
        version=settings.mcp_server_version,
        instructions=(
            "Use these tools to search restaurants and dishes, browse menus, manage the "
            "authenticated user's cart, preview orders, place confirmed orders, track orders, "
            "and cancel eligible orders in Twiggy Genie. Authentication is carried via the "
            "request's Authorization Bearer token; never supply user_id arguments."
        ),
        log_level=settings.log_level,
    )

    @server.custom_route("/health", methods=["GET"])
    async def health_check(_request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "status": "ok",
                "service": settings.mcp_server_name,
                "version": settings.mcp_server_version,
                "transport": "streamable-http",
                "mcp_path": settings.mcp_path,
            }
        )

    @server.tool(
        name="search_restaurants",
        description=(
            "Search Twiggy Genie by dish/food item query (e.g. 'fried noodles', 'chicken momos', "
            "'vegetarian pizza') OR browse restaurants by cuisine/location/name using the "
            "authenticated user's profile restrictions. "
            "When searching for a food item, returns ONLY restaurants offering safe matching "
            "menu items sorted with available restaurants and in-stock items first."
        ),
    )
    async def search_restaurants(
        ctx: Context,
        search: Annotated[
            str | None,
            Field(
                default=None,
                description="Dish/food query (e.g. 'fried noodles', 'fried rice', 'vegetarian pizza') or restaurant name",
            ),
        ] = None,
        cuisine: Annotated[
            str | None,
            Field(default=None, description="Optional cuisine filter (e.g., North Indian, South Indian, Italian)"),
        ] = None,
        location: Annotated[
            str | None,
            Field(default=None, description="Optional neighborhood or city filter"),
        ] = None,
    ) -> dict[str, Any]:
        auth_token = _extract_bearer_token(ctx)
        cleaned_search = search.strip() if search else ""
        try:
            if cleaned_search:
                food_payload = await client.search_food_items(
                    query=cleaned_search,
                    cuisine=cuisine,
                    location=location,
                    auth_token=auth_token,
                )
                food_results = food_payload.get("results", [])
                if food_results:
                    total_item_count = len(food_results)
                    truncated = total_item_count > MAX_SEARCH_MATCHING_ITEMS
                    bounded_results = food_results[:MAX_SEARCH_MATCHING_ITEMS]

                    seen_rest_ids: set[int] = set()
                    matched_restaurants: list[dict[str, Any]] = []
                    matching_items: list[dict[str, Any]] = []

                    for entry in bounded_results:
                        rest = entry["restaurant"]
                        item = entry["item"]
                        if rest["id"] not in seen_rest_ids:
                            seen_rest_ids.add(rest["id"])
                            matched_restaurants.append(_format_restaurant_summary(rest))
                        matching_items.append(
                            {
                                "restaurant_id": rest["id"],
                                "restaurant_name": rest["name"],
                                "restaurant_is_open": rest.get("is_open", rest["is_available"]),
                                "restaurant_is_available": rest["is_available"],
                                "restaurant_rating": rest["rating"],
                                "restaurant_delivery_time": rest["delivery_time"],
                                "restaurant_location": rest["location"],
                                "restaurant_image_url": rest.get("image_url"),
                                **_format_menu_item(item),
                            }
                        )

                    payload: dict[str, Any] = {
                        "success": True,
                        "match_type": "food_items",
                        "query": cleaned_search,
                        "count": len(matched_restaurants),
                        "item_count": len(matching_items),
                        "total_item_count": total_item_count,
                        "truncated": truncated,
                        "restaurants": matched_restaurants,
                        "matching_items": matching_items,
                    }
                    if truncated:
                        payload["message"] = (
                            f"Showing top {len(matching_items)} of {total_item_count} matching dishes. "
                            "Results are truncated; narrow your search using location, cuisine, or a "
                            "more specific dish name to see additional safe matches."
                        )
                    return payload

                # No dish matched; check if query matches a restaurant name/cuisine directly
                restaurants = await client.search_restaurants(
                    search=cleaned_search,
                    cuisine=cuisine,
                    location=location,
                    auth_token=auth_token,
                )
                if not restaurants:
                    return {
                        "success": True,
                        "match_type": "none",
                        "query": cleaned_search,
                        "count": 0,
                        "item_count": 0,
                        "restaurants": [],
                        "matching_items": [],
                        "message": f"No matching menu items or restaurants were found for '{cleaned_search}'.",
                    }
                return {
                    "success": True,
                    "match_type": "restaurants",
                    "query": cleaned_search,
                    "count": len(restaurants),
                    "restaurants": [_format_restaurant_summary(r) for r in restaurants],
                    "matching_items": [],
                }

            restaurants = await client.search_restaurants(
                search=None,
                cuisine=cuisine,
                location=location,
                auth_token=auth_token,
            )
        except BackendClientError as exc:
            raise ToolError(exc.message) from exc

        return {
            "success": True,
            "match_type": "restaurants",
            "count": len(restaurants),
            "restaurants": [_format_restaurant_summary(r) for r in restaurants],
            "matching_items": [],
        }

    @server.tool(
        name="get_menu",
        description=(
            "Retrieve restaurant details and its safety-filtered menu (item IDs, names, descriptions, "
            "categories, prices, dietary type, Jain-friendly flag, allergens, and availability) "
            "for a given restaurant_id using the authenticated user's profile restrictions."
        ),
    )
    async def get_menu(
        ctx: Context,
        restaurant_id: Annotated[int, Field(gt=0, description="Unique restaurant ID")],
    ) -> dict[str, Any]:
        auth_token = _extract_bearer_token(ctx)
        try:
            restaurant = await client.get_restaurant(restaurant_id, auth_token=auth_token)
            menu_items = await client.get_restaurant_menu(restaurant_id, auth_token=auth_token)
        except BackendClientError as exc:
            raise ToolError(exc.message) from exc

        return {
            "success": True,
            "restaurant": _format_restaurant_summary(restaurant),
            "menu_count": len(menu_items),
            "menu_items": [_format_menu_item(item) for item in menu_items],
        }

    @server.tool(
        name="add_to_cart",
        description=(
            "Add a menu item from any open restaurant to the authenticated user's unified cart. "
            "Enforces restaurant/item ownership, availability, safety/allergies, and positive quantity (1-50)."
        ),
    )
    async def add_to_cart(
        menu_item_id: Annotated[int, Field(gt=0, description="Menu item ID to add")],
        quantity: Annotated[int, Field(gt=0, le=50, description="Quantity to add (must be between 1 and 50)")],
        ctx: Context,
        restaurant_id: Annotated[
            int | None,
            Field(default=None, gt=0, description="Optional restaurant ID to verify dish ownership"),
        ] = None,
    ) -> dict[str, Any]:
        token = _extract_bearer_token(ctx)
        try:
            if restaurant_id is not None:
                restaurant = await client.get_restaurant(restaurant_id, auth_token=token)
                if not restaurant.get("is_open", True) or not restaurant.get("is_available", False):
                    raise ToolError(
                        f"Restaurant '{restaurant.get('name', restaurant_id)}' is currently closed/unavailable."
                    )
                menu_items = restaurant.get("menu_items", [])
                if not any(item["id"] == menu_item_id for item in menu_items):
                    raise ToolError(
                        f"Menu item {menu_item_id} does not belong to restaurant {restaurant_id}."
                    )
            cart = await client.add_cart_item(
                menu_item_id=menu_item_id,
                quantity=quantity,
                restaurant_id=restaurant_id,
                auth_token=token,
            )
        except BackendClientError as exc:
            if (
                exc.status_code == 409
                and isinstance(exc.payload, dict)
                and exc.payload.get("code") == "allergy_acknowledgement_required"
                and exc.payload.get("requires_allergy_acknowledgement") is True
            ):
                # Forward token-free structured correlation metadata so orchestrator binds
                # strictly to the exact item/quantity/allergens without exposing aa_ tokens.
                raise ToolError(
                    json.dumps(
                        {
                            "error": exc.message,
                            "code": "allergy_acknowledgement_required",
                            "requires_allergy_acknowledgement": True,
                            "status_code": 409,
                            "menu_item_id": exc.payload.get("menu_item_id"),
                            "item_name": exc.payload.get("item_name"),
                            "quantity": exc.payload.get("quantity"),
                            "matched_allergens": exc.payload.get("matched_allergens") or [],
                            "purpose": exc.payload.get("purpose"),
                            "expires_at": exc.payload.get("expires_at"),
                        }
                    )
                ) from exc
            raise ToolError(exc.message) from exc

        return {
            "success": True,
            "message": "Item added to cart successfully.",
            "cart": cart,
        }

    @server.tool(
        name="view_cart",
        description="Retrieve the current shopping cart and backend-calculated total for the authenticated user.",
    )
    async def view_cart(ctx: Context) -> dict[str, Any]:
        token = _extract_bearer_token(ctx)
        try:
            cart = await client.get_cart(auth_token=token)
        except BackendClientError as exc:
            raise ToolError(exc.message) from exc

        return {
            "success": True,
            "cart": cart,
        }

    @server.tool(
        name="preview_order",
        description=(
            "Validate the authenticated user's live cart, estimate approximate delivery ETA, "
            "and generate a single-use expiring confirmation_id required before calling place_order."
        ),
    )
    async def preview_order(
        delivery_address: Annotated[
            str,
            Field(min_length=5, max_length=300, description="Full delivery address (at least 5 characters)"),
        ],
        ctx: Context,
        origin_lat: Annotated[
            float | None,
            Field(default=None, ge=-90, le=90, description="Optional customer latitude for ETA"),
        ] = None,
        origin_lng: Annotated[
            float | None,
            Field(default=None, ge=-180, le=180, description="Optional customer longitude for ETA"),
        ] = None,
    ) -> dict[str, Any]:
        token = _extract_bearer_token(ctx)
        cleaned_address = _require_non_empty(delivery_address, "delivery_address")
        if len(cleaned_address) < 5:
            raise ToolError("delivery_address must contain at least 5 non-whitespace characters.")
        try:
            preview = await client.preview_order(
                delivery_address=cleaned_address,
                auth_token=token,
                origin_lat=origin_lat,
                origin_lng=origin_lng,
            )
        except BackendClientError as exc:
            raise ToolError(exc.message) from exc

        return {
            "success": True,
            "preview": preview,
            "confirmation_id": preview.get("confirmation_id"),
        }

    @server.tool(
        name="place_order",
        description=(
            "Place an order from the authenticated user's active cart using a valid, single-use "
            "confirmation_id obtained from preview_order. Revalidates restaurant/item availability "
            "and DB pricing atomically, then clears the cart upon success."
        ),
    )
    async def place_order(
        confirmation_id: Annotated[
            str,
            Field(
                min_length=8,
                max_length=100,
                description="Single-use confirmation_id returned by preview_order",
            ),
        ],
        ctx: Context,
        delivery_address: Annotated[
            str | None,
            Field(
                default=None,
                max_length=300,
                description="Optional address verification (must match preview_order address if provided)",
            ),
        ] = None,
        high_value_confirmation_token: Annotated[
            str | None,
            Field(
                default=None,
                max_length=120,
                description="Additional explicit confirmation token required when order total exceeds ₹2,000",
            ),
        ] = None,
    ) -> dict[str, Any]:
        token = _extract_bearer_token(ctx)
        cleaned_confirmation_id = _require_non_empty(confirmation_id, "confirmation_id")
        cleaned_address = delivery_address.strip() if delivery_address else None
        if cleaned_address is not None and len(cleaned_address) < 5:
            raise ToolError("delivery_address must contain at least 5 non-whitespace characters.")
        cleaned_hv_token = (
            high_value_confirmation_token.strip()
            if high_value_confirmation_token and high_value_confirmation_token.strip()
            else None
        )
        try:
            order = await client.create_order(
                confirmation_id=cleaned_confirmation_id,
                auth_token=token,
                delivery_address=cleaned_address,
                high_value_confirmation_token=cleaned_hv_token,
            )
        except BackendClientError as exc:
            raise ToolError(exc.message) from exc

        return {
            "success": True,
            "message": "Order placed successfully.",
            "order": order,
        }

    @server.tool(
        name="track_order",
        description=(
            "Retrieve order details, current status, and status history for a specific order_id "
            "belonging to the authenticated user."
        ),
    )
    async def track_order(
        order_id: Annotated[int, Field(gt=0, description="Unique order ID")],
        ctx: Context,
    ) -> dict[str, Any]:
        token = _extract_bearer_token(ctx)
        try:
            order = await client.get_order(order_id=order_id, auth_token=token)
        except BackendClientError as exc:
            raise ToolError(exc.message) from exc

        return {
            "success": True,
            "order": order,
        }

    @server.tool(
        name="cancel_order",
        description=(
            "Cancel an eligible order belonging to the authenticated user "
            "(only permitted in PLACED or ACCEPTED status)."
        ),
    )
    async def cancel_order(
        order_id: Annotated[int, Field(gt=0, description="Unique order ID")],
        ctx: Context,
        note: Annotated[
            str | None,
            Field(default=None, max_length=255, description="Optional cancellation reason"),
        ] = None,
    ) -> dict[str, Any]:
        token = _extract_bearer_token(ctx)
        try:
            order = await client.cancel_order(
                order_id=order_id,
                auth_token=token,
                note=note,
            )
        except BackendClientError as exc:
            raise ToolError(exc.message) from exc

        return {
            "success": True,
            "message": f"Order #{order.get('id')} cancelled.",
            "order": order,
        }

    return server
