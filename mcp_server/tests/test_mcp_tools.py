"""End-to-end tests for Twiggy MCP Server discovery, tools, and error handling over Streamable HTTP."""

import json
from typing import Any

import pytest

from tests.conftest import open_mcp_session

EXPECTED_TOOLS = {
    "search_restaurants",
    "get_restaurant_menu",
    "add_to_cart",
    "get_cart",
    "update_cart_item",
    "remove_cart_item",
    "place_order",
    "get_order_status",
    "get_user_orders",
}


def _parse_tool_payload(result: Any) -> dict[str, Any]:
    if result.structured_content is not None:
        return dict(result.structured_content)
    assert result.content, "Expected tool response content"
    return json.loads(result.content[0].text)


def _error_text(result: Any) -> str:
    return " ".join(
        getattr(block, "text", str(block)) for block in (result.content or [])
    )


@pytest.mark.anyio
async def test_mcp_initialization_and_tool_discovery(isolated_backend_app) -> None:
    async with open_mcp_session(isolated_backend_app) as session:
        assert session.initialize_result.server_info.name == "Twiggy Genie MCP Server"

        tools_result = await session.list_tools()
        discovered_names = {tool.name for tool in tools_result.tools}
        assert EXPECTED_TOOLS == discovered_names

        for tool in tools_result.tools:
            assert tool.description
            assert tool.input_schema["type"] == "object"


@pytest.mark.anyio
async def test_search_restaurants_and_get_menu(isolated_backend_app) -> None:
    async with open_mcp_session(isolated_backend_app) as session:
        all_res = await session.call_tool("search_restaurants", {})
        assert not all_res.is_error
        all_data = _parse_tool_payload(all_res)
        assert all_data["success"] is True
        assert all_data["count"] >= 5

        south_res = await session.call_tool(
            "search_restaurants",
            {"cuisine": "South Indian", "location": "Jayanagar"},
        )
        assert not south_res.is_error
        south_data = _parse_tool_payload(south_res)
        assert south_data["count"] == 1
        dosa = south_data["restaurants"][0]
        assert dosa["name"] == "Dosa Darbar"
        assert "rating" in dosa and "delivery_time" in dosa and "is_available" in dosa

        menu_res = await session.call_tool(
            "get_restaurant_menu",
            {"restaurant_id": dosa["restaurant_id"]},
        )
        assert not menu_res.is_error
        menu_data = _parse_tool_payload(menu_res)
        assert menu_data["restaurant"]["name"] == "Dosa Darbar"
        assert menu_data["menu_count"] >= 8
        first_item = menu_data["menu_items"][0]
        for key in ("menu_item_id", "name", "description", "category", "price", "is_vegetarian", "is_available"):
            assert key in first_item


@pytest.mark.anyio
async def test_mcp_food_search_relevance_and_no_unrelated_items(isolated_backend_app) -> None:
    async with open_mcp_session(isolated_backend_app) as session:
        noodle_res = await session.call_tool("search_restaurants", {"search": "fried noodles"})
        assert not noodle_res.is_error
        noodle_data = _parse_tool_payload(noodle_res)
        assert noodle_data["match_type"] == "food_items"
        noodle_names = [i["name"] for i in noodle_data["matching_items"]]
        assert "Veg Hakka Noodles" in noodle_names
        assert "Burnt Garlic Fried Rice" not in noodle_names

        rice_res = await session.call_tool("search_restaurants", {"search": "fried rice"})
        assert not rice_res.is_error
        rice_data = _parse_tool_payload(rice_res)
        assert [i["name"] for i in rice_data["matching_items"]] == ["Burnt Garlic Fried Rice"]

        none_res = await session.call_tool("search_restaurants", {"search": "sushi"})
        assert not none_res.is_error
        none_data = _parse_tool_payload(none_res)
        assert none_data["count"] == 0
        assert none_data["matching_items"] == []


