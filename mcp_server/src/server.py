"""Twiggy MCP Server definition and tool registrations using official Python MCP SDK (v2)."""

import logging
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field
from starlette.requests import Request
from starlette.responses import JSONResponse

from src.backend_client import BackendClientError, TwiggyBackendClient
from src.config import get_mcp_settings

logger = logging.getLogger(__name__)


def _require_non_empty(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ToolError(f"{field_name} must not be empty.")
    return cleaned


def _format_restaurant_summary(restaurant: dict[str, Any]) -> dict[str, Any]:
    return {
        "restaurant_id": restaurant["id"],
        "name": restaurant["name"],
        "description": restaurant["description"],
        "cuisine_type": restaurant["cuisine_type"],
        "location": restaurant["location"],
        "rating": restaurant["rating"],
        "delivery_time": restaurant["delivery_time"],
        "is_available": restaurant["is_available"],
    }


def _format_menu_item(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "menu_item_id": item["id"],
        "name": item["name"],
        "description": item["description"],
        "category": item["category"],
        "price": item["price"],
        "is_vegetarian": item["is_vegetarian"],
        "is_available": item["is_available"],
    }


def create_mcp_server(
    backend_client: TwiggyBackendClient | None = None,
) -> MCPServer:
    """Create and configure the Twiggy MCP Server with all commerce tools."""
    settings = get_mcp_settings()
    client = backend_client or TwiggyBackendClient(
        base_url=settings.backend_base_url,
        timeout=settings.mcp_request_timeout,
    )

    server = MCPServer(
        name=settings.mcp_server_name,
        version=settings.mcp_server_version,
        instructions=(
            "Use these tools to search restaurants, browse menus, manage a user's food cart, "
            "place orders, and track order statuses in Twiggy Genie. Always pass user_id for "
            "cart and order operations."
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
            "'vegetarian pizza') OR browse restaurants by cuisine/location/name. "
            "When searching for a food item, returns ONLY restaurants offering relevant matching "
            "menu items sorted with available restaurants and in-stock items first."
        ),
    )
    async def search_restaurants(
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
        cleaned_search = search.strip() if search else ""
        try:
            if cleaned_search:
                food_payload = await client.search_food_items(
                    query=cleaned_search,
                    cuisine=cuisine,
                    location=location,
                )
                food_results = food_payload.get("results", [])
                if food_results:
                    seen_rest_ids: set[int] = set()
                    matched_restaurants: list[dict[str, Any]] = []
                    matching_items: list[dict[str, Any]] = []

                    for entry in food_results:
                        rest = entry["restaurant"]
                        item = entry["item"]
                        if rest["id"] not in seen_rest_ids:
                            seen_rest_ids.add(rest["id"])
                            matched_restaurants.append(_format_restaurant_summary(rest))
                        matching_items.append(
                            {
                                "restaurant_id": rest["id"],
                                "restaurant_name": rest["name"],
                                "restaurant_is_available": rest["is_available"],
                                "restaurant_rating": rest["rating"],
                                "restaurant_delivery_time": rest["delivery_time"],
                                "restaurant_location": rest["location"],
                                **_format_menu_item(item),
                            }
                        )

                    return {
                        "success": True,
                        "match_type": "food_items",
                        "query": cleaned_search,
                        "count": len(matched_restaurants),
                        "item_count": len(matching_items),
                        "restaurants": matched_restaurants,
                        "matching_items": matching_items,
                    }

                # No dish matched; check if query matches a restaurant name/cuisine directly
                restaurants = await client.search_restaurants(
                    search=cleaned_search,
                    cuisine=cuisine,
                    location=location,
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
        name="get_restaurant_menu",
        description=(
            "Retrieve restaurant details and its full menu (item IDs, names, descriptions, "
            "categories, prices, vegetarian status, and availability) for a given restaurant_id."
        ),
    )
    async def get_restaurant_menu(
        restaurant_id: Annotated[int, Field(gt=0, description="Unique restaurant ID")],
    ) -> dict[str, Any]:
        try:
            restaurant = await client.get_restaurant(restaurant_id)
            menu_items = await client.get_restaurant_menu(restaurant_id)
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
            "Add a menu item from a specific restaurant to a user's cart. "
            "Enforces restaurant/item availability, positive quantity, and single-restaurant carts."
        ),
    )
    async def add_to_cart(
        user_id: Annotated[str, Field(min_length=1, max_length=100, description="User or session identifier")],
        restaurant_id: Annotated[int, Field(gt=0, description="Restaurant ID that offers the menu item")],
        menu_item_id: Annotated[int, Field(gt=0, description="Menu item ID to add")],
        quantity: Annotated[int, Field(gt=0, le=50, description="Quantity to add (must be greater than 0)")],
    ) -> dict[str, Any]:
        cleaned_user_id = _require_non_empty(user_id, "user_id")
        try:
            restaurant = await client.get_restaurant(restaurant_id)
            if not restaurant.get("is_available", False):
                raise ToolError(
                    f"Restaurant '{restaurant.get('name', restaurant_id)}' is currently unavailable."
                )
            menu_items = restaurant.get("menu_items", [])
            if not any(item["id"] == menu_item_id for item in menu_items):
                raise ToolError(
                    f"Menu item {menu_item_id} does not belong to restaurant {restaurant_id}."
                )
            cart = await client.add_cart_item(
                user_id=cleaned_user_id,
                menu_item_id=menu_item_id,
                quantity=quantity,
            )
        except BackendClientError as exc:
            raise ToolError(exc.message) from exc

        return {
            "success": True,
            "message": "Item added to cart successfully.",
            "cart": cart,
        }

    @server.tool(
        name="get_cart",
        description="Retrieve the current shopping cart and backend-calculated total for a user.",
    )
    async def get_cart(
        user_id: Annotated[str, Field(min_length=1, max_length=100, description="User or session identifier")],
    ) -> dict[str, Any]:
        cleaned_user_id = _require_non_empty(user_id, "user_id")
        try:
            cart = await client.get_cart(cleaned_user_id)
        except BackendClientError as exc:
            raise ToolError(exc.message) from exc

        return {
            "success": True,
            "cart": cart,
        }

    @server.tool(
        name="update_cart_item",
        description=(
            "Update the quantity of an existing cart item for the requesting user. "
            "Enforces ownership and availability."
        ),
    )
    async def update_cart_item(
        user_id: Annotated[str, Field(min_length=1, max_length=100, description="User or session identifier")],
        cart_item_id: Annotated[int, Field(gt=0, description="Cart item ID to update")],
        quantity: Annotated[int, Field(gt=0, le=50, description="New quantity (must be greater than 0)")],
    ) -> dict[str, Any]:
        cleaned_user_id = _require_non_empty(user_id, "user_id")
        try:
            cart = await client.update_cart_item(
                user_id=cleaned_user_id,
                cart_item_id=cart_item_id,
                quantity=quantity,
            )
        except BackendClientError as exc:
            raise ToolError(exc.message) from exc

        return {
            "success": True,
            "message": "Cart item updated successfully.",
            "cart": cart,
        }

    @server.tool(
        name="remove_cart_item",
        description="Remove an item from the requesting user's cart.",
    )
    async def remove_cart_item(
        user_id: Annotated[str, Field(min_length=1, max_length=100, description="User or session identifier")],
        cart_item_id: Annotated[int, Field(gt=0, description="Cart item ID to remove")],
    ) -> dict[str, Any]:
        cleaned_user_id = _require_non_empty(user_id, "user_id")
        try:
            cart = await client.remove_cart_item(
                user_id=cleaned_user_id,
                cart_item_id=cart_item_id,
            )
        except BackendClientError as exc:
            raise ToolError(exc.message) from exc

        return {
            "success": True,
            "message": "Cart item removed successfully.",
            "cart": cart,
        }

    @server.tool(
        name="place_order",
        description=(
            "Place an order from the user's active cart to a delivery address. "
            "Preserves item/price snapshots and clears the cart upon success."
        ),
    )
    async def place_order(
        user_id: Annotated[str, Field(min_length=1, max_length=100, description="User or session identifier")],
        delivery_address: Annotated[
            str,
            Field(min_length=5, max_length=300, description="Full delivery address (at least 5 characters)"),
        ],
    ) -> dict[str, Any]:
        cleaned_user_id = _require_non_empty(user_id, "user_id")
        cleaned_address = _require_non_empty(delivery_address, "delivery_address")
        if len(cleaned_address) < 5:
            raise ToolError("delivery_address must contain at least 5 non-whitespace characters.")
        try:
            order = await client.create_order(
                user_id=cleaned_user_id,
                delivery_address=cleaned_address,
            )
        except BackendClientError as exc:
            raise ToolError(exc.message) from exc

        return {
            "success": True,
            "message": "Order placed successfully.",
            "order": order,
        }

    @server.tool(
        name="get_order_status",
        description=(
            "Retrieve order details and current status for a specific order_id "
            "belonging to the requesting user_id."
        ),
    )
    async def get_order_status(
        order_id: Annotated[int, Field(gt=0, description="Unique order ID")],
        user_id: Annotated[str, Field(min_length=1, max_length=100, description="Requesting user or session identifier")],
    ) -> dict[str, Any]:
        cleaned_user_id = _require_non_empty(user_id, "user_id")
        try:
            order = await client.get_order(order_id=order_id, user_id=cleaned_user_id)
        except BackendClientError as exc:
            raise ToolError(exc.message) from exc

        return {
            "success": True,
            "order": order,
        }

    @server.tool(
        name="get_user_orders",
        description="List all orders placed by the specified user_id, ordered newest first.",
    )
    async def get_user_orders(
        user_id: Annotated[str, Field(min_length=1, max_length=100, description="User or session identifier")],
    ) -> dict[str, Any]:
        cleaned_user_id = _require_non_empty(user_id, "user_id")
        try:
            orders = await client.list_user_orders(cleaned_user_id)
        except BackendClientError as exc:
            raise ToolError(exc.message) from exc

        return {
            "success": True,
            "count": len(orders),
            "orders": orders,
        }

    return server
