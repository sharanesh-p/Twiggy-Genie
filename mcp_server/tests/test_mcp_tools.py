"""Comprehensive M3 tests for the 8 canonical Twiggy MCP tools over Streamable HTTP."""

import asyncio
from datetime import datetime, timedelta, timezone
import json
from typing import Any

import httpx
import jwt
import pytest

from app.core.config import get_settings
from tests.conftest import issue_eval_token, open_mcp_session

EXPECTED_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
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
async def test_mcp_initialization_and_exact_eight_tool_discovery(isolated_backend_app) -> None:
    async with open_mcp_session(isolated_backend_app) as session:
        assert session.initialize_result.server_info.name == "Twiggy Genie MCP Server"

        tools_result = await session.list_tools()
        discovered_names = {tool.name for tool in tools_result.tools}
        assert discovered_names == EXPECTED_TOOLS

        for tool in tools_result.tools:
            assert tool.description and len(tool.description) > 15
            assert tool.input_schema["type"] == "object"
            props = tool.input_schema.get("properties", {})
            for forbidden_arg in ("user_id", "diet", "allergens", "exclude_allergens"):
                assert (
                    forbidden_arg not in props
                ), f"Tool '{tool.name}' must not expose '{forbidden_arg}' override in schema"


@pytest.mark.anyio
async def test_search_restaurants_and_get_menu_authenticated_discovery(isolated_backend_app) -> None:
    token = await issue_eval_token(isolated_backend_app, diet="nonveg", city="Bengaluru", budget=800)
    async with open_mcp_session(isolated_backend_app, auth_token=token) as session:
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

        menu_res = await session.call_tool("get_menu", {"restaurant_id": dosa["restaurant_id"]})
        assert not menu_res.is_error
        menu_data = _parse_tool_payload(menu_res)
        assert menu_data["restaurant"]["name"] == "Dosa Darbar"
        assert menu_data["menu_count"] >= 8
        first_item = menu_data["menu_items"][0]
        for key in (
            "menu_item_id",
            "name",
            "description",
            "category",
            "price",
            "is_vegetarian",
            "allergens",
            "is_available",
        ):
            assert key in first_item

        bad_rest = await session.call_tool("get_menu", {"restaurant_id": 99999})
        assert bad_rest.is_error
        assert "not found" in _error_text(bad_rest).lower()