@pytest.mark.anyio
async def test_full_cart_and_order_flow_via_mcp(isolated_backend_app) -> None:
    user_id = "mcp-user-1"
    async with open_mcp_session(isolated_backend_app) as session:
        # Discover Spice Route Kitchen
        rest_res = await session.call_tool("search_restaurants", {"search": "Spice Route"})
        spice = _parse_tool_payload(rest_res)["restaurants"][0]

        menu_res = await session.call_tool(
            "get_restaurant_menu",
            {"restaurant_id": spice["restaurant_id"]},
        )
        avail_items = [
            i for i in _parse_tool_payload(menu_res)["menu_items"] if i["is_available"]
        ]
        item_a, item_b = avail_items[0], avail_items[1]

        # Empty cart initially
        empty_cart_res = await session.call_tool("get_cart", {"user_id": user_id})
        assert not empty_cart_res.is_error
        assert _parse_tool_payload(empty_cart_res)["cart"]["items"] == []

        # Add items
        add_1 = await session.call_tool(
            "add_to_cart",
            {
                "user_id": user_id,
                "restaurant_id": spice["restaurant_id"],
                "menu_item_id": item_a["menu_item_id"],
                "quantity": 2,
            },
        )
        assert not add_1.is_error
        add_2 = await session.call_tool(
            "add_to_cart",
            {
                "user_id": user_id,
                "restaurant_id": spice["restaurant_id"],
                "menu_item_id": item_b["menu_item_id"],
                "quantity": 1,
            },
        )
        assert not add_2.is_error
        cart = _parse_tool_payload(add_2)["cart"]
        assert len(cart["items"]) == 2
        cart_item_b_id = cart["items"][1]["id"]

        # Update quantity
        upd = await session.call_tool(
            "update_cart_item",
            {"user_id": user_id, "cart_item_id": cart_item_b_id, "quantity": 3},
        )
        assert not upd.is_error
        upd_cart = _parse_tool_payload(upd)["cart"]
        assert upd_cart["total_amount"] == round(item_a["price"] * 2 + item_b["price"] * 3, 2)

        # Remove second item
        rem = await session.call_tool(
            "remove_cart_item",
            {"user_id": user_id, "cart_item_id": cart_item_b_id},
        )
        assert not rem.is_error
        rem_cart = _parse_tool_payload(rem)["cart"]
        assert len(rem_cart["items"]) == 1
        assert rem_cart["total_amount"] == round(item_a["price"] * 2, 2)

        # Place order
        order_res = await session.call_tool(
            "place_order",
            {
                "user_id": user_id,
                "delivery_address": "221B Indiranagar 100ft Road, Bengaluru",
            },
        )
        assert not order_res.is_error
        order = _parse_tool_payload(order_res)["order"]
        assert order["order_status"] == "PLACED"
        assert order["total_amount"] == round(item_a["price"] * 2, 2)

        # Cart cleared after order placement
        cart_after = _parse_tool_payload(
            await session.call_tool("get_cart", {"user_id": user_id})
        )["cart"]
        assert cart_after["items"] == []

        # Order status retrieval
        status_res = await session.call_tool(
            "get_order_status",
            {"order_id": order["id"], "user_id": user_id},
        )
        assert not status_res.is_error
        assert _parse_tool_payload(status_res)["order"]["id"] == order["id"]

        # Order history retrieval
        hist_res = await session.call_tool("get_user_orders", {"user_id": user_id})
        assert not hist_res.is_error
        hist = _parse_tool_payload(hist_res)
        assert hist["count"] == 1
        assert hist["orders"][0]["id"] == order["id"]


