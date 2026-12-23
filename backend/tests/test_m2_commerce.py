"""Comprehensive M2 tests: official dataset filters, ETA, authenticated carts, preview-confirm, lifecycle simulator, and migration 005."""

from datetime import datetime, timedelta, timezone
import sys
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event, func, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationDomainError  # noqa: E402
from app.database.migrations import MIGRATION_VERSION_005, apply_migrations  # noqa: E402
from app.database.session import Base, get_db, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models.entities import MenuItem, Order, OrderStatus, Restaurant, User  # noqa: E402
from app.schemas.order import CreateOrderRequest, OrderPreviewRequest  # noqa: E402
from app.services import eta_service, order_service, restaurant_service  # noqa: E402
from app.services.order_simulator import OrderStatusSimulator  # noqa: E402
from dataset.seed import seed_database  # noqa: E402


def _make_official_app_client(tmp_path: Path):
    db_file = tmp_path / "m2_official.db"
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
    SessionMaker = sessionmaker(autocommit=False, autoflush=False, bind=engine, class_=Session)
    with SessionMaker() as session:
        seed_database(session)

    def _override():
        with SessionMaker() as session:
            yield session

    app.dependency_overrides[get_db] = _override
    return engine, SessionMaker, TestClient(app)


def _eval_bearer(client: TestClient, diet: str = "veg", city: str = "Bengaluru") -> dict[str, str]:
    resp = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": [], "city": city, "budget": 600},
    )
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['token']}"}


def test_haversine_eta_service_and_validation(test_db_engine) -> None:
    # Same origin & destination -> 0 distance, ETA equals prep_minutes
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

    # Invalid coordinates rejected
    with pytest.raises(ValidationDomainError):
        eta_service.estimate_delivery_eta(rest, prep_minutes=10, origin_lat=95.0, origin_lng=77.0)
    with pytest.raises(ValidationDomainError):
        eta_service.estimate_delivery_eta(rest, prep_minutes=10, origin_lat=12.9, origin_lng=None)

    # Missing restaurant coordinates -> unavailable (never fabricated)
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


def test_official_restaurant_search_filters_eta_and_pagination(tmp_path: Path) -> None:
    engine, _sm, client = _make_official_app_client(tmp_path)
    try:
        # 1. Cuisine + city filter
        r_resp = client.get("/api/restaurants", params={"cuisine": "South Indian", "city": "Bengaluru"})
        assert r_resp.status_code == 200
        rests = r_resp.json()
        assert len(rests) >= 1
        assert all(r["cuisine"] == "South Indian" and r["city"] == "Bengaluru" for r in rests)

        # Open restaurants sorted before closed restaurants
        all_resp = client.get("/api/restaurants")
        all_rests = all_resp.json()
        assert len(all_rests) == 120
        closed_seen = False
        for r in all_rests:
            if not r["is_open"]:
                closed_seen = True
            else:
                assert not closed_seen, "Open restaurant appeared after a closed restaurant"

        # 2. Rating + price + strict veg + pagination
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
        assert all(r["rating"] >= 4.2 for r in page1)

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

        # 3. Eggetarian/egg filter is distinct from strict vegetarian
        r001_menu = client.get(
            f"/api/restaurants/{all_rests[0]['id']}/menu",
            params={"is_vegetarian": True},
        ).json()
        assert all(item["veg_type"] == "veg" for item in r001_menu)

        # 4. Max ETA filter with explicit origin coordinates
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