@pytest.mark.anyio
async def test_mcp_food_search_relevance_and_no_unrelated_items(isolated_backend_app) -> None:
    token = await issue_eval_token(isolated_backend_app, diet="nonveg", city="Bengaluru", budget=800)
    async with open_mcp_session(isolated_backend_app, auth_token=token) as session:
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
async def test_eval_token_full_mcp_flow_preview_place_track_and_cancel(isolated_backend_app) -> None:
    token = await issue_eval_token(isolated_backend_app, diet="eggetarian", city="Bengaluru", budget=800)

    async with open_mcp_session(isolated_backend_app, auth_token=token) as session:
        # 1. Search restaurant & menu
        rest_res = await session.call_tool("search_restaurants", {"search": "Spice Route"})
        spice = _parse_tool_payload(rest_res)["restaurants"][0]
        menu_res = await session.call_tool("get_menu", {"restaurant_id": spice["restaurant_id"]})
        avail_items = [i for i in _parse_tool_payload(menu_res)["menu_items"] if i["is_available"]]
        item_a, item_b = avail_items[0], avail_items[1]

        # 2. Empty cart
        empty_cart = _parse_tool_payload(await session.call_tool("view_cart", {}))["cart"]
        assert empty_cart["items"] == []

        # 3. Preview on empty cart fails
        empty_preview = await session.call_tool(
            "preview_order",
            {"delivery_address": "221B Indiranagar 100ft Road, Bengaluru"},
        )
        assert empty_preview.is_error
        assert "empty" in _error_text(empty_preview).lower()

        # 4. Add items & view cart
        add_1 = await session.call_tool(
            "add_to_cart",
            {
                "restaurant_id": spice["restaurant_id"],
                "menu_item_id": item_a["menu_item_id"],
                "quantity": 2,
            },
        )
        assert not add_1.is_error
        add_2 = await session.call_tool(
            "add_to_cart",
            {
                "restaurant_id": spice["restaurant_id"],
                "menu_item_id": item_b["menu_item_id"],
                "quantity": 1,
            },
        )
        assert not add_2.is_error
        cart = _parse_tool_payload(await session.call_tool("view_cart", {}))["cart"]
        assert cart["item_count"] == 3
        expected_total = round(item_a["price"] * 2 + item_b["price"] * 1, 2)
        assert cart["total_amount"] == expected_total

        # 5. Invented confirmation_id is rejected
        fake_place = await session.call_tool(
            "place_order",
            {"confirmation_id": "conf_invented_by_llm_999"},
        )
        assert fake_place.is_error
        assert "invalid" in _error_text(fake_place).lower()

        # 6. Real preview_order generates backend confirmation_id
        prev_res = await session.call_tool(
            "preview_order",
            {"delivery_address": "221B Indiranagar 100ft Road, Bengaluru"},
        )
        assert not prev_res.is_error
        prev_data = _parse_tool_payload(prev_res)
        conf_id = prev_data["confirmation_id"]
        assert conf_id and prev_data["preview"]["total_amount"] == expected_total

        # 7. Place order using real confirmation_id
        place_res = await session.call_tool(
            "place_order",
            {
                "confirmation_id": conf_id,
                "delivery_address": "221B Indiranagar 100ft Road, Bengaluru",
            },
        )
        assert not place_res.is_error
        order = _parse_tool_payload(place_res)["order"]
        assert order["order_status"] == "PLACED"
        assert order["total_amount"] == expected_total

        # 8. Reusing the same confirmation_id is rejected (no duplicate order)
        dup_res = await session.call_tool("place_order", {"confirmation_id": conf_id})
        assert dup_res.is_error
        assert "already been used" in _error_text(dup_res).lower()

        # 9. Cart cleared after placement
        cart_after = _parse_tool_payload(await session.call_tool("view_cart", {}))["cart"]
        assert cart_after["items"] == []

        # 10. Track order returns full status and history
        track_res = await session.call_tool("track_order", {"order_id": order["id"]})
        assert not track_res.is_error
        tracked = _parse_tool_payload(track_res)["order"]
        assert tracked["id"] == order["id"]
        assert tracked["order_status"] == "PLACED"
        assert len(tracked["status_history"]) >= 1

        # 11. Cancel eligible order succeeds
        cancel_res = await session.call_tool(
            "cancel_order",
            {"order_id": order["id"], "note": "Changed my mind"},
        )
        assert not cancel_res.is_error
        cancelled = _parse_tool_payload(cancel_res)["order"]
        assert cancelled["order_status"] == "CANCELLED"

        # 12. Cancelling an already-cancelled order is rejected
        cancel_again = await session.call_tool("cancel_order", {"order_id": order["id"]})
        assert cancel_again.is_error


@pytest.mark.anyio
async def test_mcp_auth_errors_missing_malformed_invalid_and_expired_tokens(isolated_backend_app) -> None:
    # Missing Authorization header — all 8 canonical tools including search_restaurants and get_menu require auth
    async with open_mcp_session(isolated_backend_app) as session:
        for tool_name, args in (
            ("search_restaurants", {}),
            ("search_restaurants", {"search": "dosa"}),
            ("get_menu", {"restaurant_id": 1}),
            ("view_cart", {}),
            ("add_to_cart", {"menu_item_id": 1, "quantity": 1}),
            ("preview_order", {"delivery_address": "12 MG Road, Bengaluru"}),
            ("place_order", {"confirmation_id": "conf_dummy_12345"}),
            ("track_order", {"order_id": 1}),
            ("cancel_order", {"order_id": 1}),
        ):
            res = await session.call_tool(tool_name, args)
            assert res.is_error, f"Expected auth failure for {tool_name}"
            assert "authentication" in _error_text(res).lower()

    # Malformed Authorization header
    async with open_mcp_session(
        isolated_backend_app,
        authorization_header="Basic dXNlcjpwYXNz",
    ) as session:
        for tool_name, args in (
            ("search_restaurants", {}),
            ("get_menu", {"restaurant_id": 1}),
            ("view_cart", {}),
        ):
            res = await session.call_tool(tool_name, args)
            assert res.is_error
            assert "bearer" in _error_text(res).lower()

    # Invalid JWT signature
    async with open_mcp_session(isolated_backend_app, auth_token="not.a.valid.jwt") as session:
        for tool_name, args in (
            ("search_restaurants", {}),
            ("get_menu", {"restaurant_id": 1}),
            ("view_cart", {}),
        ):
            res = await session.call_tool(tool_name, args)
            assert res.is_error

    # Expired JWT token
    from app.services.auth_service import create_access_token

    expired = create_access_token(
        "usr_expired",
        expires_delta=timedelta(minutes=-10),
    )
    async with open_mcp_session(isolated_backend_app, auth_token=expired) as session:
        for tool_name, args in (
            ("search_restaurants", {}),
            ("get_menu", {"restaurant_id": 1}),
            ("view_cart", {}),
        ):
            res = await session.call_tool(tool_name, args)
            assert res.is_error
            assert "expired" in _error_text(res).lower()


