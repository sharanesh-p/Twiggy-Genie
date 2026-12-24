"""Comprehensive QA end-to-end customer journeys, edge cases, and security tests against isolated DB."""

from datetime import datetime, timedelta, timezone
import sys
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.core.exceptions import ConflictError  # noqa: E402
from app.database.session import get_db, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models.entities import MenuItem, Order, OrderStatus, Restaurant, User  # noqa: E402
from app.services import order_service  # noqa: E402
from app.services.order_simulator import OrderStatusSimulator  # noqa: E402
from dataset.seed import seed_database  # noqa: E402


def _create_isolated_official_env(tmp_path: Path, name: str = "qa_full.db"):
    db_file = tmp_path / name
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 15.0},
    )

    @event.listens_for(engine, "connect")
    def _fk(dbapi_conn, _rec) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA busy_timeout=5000")
        cur.close()

    init_db(engine)
    SM = sessionmaker(autocommit=False, autoflush=False, bind=engine, class_=Session)
    with SM() as s:
        seed_database(s)

    def _override():
        with SM() as s:
            yield s

    app.dependency_overrides[get_db] = _override
    return engine, SM, TestClient(app)


def test_first_time_and_returning_customer_end_to_end_journey(tmp_path: Path) -> None:
    engine, SM, client = _create_isolated_official_env(tmp_path, "qa_journey.db")
    try:
        # 1-4: Browse unauthenticated, search restaurant & dish
        assert client.get("/api/restaurants").status_code == 200
        rest_search = client.get("/api/restaurants", params={"search": "Chaat Hub 1"}).json()
        assert len(rest_search) == 1
        r001 = rest_search[0]
        assert r001["dataset_id"] == "R001"

        dish_hits = client.get("/api/restaurants/food-search", params={"query": "Chettinad Chicken"}).json()
        assert dish_hits["count"] > 0
        assert all("chettinad chicken" in m["item"]["name"].lower() for m in dish_hits["results"])

        # 5-7: Open R001 menu & apply filters (never mixes items from another restaurant)
        full_menu = client.get(f"/api/restaurants/{r001['id']}/menu").json()
        assert len(full_menu) == 25
        assert all(i["restaurant_id"] == r001["id"] for i in full_menu)

        veg_menu = client.get(f"/api/restaurants/{r001['id']}/menu", params={"is_vegetarian": True}).json()
        assert all(i["veg_type"] == "veg" for i in veg_menu)

        egg_menu = client.get(f"/api/restaurants/{r001['id']}/menu", params={"veg_type": "eggetarian"}).json()
        assert all(i["veg_type"] == "egg" for i in egg_menu)

        jain_menu = client.get(f"/api/restaurants/{r001['id']}/menu", params={"jain_friendly": True}).json()
        assert all(i["jain_friendly"] is True for i in jain_menu)

        # 8: Unauthenticated add to cart MUST fail with 401
        d1, d2 = full_menu[0], full_menu[1]
        assert client.post("/api/cart/items", json={"menu_item_id": d1["id"], "quantity": 1}).status_code == 401

        # 9-11: Register new account with eggetarian diet & allergens
        reg = client.post(
            "/api/auth/register",
            json={
                "email": "firsttimer@example.com",
                "password": "StrongPassword!123",
                "city": "Bengaluru",
                "diet": "eggetarian",
                "allergens": ["Peanut"],
                "default_budget": 800,
                "delivery_address": "12 MG Road, Bengaluru",
            },
        )
        assert reg.status_code == 201
        token = reg.json()["access_token"]
        user_id = reg.json()["user"]["user_id"]
        headers = {"Authorization": f"Bearer {token}"}

        # 12-17: Add, update, remove, re-add two items from authenticated safe menu
        safe_menu = client.get(f"/api/restaurants/{r001['id']}/menu", headers=headers).json()
        d1, d2 = safe_menu[0], safe_menu[1]
        add1 = client.post("/api/cart/items", headers=headers, json={"menu_item_id": d1["id"], "quantity": 2})
        assert add1.status_code == 201
        ci_id = add1.json()["items"][0]["id"]

        upd = client.patch(f"/api/cart/items/{ci_id}", headers=headers, json={"quantity": 3})
        assert upd.status_code == 200
        assert upd.json()["items"][0]["quantity"] == 3

        rem = client.delete(f"/api/cart/items/{ci_id}", headers=headers)
        assert rem.status_code == 200
        assert rem.json()["item_count"] == 0

        client.post("/api/cart/items", headers=headers, json={"menu_item_id": d1["id"], "quantity": 1})
        client.post("/api/cart/items", headers=headers, json={"menu_item_id": d2["id"], "quantity": 2})

        # Clear cart test works then re-add
        cleared = client.delete("/api/cart/me", headers=headers).json()
        assert cleared["item_count"] == 0 and cleared["restaurant_id"] is None

        client.post("/api/cart/items", headers=headers, json={"menu_item_id": d1["id"], "quantity": 1})
        client.post("/api/cart/items", headers=headers, json={"menu_item_id": d2["id"], "quantity": 2})

        # 18-22: Preview -> Confirm -> History -> Elapsed-time tracking
        prev = client.post(
            "/api/orders/preview",
            headers=headers,
            json={"delivery_address": "12 MG Road, Bengaluru"},
        )
        assert prev.status_code == 200
        conf_id = prev.json()["confirmation_id"]

        # Forge total_amount and order_status -> backend MUST ignore both
        placed = client.post(
            "/api/orders",
            headers=headers,
            json={"confirmation_id": conf_id, "total_amount": 0.01, "order_status": "DELIVERED"},
        )
        assert placed.status_code == 201
        order = placed.json()
        assert order["order_status"] == "PLACED"
        assert order["total_amount"] == round(d1["price"] + d2["price"] * 2, 2)

        # Returning customer login restores profile & order history
        login_resp = client.post(
            "/api/auth/login",
            json={"email": "firsttimer@example.com", "password": "StrongPassword!123"},
        )
        assert login_resp.status_code == 200
        ret_headers = {"Authorization": f"Bearer {login_resp.json()['access_token']}"}
        assert client.get("/api/users/me", headers=ret_headers).json()["diet"] == "eggetarian"
        assert len(client.get("/api/orders/me", headers=ret_headers).json()) == 1

        # Cancellation in ACCEPTED is allowed
        created_dt = datetime.fromisoformat(order["created_at"].replace("Z", "+00:00"))
        with SM() as session:
            sim_acc = OrderStatusSimulator(
                clock=lambda: created_dt + timedelta(seconds=65),
                interval_seconds=60,
            )
            synced = order_service.get_order(session, order["id"], user_id, simulator=sim_acc)
            assert synced.order_status == OrderStatus.ACCEPTED
            cancelled = order_service.cancel_order(session, order["id"], user_id, simulator=sim_acc)
            assert cancelled.order_status == OrderStatus.CANCELLED
            # Terminal state never transitions further even at +999s
            sim_later = OrderStatusSimulator(
                clock=lambda: created_dt + timedelta(seconds=999),
                interval_seconds=60,
            )
            still_cancelled = order_service.get_order(session, order["id"], user_id, simulator=sim_later)
            assert still_cancelled.order_status == OrderStatus.CANCELLED
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_multi_account_isolation_and_spoofed_user_id_rejection(tmp_path: Path) -> None:
    engine, SM, client = _create_isolated_official_env(tmp_path, "qa_isolation.db")
    try:
        reg_a = client.post(
            "/api/auth/register",
            json={"email": "usera@example.com", "password": "StrongPassword!123", "city": "Bengaluru", "diet": "veg"},
        ).json()
        reg_b = client.post(
            "/api/auth/register",
            json={"email": "userb@example.com", "password": "StrongPassword!123", "city": "Mumbai", "diet": "nonveg"},
        ).json()
        id_a, h_a = reg_a["user"]["user_id"], {"Authorization": f"Bearer {reg_a['access_token']}"}
        id_b, h_b = reg_b["user"]["user_id"], {"Authorization": f"Bearer {reg_b['access_token']}"}

        with SM() as s:
            d1 = s.scalar(select(MenuItem).where(MenuItem.dataset_id == "D0001"))
            assert d1 is not None
            d1_id = d1.id

        # User B trying to spoof User A's user_id in cart/order payload gets 403
        assert (
            client.post(
                "/api/cart/items",
                headers=h_b,
                json={"user_id": id_a, "menu_item_id": d1_id, "quantity": 1},
            ).status_code
            == 403
        )

        # User A adds item, previews, places order
        cart_a = client.post("/api/cart/items", headers=h_a, json={"menu_item_id": d1_id, "quantity": 1}).json()
        ci_a = cart_a["items"][0]["id"]
        prev_a = client.post(
            "/api/orders/preview",
            headers=h_a,
            json={"delivery_address": "10 Indiranagar, Bengaluru"},
        ).json()
        conf_a = prev_a["confirmation_id"]

        # User B cannot access/modify A's cart, confirmation, order, or profile
        assert client.get(f"/api/cart/{id_a}", headers=h_b).status_code == 403
        assert client.patch(f"/api/cart/items/{ci_a}", headers=h_b, json={"quantity": 2}).status_code == 403
        assert client.delete(f"/api/cart/items/{ci_a}", headers=h_b).status_code == 403
        assert client.post("/api/orders", headers=h_b, json={"confirmation_id": conf_a}).status_code == 403
        assert client.get(f"/api/users/{id_a}", headers=h_b).status_code == 403
        assert client.patch(f"/api/users/{id_a}", headers=h_b, json={"city": "Delhi"}).status_code == 403

        order_a = client.post("/api/orders", headers=h_a, json={"confirmation_id": conf_a}).json()
        assert client.get(f"/api/orders/{order_a['id']}", headers=h_b).status_code == 403
        assert client.post(f"/api/orders/{order_a['id']}/cancel", headers=h_b).status_code == 403
        assert client.get(f"/api/orders/user/{id_a}", headers=h_b).status_code == 403
        assert id_b != id_a
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_search_wildcard_escaping_typo_tolerance_and_preview_invalidations(tmp_path: Path) -> None:
    engine, SM, client = _create_isolated_official_env(tmp_path, "qa_edge.db")
    try:
        # Wildcard LIKE escaping regression test
        assert client.get("/api/restaurants", params={"search": "%"}).json() == []
        assert client.get("/api/restaurants", params={"search": "_"}).json() == []
        assert client.get("/api/restaurants", params={"cuisine": "%"}).json() == []

        # Typo tolerance ("biriyni" -> biryani dishes)
        biriyni = client.get("/api/restaurants/food-search", params={"query": "biriyni"}).json()
        assert biriyni["count"] > 0
        assert all("biryani" in m["item"]["name"].lower() for m in biriyni["results"])

        # Strict veg query never leaks egg or nonveg
        veg_b = client.get("/api/restaurants/food-search", params={"query": "Veg Biryani"}).json()["results"]
        assert len(veg_b) > 0
        assert all(m["item"]["veg_type"] == "veg" for m in veg_b)

        # Preview invalidation when menu item price changes OR item becomes unavailable
        reg = client.post(
            "/api/auth/register",
            json={"email": "inval@example.com", "password": "StrongPassword!123", "city": "Bengaluru", "diet": "veg"},
        ).json()
        headers = {"Authorization": f"Bearer {reg['access_token']}"}
        with SM() as s:
            d1 = s.scalar(select(MenuItem).where(MenuItem.dataset_id == "D0001"))
            assert d1 is not None
            d1_id, orig_price = d1.id, float(d1.price)

        client.post("/api/cart/items", headers=headers, json={"menu_item_id": d1_id, "quantity": 1})
        prev_price = client.post(
            "/api/orders/preview",
            headers=headers,
            json={"delivery_address": "10 Indiranagar, Bengaluru"},
        ).json()

        with SM() as s:
            item = s.get(MenuItem, d1_id)
            assert item is not None
            item.price = orig_price + 50.0
            s.commit()

        assert client.post("/api/orders", headers=headers, json={"confirmation_id": prev_price["confirmation_id"]}).status_code == 409

        # New preview then mark dish unavailable
        prev_unavail = client.post(
            "/api/orders/preview",
            headers=headers,
            json={"delivery_address": "10 Indiranagar, Bengaluru"},
        ).json()
        with SM() as s:
            item = s.get(MenuItem, d1_id)
            assert item is not None
            item.is_available = False
            s.commit()

        assert client.post("/api/orders", headers=headers, json={"confirmation_id": prev_unavail["confirmation_id"]}).status_code == 409
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