def test_order_preview_confirmation_rules_closed_restaurant_and_simulator(tmp_path: Path) -> None:
    engine, SessionMaker, client = _make_official_app_client(tmp_path)
    try:
        headers_a = _eval_bearer(client, diet="veg", city="Bengaluru")
        headers_b = _eval_bearer(client, diet="eggetarian", city="Bengaluru")

        with SessionMaker() as session:
            r001 = session.scalar(select(Restaurant).where(Restaurant.dataset_id == "R001"))
            d0001 = session.scalar(select(MenuItem).where(MenuItem.dataset_id == "D0001"))
            d0002 = session.scalar(select(MenuItem).where(MenuItem.dataset_id == "D0002"))
            closed_rest = session.scalar(select(Restaurant).where(Restaurant.is_open.is_(False)))
            closed_dish = session.scalar(
                select(MenuItem).where(MenuItem.restaurant_id == closed_rest.id)
            )
            assert r001 and d0001 and d0002 and closed_rest and closed_dish
            r001_id, d0001_id, d0002_id, d0001_price, closed_dish_id = (
                r001.id,
                d0001.id,
                d0002.id,
                float(d0001.price),
                closed_dish.id,
            )

        # Closed restaurant rejected on cart add
        assert (
            client.post(
                "/api/cart/items",
                headers=headers_a,
                json={"menu_item_id": closed_dish_id, "quantity": 1},
            ).status_code
            == 409
        )

        # Add D0001 for user A
        cart_resp = client.post(
            "/api/cart/items",
            headers=headers_a,
            json={"menu_item_id": d0001_id, "quantity": 2},
        )
        assert cart_resp.status_code == 201
        assert cart_resp.json()["total_amount"] == round(d0001_price * 2, 2)

        # Preview order
        preview_resp = client.post(
            "/api/orders/preview",
            headers=headers_a,
            json={"delivery_address": "10 Indiranagar 100ft Rd, Bengaluru"},
        )
        assert preview_resp.status_code == 200
        preview = preview_resp.json()
        conf_id = preview["confirmation_id"]
        assert conf_id.startswith("conf_")
        assert preview["eta_is_approximate"] is True

        # Cross-user confirmation rejected (403)
        assert (
            client.post(
                "/api/orders",
                headers=headers_b,
                json={"confirmation_id": conf_id},
            ).status_code
            == 403
        )

        # Invalid confirmation rejected (404)
        assert (
            client.post(
                "/api/orders",
                headers=headers_a,
                json={"confirmation_id": "conf_does_not_exist_12345"},
            ).status_code
            == 404
        )

        # Cart change invalidates previous confirmation (409)
        client.post(
            "/api/cart/items",
            headers=headers_a,
            json={"menu_item_id": d0002_id, "quantity": 1},
        )
        assert (
            client.post(
                "/api/orders",
                headers=headers_a,
                json={"confirmation_id": conf_id},
            ).status_code
            == 409
        )

        # Fresh preview after cart update
        preview2 = client.post(
            "/api/orders/preview",
            headers=headers_a,
            json={"delivery_address": "10 Indiranagar 100ft Rd, Bengaluru"},
        ).json()
        conf_id_2 = preview2["confirmation_id"]

        # Place valid order
        order_resp = client.post(
            "/api/orders",
            headers=headers_a,
            json={"confirmation_id": conf_id_2},
        )
        assert order_resp.status_code == 201
        order_id = order_resp.json()["id"]
        assert order_resp.json()["order_status"] == "PLACED"

        # Repeated confirmation does NOT duplicate orders (409)
        assert (
            client.post(
                "/api/orders",
                headers=headers_a,
                json={"confirmation_id": conf_id_2},
            ).status_code
            == 409
        )
        assert len(client.get("/api/orders/me", headers=headers_a).json()) == 1

        # Expired confirmation rejected via service with injectable clock
        client.post(
            "/api/cart/items",
            headers=headers_a,
            json={"menu_item_id": d0001_id, "quantity": 1},
        )
        with SessionMaker() as session:
            user_a_id = client.get("/api/users/me", headers=headers_a).json()["user_id"]
            t0 = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
            exp_preview = order_service.preview_order(
                session,
                user_a_id,
                OrderPreviewRequest(delivery_address="10 Indiranagar, Bengaluru"),
                now=t0,
            )
            with pytest.raises(ConflictError):
                order_service.create_order_from_preview(
                    session,
                    user_a_id,
                    CreateOrderRequest(confirmation_id=exp_preview.confirmation_id),
                    now=t0 + timedelta(minutes=11),
                )

        # Official order lifecycle: PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED
        for expected in ["ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]:
            adv = client.post(f"/api/orders/{order_id}/advance", headers=headers_a)
            assert adv.status_code == 200
            assert adv.json()["order_status"] == expected

        # Cannot advance past DELIVERED or cancel DELIVERED
        assert client.post(f"/api/orders/{order_id}/advance", headers=headers_a).status_code == 409
        assert client.post(f"/api/orders/{order_id}/cancel", headers=headers_a).status_code == 409

        # Invalid jump transition & cancellation restriction tested via deterministic simulator
        p3 = client.post(
            "/api/orders/preview",
            headers=headers_a,
            json={"delivery_address": "10 Indiranagar, Bengaluru"},
        ).json()
        o2 = client.post(
            "/api/orders",
            headers=headers_a,
            json={"confirmation_id": p3["confirmation_id"]},
        ).json()
        o2_id = o2["id"]
        # Cancel allowed in PLACED
        cancel_resp = client.post(f"/api/orders/{o2_id}/cancel", headers=headers_a)
        assert cancel_resp.status_code == 200
        assert cancel_resp.json()["order_status"] == "CANCELLED"
        assert cancel_resp.json()["status_history"][-1]["status"] == "CANCELLED"

        # Elapsed-time simulator with injectable clock
        client.post(
            "/api/cart/items",
            headers=headers_a,
            json={"menu_item_id": d0001_id, "quantity": 1},
        )
        p4 = client.post(
            "/api/orders/preview",
            headers=headers_a,
            json={"delivery_address": "10 Indiranagar, Bengaluru"},
        ).json()
        o3 = client.post(
            "/api/orders",
            headers=headers_a,
            json={"confirmation_id": p4["confirmation_id"]},
        ).json()
        o3_id = o3["id"]
        o3_created = datetime.fromisoformat(o3["created_at"].replace("Z", "+00:00"))
        user_a_id = client.get("/api/users/me", headers=headers_a).json()["user_id"]

        with SessionMaker() as session:
            sim = OrderStatusSimulator(
                clock=lambda: o3_created + timedelta(seconds=130),
                interval_seconds=60,
            )
            synced = sim.sync_order_by_elapsed_time(session, o3_id, user_a_id)
            assert synced.order_status == OrderStatus.PREPARING
            # Cannot cancel once PREPARING
            with pytest.raises(ConflictError):
                sim.cancel(session, o3_id, user_a_id)
            # Invalid direct jump PREPARING -> DELIVERED rejected
            with pytest.raises(ConflictError):
                sim.advance_status(session, o3_id, user_a_id, target_status=OrderStatus.DELIVERED)

        # Persists across fresh read
        persisted = client.get(f"/api/orders/{o3_id}", headers=headers_a).json()
        assert persisted["order_status"] == "PREPARING"
        assert [ev["status"] for ev in persisted["status_history"]] == [
            "PLACED",
            "ACCEPTED",
            "PREPARING",
        ]
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_migration_005_upgrades_m1_db_and_maps_confirmed_to_accepted(tmp_path: Path) -> None:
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

    # Simulate M1 DB prior to migration 005 with a legacy 'CONFIRMED' order
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE order_status_history"))
        conn.execute(text("DROP TABLE order_previews"))
        conn.execute(
            text("DELETE FROM schema_migrations WHERE version = :v"),
            {"v": MIGRATION_VERSION_005},
        )
        conn.execute(
            text(
                "INSERT INTO orders (id, user_id, restaurant_id, total_amount, order_status, delivery_address, created_at) "
                "VALUES (55, 'usr_m1_test', :rid, 343.0, 'CONFIRMED', '1 MG Road, Bengaluru', '2026-12-23T10:00:00Z')"
            ),
            {"rid": r001_id},
        )

    assert apply_migrations(engine) == [MIGRATION_VERSION_005]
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