@pytest.mark.anyio
async def test_mcp_cross_user_ownership_changed_cart_and_concurrent_isolation(isolated_backend_app) -> None:
    token_a = await issue_eval_token(isolated_backend_app, diet="veg", city="Bengaluru")
    token_b = await issue_eval_token(isolated_backend_app, diet="nonveg", city="Chennai")

    async with open_mcp_session(isolated_backend_app, auth_token=token_a) as session_a:
        all_restaurants = _parse_tool_payload(
            await session_a.call_tool("search_restaurants", {})
        )["restaurants"]
        closed_rest = next(r for r in all_restaurants if not r["is_available"])
        closed_menu = _parse_tool_payload(
            await session_a.call_tool("get_menu", {"restaurant_id": closed_rest["restaurant_id"]})
        )["menu_items"]

        # Closed restaurant rejected
        add_closed = await session_a.call_tool(
            "add_to_cart",
            {
                "restaurant_id": closed_rest["restaurant_id"],
                "menu_item_id": closed_menu[0]["menu_item_id"],
                "quantity": 1,
            },
        )
        assert add_closed.is_error
        assert "unavailable" in _error_text(add_closed).lower()

        spice = next(r for r in all_restaurants if r["name"] == "Spice Route Kitchen")
        spice_menu = _parse_tool_payload(
            await session_a.call_tool("get_menu", {"restaurant_id": spice["restaurant_id"]})
        )["menu_items"]
        unavail_item = next(i for i in spice_menu if not i["is_available"])
        avail_item = next(i for i in spice_menu if i["is_available"])

        # Unavailable dish rejected
        add_unavail = await session_a.call_tool(
            "add_to_cart",
            {"menu_item_id": unavail_item["menu_item_id"], "quantity": 1},
        )
        assert add_unavail.is_error
        assert "unavailable" in _error_text(add_unavail).lower()

        # Invalid quantity (<= 0) rejected
        bad_qty = await session_a.call_tool(
            "add_to_cart",
            {"menu_item_id": avail_item["menu_item_id"], "quantity": 0},
        )
        assert bad_qty.is_error

        # Mismatched restaurant_id and menu_item_id rejected
        dosa = next(r for r in all_restaurants if r["name"] == "Dosa Darbar")
        dosa_menu = _parse_tool_payload(
            await session_a.call_tool("get_menu", {"restaurant_id": dosa["restaurant_id"]})
        )["menu_items"]
        mismatch = await session_a.call_tool(
            "add_to_cart",
            {
                "restaurant_id": spice["restaurant_id"],
                "menu_item_id": dosa_menu[0]["menu_item_id"],
                "quantity": 1,
            },
        )
        assert mismatch.is_error
        assert "does not belong" in _error_text(mismatch).lower()

        # User A adds item, previews, then mutates cart -> old confirmation_id rejected
        ok_add = await session_a.call_tool(
            "add_to_cart",
            {
                "restaurant_id": spice["restaurant_id"],
                "menu_item_id": avail_item["menu_item_id"],
                "quantity": 1,
            },
        )
        assert not ok_add.is_error

        # Multi-restaurant addition succeeds in the unified cart without clearing existing items
        ok_mix = await session_a.call_tool(
            "add_to_cart",
            {
                "restaurant_id": dosa["restaurant_id"],
                "menu_item_id": dosa_menu[0]["menu_item_id"],
                "quantity": 1,
            },
        )
        assert not ok_mix.is_error
        mix_cart = _parse_tool_payload(ok_mix)["cart"]
        assert mix_cart["is_multi_restaurant"] is True
        assert mix_cart["restaurant_count"] == 2
        assert len(mix_cart["restaurant_groups"]) == 2

        # Mismatched restaurant_id ownership claim still rejected
        bad_owner = await session_a.call_tool(
            "add_to_cart",
            {
                "restaurant_id": spice["restaurant_id"],
                "menu_item_id": dosa_menu[0]["menu_item_id"],
                "quantity": 1,
            },
        )
        assert bad_owner.is_error

        stale_preview = _parse_tool_payload(
            await session_a.call_tool(
                "preview_order",
                {"delivery_address": "88 Residency Road, Bengaluru"},
            )
        )["confirmation_id"]

        # Modify cart after preview -> invalidates stale_preview
        await session_a.call_tool(
            "add_to_cart",
            {"menu_item_id": avail_item["menu_item_id"], "quantity": 1},
        )
        stale_place = await session_a.call_tool("place_order", {"confirmation_id": stale_preview})
        assert stale_place.is_error
        assert "changed" in _error_text(stale_place).lower()

        # Fresh preview succeeds and places User A's order
        fresh_preview = _parse_tool_payload(
            await session_a.call_tool(
                "preview_order",
                {"delivery_address": "88 Residency Road, Bengaluru"},
            )
        )["confirmation_id"]
        order_a = _parse_tool_payload(
            await session_a.call_tool("place_order", {"confirmation_id": fresh_preview})
        )["order"]

        # User B tries to use User A's order ID / preview / cart concurrently
        async with open_mcp_session(isolated_backend_app, auth_token=token_b) as session_b:
            cart_b = _parse_tool_payload(await session_b.call_tool("view_cart", {}))["cart"]
            assert cart_b["items"] == []

            cross_track = await session_b.call_tool("track_order", {"order_id": order_a["id"]})
            assert cross_track.is_error
            assert "does not belong" in _error_text(cross_track).lower()

            cross_cancel = await session_b.call_tool("cancel_order", {"order_id": order_a["id"]})
            assert cross_cancel.is_error
            assert "does not belong" in _error_text(cross_cancel).lower()

            # Cross-user preview reuse rejected
            await session_b.call_tool(
                "add_to_cart",
                {"menu_item_id": dosa_menu[0]["menu_item_id"], "quantity": 1},
            )
            cross_place = await session_b.call_tool("place_order", {"confirmation_id": fresh_preview})
            assert cross_place.is_error

    # Verify concurrent requests with separate tokens never leak tokens across sessions
    async def _add_and_read(tok: str, item_id: int) -> dict[str, Any]:
        async with open_mcp_session(isolated_backend_app, auth_token=tok) as sess:
            await sess.call_tool("add_to_cart", {"menu_item_id": item_id, "quantity": 1})
            return _parse_tool_payload(await sess.call_tool("view_cart", {}))["cart"]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=isolated_backend_app),
        base_url="http://test-backend",
    ) as client:
        dosa_id = (await client.get("/api/restaurants", params={"search": "Dosa Darbar"})).json()[0]["id"]
        dosa_item_id = next(
            i["id"] for i in (await client.get(f"/api/restaurants/{dosa_id}/menu")).json() if i["is_available"]
        )
        spice_id = (await client.get("/api/restaurants", params={"search": "Spice Route"})).json()[0]["id"]
        spice_item_id = next(
            i["id"] for i in (await client.get(f"/api/restaurants/{spice_id}/menu")).json() if i["is_available"]
        )

    tok_c = await issue_eval_token(isolated_backend_app, diet="veg")
    tok_d = await issue_eval_token(isolated_backend_app, diet="nonveg")
    cart_c, cart_d = await asyncio.gather(
        _add_and_read(tok_c, dosa_item_id),
        _add_and_read(tok_d, spice_item_id),
    )
    assert cart_c["user_id"] != cart_d["user_id"]
    assert cart_c["restaurant_id"] == dosa_id
    assert cart_d["restaurant_id"] == spice_id