@pytest.mark.anyio
async def test_mcp_error_handling_invalid_unavailable_and_ownership(isolated_backend_app) -> None:
    async with open_mcp_session(isolated_backend_app) as session:
        # Invalid restaurant ID
        bad_rest = await session.call_tool("get_restaurant_menu", {"restaurant_id": 99999})
        assert bad_rest.is_error
        assert "not found" in _error_text(bad_rest).lower()

        # Unavailable restaurant & unavailable item
        all_restaurants = _parse_tool_payload(
            await session.call_tool("search_restaurants", {})
        )["restaurants"]
        closed_rest = next(r for r in all_restaurants if not r["is_available"])
        closed_menu = _parse_tool_payload(
            await session.call_tool("get_restaurant_menu", {"restaurant_id": closed_rest["restaurant_id"]})
        )["menu_items"]
        add_closed = await session.call_tool(
            "add_to_cart",
            {
                "user_id": "err-user",
                "restaurant_id": closed_rest["restaurant_id"],
                "menu_item_id": closed_menu[0]["menu_item_id"],
                "quantity": 1,
            },
        )
        assert add_closed.is_error
        assert "unavailable" in _error_text(add_closed).lower()

        spice = next(r for r in all_restaurants if r["name"] == "Spice Route Kitchen")
        spice_menu = _parse_tool_payload(
            await session.call_tool("get_restaurant_menu", {"restaurant_id": spice["restaurant_id"]})
        )["menu_items"]
        unavail_item = next(i for i in spice_menu if not i["is_available"])
        avail_item = next(i for i in spice_menu if i["is_available"])

        add_unavail_item = await session.call_tool(
            "add_to_cart",
            {
                "user_id": "err-user",
                "restaurant_id": spice["restaurant_id"],
                "menu_item_id": unavail_item["menu_item_id"],
                "quantity": 1,
            },
        )
        assert add_unavail_item.is_error
        assert "unavailable" in _error_text(add_unavail_item).lower()

        # Invalid quantity (<= 0)
        bad_qty = await session.call_tool(
            "add_to_cart",
            {
                "user_id": "err-user",
                "restaurant_id": spice["restaurant_id"],
                "menu_item_id": avail_item["menu_item_id"],
                "quantity": 0,
            },
        )
        assert bad_qty.is_error

        # Mismatched restaurant_id and menu_item_id
        dosa = next(r for r in all_restaurants if r["name"] == "Dosa Darbar")
        dosa_menu = _parse_tool_payload(
            await session.call_tool("get_restaurant_menu", {"restaurant_id": dosa["restaurant_id"]})
        )["menu_items"]
        mismatch = await session.call_tool(
            "add_to_cart",
            {
                "user_id": "err-user",
                "restaurant_id": spice["restaurant_id"],
                "menu_item_id": dosa_menu[0]["menu_item_id"],
                "quantity": 1,
            },
        )
        assert mismatch.is_error
        assert "does not belong" in _error_text(mismatch).lower()

        # Cross-restaurant cart conflict & cross-user cart/order ownership enforcement
        ok_add = await session.call_tool(
            "add_to_cart",
            {
                "user_id": "owner-mcp",
                "restaurant_id": spice["restaurant_id"],
                "menu_item_id": avail_item["menu_item_id"],
                "quantity": 1,
            },
        )
        assert not ok_add.is_error
        cart_item_id = _parse_tool_payload(ok_add)["cart"]["items"][0]["id"]

        mix_err = await session.call_tool(
            "add_to_cart",
            {
                "user_id": "owner-mcp",
                "restaurant_id": dosa["restaurant_id"],
                "menu_item_id": dosa_menu[0]["menu_item_id"],
                "quantity": 1,
            },
        )
        assert mix_err.is_error
        assert "another restaurant" in _error_text(mix_err).lower()

        cross_cart_upd = await session.call_tool(
            "update_cart_item",
            {"user_id": "intruder-mcp", "cart_item_id": cart_item_id, "quantity": 2},
        )
        assert cross_cart_upd.is_error
        assert "does not belong" in _error_text(cross_cart_upd).lower()

        cross_cart_del = await session.call_tool(
            "remove_cart_item",
            {"user_id": "intruder-mcp", "cart_item_id": cart_item_id},
        )
        assert cross_cart_del.is_error
        assert "does not belong" in _error_text(cross_cart_del).lower()

        placed = _parse_tool_payload(
            await session.call_tool(
                "place_order",
                {"user_id": "owner-mcp", "delivery_address": "88 Residency Road, Bengaluru"},
            )
        )["order"]

        cross_order = await session.call_tool(
            "get_order_status",
            {"order_id": placed["id"], "user_id": "intruder-mcp"},
        )
        assert cross_order.is_error
        assert "does not belong" in _error_text(cross_order).lower()
