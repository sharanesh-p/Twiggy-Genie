"""Comprehensive M2 tests: independent open/available filters, ETA, tracking sync, concurrency, address binding, and migrations."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import sys
import threading
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event, func, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.core.exceptions import ConflictError, ValidationDomainError  # noqa: E402
from app.database.migrations import (  # noqa: E402
    MIGRATION_VERSION_005,
    MIGRATION_VERSION_006,
    apply_migrations,
)
from app.database.session import get_db, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models.entities import CartItem, MenuItem, Order, OrderPreview, OrderStatus, Restaurant  # noqa: E402
from app.schemas.cart import AddCartItemRequest  # noqa: E402
from app.schemas.order import CreateOrderRequest, OrderPreviewRequest  # noqa: E402
from app.services import cart_service, eta_service, order_service  # noqa: E402
from app.services.order_simulator import OrderStatusSimulator  # noqa: E402
from dataset.seed import seed_database  # noqa: E402


def _make_official_app_client(tmp_path: Path):
    db_file = tmp_path / "m2_official.db"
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
    SessionMaker = sessionmaker(autocommit=False, autoflush=False, bind=engine, class_=Session)
    with SessionMaker() as session:
        seed_database(session)

    def _override():
        with SessionMaker() as session:
            yield session

    app.dependency_overrides[get_db] = _override
    return engine, SessionMaker, TestClient(app)


def _eval_bearer(client: TestClient, diet: str = "veg", city: str = "Bengaluru") -> tuple[str, dict[str, str]]:
    resp = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": [], "city": city, "budget": 600},
    )
    assert resp.status_code == 200
    token = resp.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    user_id = client.get("/api/users/me", headers=headers).json()["user_id"]
    return user_id, headers


def test_haversine_eta_service_and_validation() -> None:
    assert eta_service.haversine_km(12.9716, 77.5946, 12.9716, 77.5946) == pytest.approx(0.0, abs=1e-6)
    near_km = eta_service.haversine_km(12.9716, 77.5946, 12.9816, 77.5946)
    far_km = eta_service.haversine_km(12.9716, 77.5946, 13.0716, 77.5946)
    assert far_km > near_km * 5

    rest = Restaurant(
        name="ETA Test Kitchen",
        description="Test",
        cuisine="South Indian",
        cuisine_type="South Indian",
        city="Bengaluru",
        location="Bengaluru",
        latitude=12.9716,
        longitude=77.5946,
        rating=4.5,
        is_open=True,
        is_available=True,
    )
    same_est = eta_service.estimate_delivery_eta(
        rest, prep_minutes=15, origin_lat=12.9716, origin_lng=77.5946, speed_kmh=25.0
    )
    assert same_est.distance_km == 0.0
    assert same_est.travel_minutes == 0
    assert same_est.estimated_eta_minutes == 15
    assert same_est.is_approximate is True
    assert same_est.eta_source == "origin_coordinates"

    far_est = eta_service.estimate_delivery_eta(
        rest, prep_minutes=15, origin_lat=13.0716, origin_lng=77.5946, speed_kmh=25.0
    )
    assert far_est.travel_minutes is not None and far_est.travel_minutes > 20
    assert far_est.estimated_eta_minutes == 15 + far_est.travel_minutes

    with pytest.raises(ValidationDomainError):
        eta_service.estimate_delivery_eta(rest, prep_minutes=10, origin_lat=95.0, origin_lng=77.0)
    with pytest.raises(ValidationDomainError):
        eta_service.estimate_delivery_eta(rest, prep_minutes=10, origin_lat=12.9, origin_lng=None)

    rest_no_coords = Restaurant(
        name="No Coords",
        description="Test",
        cuisine="South Indian",
        cuisine_type="South Indian",
        city="Bengaluru",
        location="Bengaluru",
        latitude=None,
        longitude=None,
        rating=4.0,
        is_open=True,
        is_available=True,
    )
    missing_est = eta_service.estimate_delivery_eta(rest_no_coords, prep_minutes=12)
    assert missing_est.estimated_eta_minutes is None
    assert missing_est.eta_source == "unavailable"


def test_independent_is_open_and_is_available_filtering_and_sorting(tmp_path: Path) -> None:
    engine, SessionMaker, client = _make_official_app_client(tmp_path)
    try:
        with SessionMaker() as session:
            # Create 4 deliberately distinct combinations in a unique test city
            combos = [
                ("Combo Both False", False, False, 5.0),
                ("Combo Closed Avail", False, True, 4.9),
                ("Combo Open Unavail", True, False, 4.8),
                ("Combo Both True", True, True, 4.1),
            ]
            for name, is_open, is_avail, rating in combos:
                session.add(
                    Restaurant(
                        name=name,
                        description="Filter matrix test",
                        cuisine="South Indian",
                        cuisine_type="South Indian",
                        city="TestCityMatrix",
                        location="TestCityMatrix",
                        rating=rating,
                        is_open=is_open,
                        is_available=is_avail,
                    )
                )
            session.commit()

        # Sorting: (True, True) MUST be first, followed by (True, False), (False, True), (False, False)
        all_rows = client.get("/api/restaurants", params={"city": "TestCityMatrix"}).json()
        assert [r["name"] for r in all_rows] == [
            "Combo Both True",
            "Combo Open Unavail",
            "Combo Closed Avail",
            "Combo Both False",
        ]

        # Independent is_open=true
        open_only = client.get("/api/restaurants", params={"city": "TestCityMatrix", "is_open": True}).json()
        assert {r["name"] for r in open_only} == {"Combo Both True", "Combo Open Unavail"}

        # Independent is_available=true
        avail_only = client.get(
            "/api/restaurants", params={"city": "TestCityMatrix", "is_available": True}
        ).json()
        assert {r["name"] for r in avail_only} == {"Combo Both True", "Combo Closed Avail"}

        # Combined filters (both supplied)
        assert [
            r["name"]
            for r in client.get(
                "/api/restaurants",
                params={"city": "TestCityMatrix", "is_open": True, "is_available": False},
            ).json()
        ] == ["Combo Open Unavail"]
        assert [
            r["name"]
            for r in client.get(
                "/api/restaurants",
                params={"city": "TestCityMatrix", "is_open": False, "is_available": True},
            ).json()
        ] == ["Combo Closed Avail"]
        assert [
            r["name"]
            for r in client.get(
                "/api/restaurants",
                params={"city": "TestCityMatrix", "is_open": False, "is_available": False},
            ).json()
        ] == ["Combo Both False"]
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_official_restaurant_search_filters_eta_and_pagination(tmp_path: Path) -> None:
    engine, _sm, client = _make_official_app_client(tmp_path)
    try:
        r_resp = client.get("/api/restaurants", params={"cuisine": "South Indian", "city": "Bengaluru"})
        assert r_resp.status_code == 200
        rests = r_resp.json()
        assert len(rests) >= 1
        assert all(r["cuisine"] == "South Indian" and r["city"] == "Bengaluru" for r in rests)

        all_rests = client.get("/api/restaurants").json()
        assert len(all_rests) == 120

        filtered = client.get(
            "/api/restaurants",
            params={
                "is_vegetarian": True,
                "max_price": 250,
                "min_rating": 4.2,
                "limit": 5,
                "offset": 0,
            },
        )
        assert filtered.status_code == 200
        total_count = int(filtered.headers["X-Total-Count"])
        assert total_count >= 5
        page1 = filtered.json()
        assert len(page1) == 5
        page2 = client.get(
            "/api/restaurants",
            params={
                "is_vegetarian": True,
                "max_price": 250,
                "min_rating": 4.2,
                "limit": 5,
                "offset": 5,
            },
        ).json()
        assert {r["id"] for r in page1}.isdisjoint({r["id"] for r in page2})

        r001_menu = client.get(
            f"/api/restaurants/{all_rests[0]['id']}/menu",
            params={"is_vegetarian": True},
        ).json()
        assert all(item["veg_type"] == "veg" for item in r001_menu)

        r001 = next(r for r in all_rests if r["dataset_id"] == "R001")
        eta_resp = client.get(
            "/api/restaurants",
            params={
                "city": "Bengaluru",
                "origin_lat": r001["latitude"],
                "origin_lng": r001["longitude"],
                "max_eta": 20,
            },
        )
        assert eta_resp.status_code == 200
        eta_rests = eta_resp.json()
        assert any(r["dataset_id"] == "R001" for r in eta_rests)
        assert all(
            r["estimated_eta_minutes"] is not None and r["estimated_eta_minutes"] <= 20
            for r in eta_rests
        )
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_address_binding_claim_rollback_and_concurrent_confirmation(tmp_path: Path) -> None:
    engine, SessionMaker, client = _make_official_app_client(tmp_path)
    try:
        user_a_id, headers_a = _eval_bearer(client, diet="veg", city="Bengaluru")
        _, headers_b = _eval_bearer(client, diet="eggetarian", city="Bengaluru")

        with SessionMaker() as session:
            d0001 = session.scalar(select(MenuItem).where(MenuItem.dataset_id == "D0001"))
            closed_rest = session.scalar(select(Restaurant).where(Restaurant.is_open.is_(False)))
            closed_dish = session.scalar(
                select(MenuItem).where(MenuItem.restaurant_id == closed_rest.id)
            )
            assert d0001 and closed_dish
            d0001_id, closed_dish_id = d0001.id, closed_dish.id

        # Closed restaurant rejected on cart add
        assert (
            client.post(
                "/api/cart/items",
                headers=headers_a,
                json={"menu_item_id": closed_dish_id, "quantity": 1},
            ).status_code
            == 409
        )

        client.post(
            "/api/cart/items",
            headers=headers_a,
            json={"menu_item_id": d0001_id, "quantity": 2},
        )
        preview = client.post(
            "/api/orders/preview",
            headers=headers_a,
            json={"delivery_address": "10 Indiranagar 100ft Rd, Bengaluru"},
        ).json()
        conf_id = preview["confirmation_id"]

        # Cross-user confirmation rejected
        assert (
            client.post("/api/orders", headers=headers_b, json={"confirmation_id": conf_id}).status_code
            == 403
        )

        # Delivery-address mismatch MUST be rejected AND MUST roll back confirmation claim!
        mismatch = client.post(
            "/api/orders",
            headers=headers_a,
            json={
                "confirmation_id": conf_id,
                "delivery_address": "99 Completely Different Rd, Bengaluru",
            },
        )
        assert mismatch.status_code == 409
        with SessionMaker() as session:
            p_row = session.scalar(
                select(OrderPreview).where(OrderPreview.confirmation_id == conf_id)
            )
            assert p_row is not None
            assert p_row.used_at is None  # Claim rolled back cleanly!
            assert p_row.order_id is None

        # Now fire 5 simultaneous confirmations for the SAME confirmation_id!
        barrier = threading.Barrier(5)

        def _place_once(_idx: int) -> str:
            barrier.wait()
            with SessionMaker() as session:
                try:
                    order_service.create_order_from_preview(
                        session,
                        user_a_id,
                        CreateOrderRequest(confirmation_id=conf_id),
                    )
                    return "CREATED"
                except ConflictError:
                    return "CONFLICT"

        with ThreadPoolExecutor(max_workers=5) as pool:
            outcomes = list(pool.map(_place_once, range(5)))

        assert outcomes.count("CREATED") == 1
        assert outcomes.count("CONFLICT") == 4

        with SessionMaker() as session:
            assert session.scalar(select(func.count(Order.id))) == 1

        # Customer-facing arbitrary advance endpoint must NOT exist (404/405)
        orders = client.get("/api/orders/me", headers=headers_a).json()
        order_id = orders[0]["id"]
        adv_resp = client.post(f"/api/orders/{order_id}/advance", headers=headers_a)
        assert adv_resp.status_code in {404, 405}
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_tracking_syncs_elapsed_time_automatically_with_history(tmp_path: Path) -> None:
    engine, SessionMaker, client = _make_official_app_client(tmp_path)
    try:
        user_id, headers = _eval_bearer(client, diet="veg", city="Bengaluru")
        with SessionMaker() as session:
            d0001 = session.scalar(select(MenuItem).where(MenuItem.dataset_id == "D0001"))
            assert d0001 is not None
            d0001_id = d0001.id

        client.post(
            "/api/cart/items",
            headers=headers,
            json={"menu_item_id": d0001_id, "quantity": 1},
        )
        preview = client.post(
            "/api/orders/preview",
            headers=headers,
            json={"delivery_address": "10 Indiranagar, Bengaluru"},
        ).json()
        order = client.post(
            "/api/orders",
            headers=headers,
            json={"confirmation_id": preview["confirmation_id"]},
        ).json()
        order_id = order["id"]
        created_dt = datetime.fromisoformat(order["created_at"].replace("Z", "+00:00"))

        # Reading via order_service.get_order with clock +190s auto-syncs PLACED->ACCEPTED->PREPARING->OUT_FOR_DELIVERY
        with SessionMaker() as session:
            sim = OrderStatusSimulator(
                clock=lambda: created_dt + timedelta(seconds=190),
                interval_seconds=60,
            )
            synced = order_service.get_order(session, order_id, user_id, simulator=sim)
            assert synced.order_status == OrderStatus.OUT_FOR_DELIVERY
            assert [ev.status for ev in synced.status_history] == [
                OrderStatus.PLACED,
                OrderStatus.ACCEPTED,
                OrderStatus.PREPARING,
                OrderStatus.OUT_FOR_DELIVERY,
            ]
            # Intermediate timestamps are strictly monotonic
            timestamps = [ev.transitioned_at for ev in synced.status_history]
            assert timestamps == sorted(timestamps)

            # Cannot cancel once OUT_FOR_DELIVERY
            with pytest.raises(ConflictError):
                order_service.cancel_order(session, order_id, user_id, simulator=sim)

            # list_user_orders auto-syncs through DELIVERED when clock advances +400s
            sim_done = OrderStatusSimulator(
                clock=lambda: created_dt + timedelta(seconds=400),
                interval_seconds=60,
            )
            listed = order_service.list_user_orders(session, user_id, simulator=sim_done)
            assert listed[0].order_status == OrderStatus.DELIVERED
            assert len(listed[0].status_history) == 5
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_concurrent_cart_additions_no_duplicates_or_lost_updates(tmp_path: Path) -> None:
    engine, SessionMaker, client = _make_official_app_client(tmp_path)
    try:
        user_id, _headers = _eval_bearer(client, diet="veg", city="Bengaluru")
        with SessionMaker() as session:
            d0001 = session.scalar(select(MenuItem).where(MenuItem.dataset_id == "D0001"))
            assert d0001 is not None
            d0001_id = d0001.id

        # 6 concurrent adds of quantity 2 -> MUST result in 1 cart_items row with quantity 12
        barrier = threading.Barrier(6)

        def _add_once(_idx: int) -> None:
            barrier.wait()
            with SessionMaker() as session:
                cart_service.add_item_to_cart(
                    db=session,
                    payload=AddCartItemRequest(menu_item_id=d0001_id, quantity=2),
                    authenticated_user_id=user_id,
                )

        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(_add_once, range(6)))

        with SessionMaker() as session:
            rows = list(session.scalars(select(CartItem)).all())
            assert len(rows) == 1
            assert rows[0].quantity == 12
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_migration_005_and_006_upgrade_m1_db_and_map_confirmed_to_accepted(tmp_path: Path) -> None:
    db_file = tmp_path / "m2_migration_check.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _fk(dbapi_conn, _rec) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    init_db(engine)
    SM = sessionmaker(autocommit=False, autoflush=False, bind=engine, class_=Session)
    with SM() as session:
        seed_database(session)
        r001 = session.scalar(select(Restaurant).where(Restaurant.dataset_id == "R001"))
        assert r001 is not None
        r001_id = r001.id

    with engine.begin() as conn:
        conn.execute(text("DROP TABLE order_status_history"))
        conn.execute(text("DROP TABLE order_previews"))
        conn.execute(
            text("DELETE FROM schema_migrations WHERE version IN (:v5, :v6)"),
            {"v5": MIGRATION_VERSION_005, "v6": MIGRATION_VERSION_006},
        )
        conn.execute(
            text(
                "INSERT INTO orders (id, user_id, restaurant_id, total_amount, order_status, delivery_address, created_at) "
                "VALUES (55, 'usr_m1_test', :rid, 343.0, 'CONFIRMED', '1 MG Road, Bengaluru', '2026-12-23T10:00:00Z')"
            ),
            {"rid": r001_id},
        )

    assert apply_migrations(engine) == [MIGRATION_VERSION_005, MIGRATION_VERSION_006]
    assert apply_migrations(engine) == []  # Idempotent

    with engine.connect() as conn:
        order_status = conn.execute(text("SELECT order_status FROM orders WHERE id = 55")).scalar()
        assert order_status == "ACCEPTED"
        hist_count = conn.execute(
            text("SELECT COUNT(*) FROM order_status_history WHERE order_id = 55")
        ).scalar()
        assert hist_count == 1
        assert conn.execute(text("SELECT COUNT(*) FROM restaurants")).scalar() == 120
        assert conn.execute(text("SELECT COUNT(*) FROM menu_items")).scalar() == 3000

    assert {"order_previews", "order_status_history"}.issubset(set(inspect(engine).get_table_names()))
    engine.dispose()