@pytest.mark.anyio
async def test_mcp_discovery_enforces_stored_profile_and_concurrent_safety_isolation(
    tmp_path,
) -> None:
    """Tests 35-45: MCP search/menu enforce stored diet, allergens, unsupported coverage, and concurrent isolation."""
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import Session, sessionmaker

    from app.database.session import Base, get_db
    from app.main import app as backend_app
    from app.models.entities import Restaurant
    from dataset.seed import seed_database

    db_file = tmp_path / "test_mcp_m5_official.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _rec) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(bind=engine)
    SM = sessionmaker(autocommit=False, autoflush=False, bind=engine, class_=Session)
    with SM() as session:
        seed_database(session)
        r001 = session.query(Restaurant).filter_by(dataset_id="R001").one()
        r001_id = r001.id
        r001_name = r001.name

    def _override():
        with SM() as sess:
            yield sess

    backend_app.dependency_overrides[get_db] = _override
    try:
        tok_jain = await issue_eval_token(backend_app, diet="jain", city="Bengaluru")
        tok_nonveg = await issue_eval_token(backend_app, diet="nonveg", city="Bengaluru")
        tok_peanut = await issue_eval_token(backend_app, diet="veg", allergens=["peanut"], city="Bengaluru")
        tok_egg_allergy = await issue_eval_token(
            backend_app, diet="eggetarian", allergens=["egg"], city="Bengaluru"
        )
        tok_sesame = await issue_eval_token(backend_app, diet="veg", allergens=["sesame"], city="Bengaluru")

        async def _call_search(tok: str, args: dict[str, Any]) -> dict[str, Any]:
            async with open_mcp_session(backend_app, auth_token=tok) as sess:
                res = await sess.call_tool("search_restaurants", args)
                assert not res.is_error, _error_text(res)
                return _parse_tool_payload(res)

        async def _call_menu(tok: str, rest_id: int) -> dict[str, Any]:
            async with open_mcp_session(backend_app, auth_token=tok) as sess:
                res = await sess.call_tool("get_menu", {"restaurant_id": rest_id})
                assert not res.is_error, _error_text(res)
                return _parse_tool_payload(res)

        # Concurrent MCP discovery + menu calls across 5 isolated safety profiles
        (
            jain_menu,
            nonveg_menu,
            peanut_menu,
            peanut_search,
            egg_allergy_search,
            nonveg_egg_search,
            sesame_browse,
            sesame_fallback,
            sesame_menu,
        ) = await asyncio.gather(
            _call_menu(tok_jain, r001_id),
            _call_menu(tok_nonveg, r001_id),
            _call_menu(tok_peanut, r001_id),
            _call_search(tok_peanut, {"search": "chikki"}),
            _call_search(tok_egg_allergy, {"search": "egg biryani"}),
            _call_search(tok_nonveg, {"search": "egg biryani"}),
            _call_search(tok_sesame, {}),
            _call_search(tok_sesame, {"search": r001_name}),
            _call_menu(tok_sesame, r001_id),
        )

        # Different diets get strictly distinct safe menus matching stored profiles
        assert jain_menu["menu_count"] == len(jain_menu["menu_items"])
        assert 0 < jain_menu["menu_count"] < nonveg_menu["menu_count"] == 25
        assert all(
            i["veg_type"] == "veg" and i["jain_friendly"] is True
            for i in jain_menu["menu_items"]
        )

        # Peanut allergy excludes peanut items in both get_menu and food search
        assert all("peanut" not in i["allergens"] for i in peanut_menu["menu_items"])
        assert all("peanut" not in i["allergens"] for i in peanut_search["matching_items"])

        # Egg allergy overrides eggetarian in search_restaurants (Egg Biryani excluded, unlike nonveg)
        assert any(i["veg_type"] == "egg" for i in nonveg_egg_search["matching_items"])
        assert all(
            i["veg_type"] != "egg"
            and "egg" not in i["allergens"]
            and "egg biryani" not in i["name"].lower()
            for i in egg_allergy_search["matching_items"]
        )

        # Unsupported allergen receives 0 results across empty browse, name fallback, and get_menu
        assert sesame_browse["count"] == 0
        assert sesame_browse["restaurants"] == []
        assert sesame_fallback["count"] == 0
        assert sesame_fallback["restaurants"] == []
        assert sesame_menu["menu_count"] == 0
        assert sesame_menu["menu_items"] == []

        # M5.3: MCP add_to_cart preflight forwards auth_token AND direct menu_item_id submission is rejected when unsafe
        from app.models.entities import MenuItem

        with SM() as s:
            r001_items = s.query(MenuItem).filter_by(restaurant_id=r001_id).all()
            nonveg_or_egg = next(i for i in r001_items if i.veg_type in {"egg", "nonveg"})
            safe_jain_dish = next(i for i in r001_items if i.veg_type == "veg" and i.jain_friendly)
            peanut_dish = next(i for i in r001_items if "peanut" in (i.allergens or []))

        async with open_mcp_session(backend_app, auth_token=tok_jain) as sess_j:
            # Preflight with restaurant_id forwards Jain user's Bearer token (blocks unsafe dish)
            preflight_err = await sess_j.call_tool(
                "add_to_cart",
                {"restaurant_id": r001_id, "menu_item_id": nonveg_or_egg.id, "quantity": 1},
            )
            assert preflight_err.is_error

            # Omitting restaurant_id skips MCP preflight, yet backend still rejects unsafe dish!
            direct_err = await sess_j.call_tool(
                "add_to_cart",
                {"menu_item_id": nonveg_or_egg.id, "quantity": 1},
            )
            assert direct_err.is_error

            # Compatible safe dish succeeds cleanly
            ok_add = await sess_j.call_tool(
                "add_to_cart",
                {"restaurant_id": r001_id, "menu_item_id": safe_jain_dish.id, "quantity": 1},
            )
            assert not ok_add.is_error
            assert _parse_tool_payload(ok_add)["cart"]["item_count"] == 1

        async with open_mcp_session(backend_app, auth_token=tok_peanut) as sess_p:
            # Peanut-allergic user cannot bypass via direct menu_item_id
            peanut_err = await sess_p.call_tool(
                "add_to_cart",
                {"menu_item_id": peanut_dish.id, "quantity": 1},
            )
            assert peanut_err.is_error
    finally:
        backend_app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.anyio
async def test_mcp_broad_veg_search_is_bounded_below_1mib_and_preserves_safety(tmp_path) -> None:
    """Broad 'veg' search over Streamable HTTP stays well below 1 MiB, caps at 50 items, and preserves safety."""
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import Session, sessionmaker

    from app.database.session import Base, get_db
    from app.main import app as backend_app
    from dataset.seed import seed_database

    db_file = tmp_path / "broad_veg_mcp.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _enable_fks(dbapi_conn, _rec) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(bind=engine)
    SM = sessionmaker(autocommit=False, autoflush=False, bind=engine, class_=Session)
    with SM() as seed_s:
        seed_database(seed_s)

    def _override_get_db():
        with SM() as s:
            yield s

    backend_app.dependency_overrides[get_db] = _override_get_db
    try:
        tok = await issue_eval_token(
            backend_app,
            diet="veg",
            allergens=["peanut"],
            city="Delhi",
            budget=350,
        )
        async with open_mcp_session(backend_app, auth_token=tok) as session:
            tools_res = await session.list_tools()
            assert len(tools_res.tools) == 8

            raw_res = await session.call_tool("search_restaurants", {"search": "veg"})
            assert not raw_res.is_error

            raw_text = "\n".join(
                getattr(b, "text", "") for b in (raw_res.content or []) if getattr(b, "text", None)
            )
            payload_bytes = len(raw_text.encode("utf-8"))
            assert payload_bytes < 1_048_576
            assert payload_bytes < 250_000

            data = _parse_tool_payload(raw_res)
            assert data["success"] is True
            assert data["match_type"] == "food_items"
            assert data["item_count"] == 50
            assert len(data["matching_items"]) == 50
            assert data["total_item_count"] > 50
            assert data["truncated"] is True
            assert "location" in data["message"].lower()
            assert "cuisine" in data["message"].lower()

            # Restaurant references match returned items cleanly
            rest_ids = {r["restaurant_id"] for r in data["restaurants"]}
            assert len(rest_ids) == data["count"]
            for item in data["matching_items"]:
                assert item["restaurant_id"] in rest_ids
                # Stored safety filtering applied before truncation
                assert item["veg_type"] == "veg"
                assert item["is_vegetarian"] is True
                assert "peanut" not in (item["allergens"] or [])
                assert item["allergens_verified"] is True

            # Ranking preserved: open & available items never follow closed/unavailable items
            saw_unavailable = False
            for item in data["matching_items"]:
                is_active = bool(item["restaurant_is_open"]) and bool(item["restaurant_is_available"])
                if not is_active:
                    saw_unavailable = True
                elif saw_unavailable:
                    pytest.fail("Ranking violated: active restaurant appeared after closed/unavailable one.")

            # Narrow search is not truncated and keeps exact counts
            narrow_res = await session.call_tool(
                "search_restaurants",
                {"search": "Dal Makhani", "location": "Bengaluru"},
            )
            assert not narrow_res.is_error
            narrow = _parse_tool_payload(narrow_res)
            assert narrow["match_type"] == "food_items"
            assert narrow["truncated"] is False
            assert narrow["total_item_count"] == narrow["item_count"] <= 50
    finally:
        backend_app.dependency_overrides.clear()
        engine.dispose()
