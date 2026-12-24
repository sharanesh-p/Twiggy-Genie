"""Automated tests for the official Round 2 dataset integration and safe schema migration."""

import json
from pathlib import Path
import sys

from sqlalchemy import create_engine, event, func, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.database.migrations import (  # noqa: E402
    MIGRATION_VERSION_001,
    MIGRATION_VERSION_002,
    apply_migrations,
)
from app.database.session import Base, init_db  # noqa: E402
from app.core.exceptions import ConflictError  # noqa: E402
from app.models.entities import MenuItem, OrderStatus, Restaurant, User  # noqa: E402
from app.schemas.cart import AddCartItemRequest  # noqa: E402
from app.schemas.order import CreateOrderRequest, OrderPreviewRequest  # noqa: E402
from app.services import cart_service, order_service, restaurant_service  # noqa: E402
from dataset.seed import (  # noqa: E402
    DEFAULT_DISHES_PATH,
    DEFAULT_RESTAURANTS_PATH,
    seed_database,
)


def _create_session(engine) -> Session:
    TestingSessionLocal = sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=engine,
        class_=Session,
    )
    return TestingSessionLocal()


def test_official_dataset_files_and_intents_intact() -> None:
    dataset_dir = DEFAULT_RESTAURANTS_PATH.parent
    for filename in [
        "restaurants.json",
        "restaurants.csv",
        "dishes.json",
        "dishes.csv",
        "intents.json",
        "README.md",
    ]:
        assert (dataset_dir / filename).is_file(), f"Missing official file: {filename}"

    intents = json.loads((dataset_dir / "intents.json").read_text(encoding="utf-8"))
    assert isinstance(intents, list)
    assert len(intents) == 40


def test_official_dataset_import_counts_fields_and_idempotency(test_db_engine) -> None:
    source_restaurants = json.loads(DEFAULT_RESTAURANTS_PATH.read_text(encoding="utf-8"))
    source_dishes = json.loads(DEFAULT_DISHES_PATH.read_text(encoding="utf-8"))

    with _create_session(test_db_engine) as session:
        first_run = seed_database(session)
        assert first_run["restaurants_created"] == 120
        assert first_run["menu_items_created"] == 3000

        # 1 & 2: Exact restaurant and dish counts
        assert session.scalar(select(func.count(Restaurant.id))) == 120
        assert session.scalar(select(func.count(MenuItem.id))) == 3000

        # 3: All 6 cities represented correctly (20 restaurants per city)
        city_counts = dict(
            session.execute(
                select(Restaurant.city, func.count(Restaurant.id)).group_by(Restaurant.city)
            ).all()
        )
        assert set(city_counts.keys()) == {
            "Bengaluru",
            "Chennai",
            "Delhi",
            "Hyderabad",
            "Mumbai",
            "Pune",
        }
        assert all(count == 20 for count in city_counts.values())

        # 4: Every restaurant has exactly 25 dishes
        dish_counts = dict(
            session.execute(
                select(MenuItem.restaurant_id, func.count(MenuItem.id)).group_by(
                    MenuItem.restaurant_id
                )
            ).all()
        )
        assert len(dish_counts) == 120
        assert all(count == 25 for count in dish_counts.values())

        # 5: Every dataset ID is preserved (R001..R120 and D0001..D3000)
        db_restaurants = list(session.scalars(select(Restaurant)).all())
        db_rest_by_dataset_id = {r.dataset_id: r for r in db_restaurants}
        expected_r_ids = {f"R{i:03d}" for i in range(1, 121)}
        assert set(db_rest_by_dataset_id.keys()) == expected_r_ids

        db_dishes = list(session.scalars(select(MenuItem)).all())
        db_dish_by_dataset_id = {d.dataset_id: d for d in db_dishes}
        expected_d_ids = {f"D{i:04d}" for i in range(1, 3001)}
        assert set(db_dish_by_dataset_id.keys()) == expected_d_ids

        # 6: Every dish references a valid restaurant matching source restaurant_id
        rest_pk_to_dataset_id = {r.id: r.dataset_id for r in db_restaurants}
        for src_r in source_restaurants:
            db_r = db_rest_by_dataset_id[src_r["id"]]
            assert db_r.name == src_r["name"]
            assert db_r.city == src_r["city"]
            assert db_r.cuisine == src_r["cuisine"]
            assert db_r.cuisine_type == src_r["cuisine"]
            assert db_r.description == src_r["description"]
            assert abs(db_r.latitude - float(src_r["lat"])) < 1e-6
            assert abs(db_r.longitude - float(src_r["lng"])) < 1e-6
            assert abs(db_r.rating - float(src_r["rating"])) < 1e-6
            assert db_r.opening_hours == src_r["open_hours"]
            assert db_r.is_open is bool(src_r["is_open"])
            assert db_r.is_available is bool(src_r["is_open"])
            assert db_r.price_band == int(src_r["price_band"])
            assert db_r.delivery_time is None  # Missing in official dataset, not invented

        # 7, 8, 9, 10: Validate veg_type, jain_friendly, spice_level, allergens, price, rating, prep_minutes
        veg_types_seen: set[str] = set()
        for src_d in source_dishes:
            db_d = db_dish_by_dataset_id[src_d["id"]]
            assert rest_pk_to_dataset_id[db_d.restaurant_id] == src_d["restaurant_id"]
            assert db_d.name == src_d["name"]
            assert db_d.veg_type == src_d["veg_type"]
            assert db_d.is_vegetarian is (src_d["veg_type"] == "veg")
            veg_types_seen.add(db_d.veg_type)
            assert db_d.jain_friendly is bool(src_d["jain_friendly"])
            assert db_d.spice_level == int(src_d["spice_level"])
            assert isinstance(db_d.allergens, list)
            assert db_d.allergens == src_d["allergens"]
            assert float(db_d.price) == float(src_d["price"])
            assert db_d.prep_minutes == int(src_d["prep_minutes"])
            assert abs(db_d.rating - float(src_d["rating"])) < 1e-6

        assert veg_types_seen == {"veg", "egg", "nonveg"}

        # 11: Running seed twice does not create duplicates or spurious updates
        second_run = seed_database(session)
        assert second_run["restaurants_created"] == 0
        assert second_run["restaurants_updated"] == 0
        assert second_run["menu_items_created"] == 0
        assert second_run["menu_items_updated"] == 0
        assert session.scalar(select(func.count(Restaurant.id))) == 120
        assert session.scalar(select(func.count(MenuItem.id))) == 3000


def test_commerce_operations_work_with_official_dataset_records(test_db_engine) -> None:
    """Verify restaurant discovery, menu retrieval, cart, and order placement on official R001/D0001."""
    with _create_session(test_db_engine) as session:
        seed_database(session)

        r001 = session.scalar(select(Restaurant).where(Restaurant.dataset_id == "R001"))
        d0001 = session.scalar(select(MenuItem).where(MenuItem.dataset_id == "D0001"))
        assert r001 is not None and d0001 is not None
        assert d0001.restaurant_id == r001.id

        # Search and menu retrieval work cleanly even when menu description/category are None
        hits = restaurant_service.search_food_items(session, query=d0001.name)
        assert any(m.item.dataset_id == "D0001" for m in hits)

        menu = restaurant_service.get_restaurant_menu(session, r001.id)
        assert len(menu) == 25

        session.add_all(
            [
                User(user_id="official-test-user", diet="veg", allergens=[]),
                User(user_id="official-closed-user", diet="nonveg", allergens=[]),
            ]
        )
        session.flush()

        cart = cart_service.add_item_to_cart(
            db=session,
            payload=AddCartItemRequest(
                user_id="official-test-user",
                menu_item_id=d0001.id,
                quantity=2,
            ),
        )
        assert cart.restaurant_id == r001.id
        assert cart.total_amount == round(float(d0001.price) * 2, 2)

        preview = order_service.preview_order(
            db=session,
            user_id="official-test-user",
            payload=OrderPreviewRequest(
                delivery_address="12 Indiranagar 100ft Rd, Bengaluru",
            ),
        )
        order = order_service.create_order_from_preview(
            db=session,
            user_id="official-test-user",
            payload=CreateOrderRequest(
                confirmation_id=preview.confirmation_id,
                delivery_address="12 Indiranagar 100ft Rd, Bengaluru",
            ),
        )
        assert order.order_status == OrderStatus.PLACED
        assert order.items[0].item_name == d0001.name
        assert order.total_amount == round(float(d0001.price) * 2, 2)

        # Closed official restaurant (is_open=False, e.g. R013) must reject cart addition
        closed_rest = session.scalar(select(Restaurant).where(Restaurant.is_open.is_(False)))
        assert closed_rest is not None
        closed_dish = session.scalar(
            select(MenuItem).where(MenuItem.restaurant_id == closed_rest.id)
        )
        assert closed_dish is not None
        try:
            cart_service.add_item_to_cart(
                db=session,
                payload=AddCartItemRequest(
                    user_id="official-closed-user",
                    menu_item_id=closed_dish.id,
                    quantity=1,
                ),
            )
            raise AssertionError("Expected ConflictError for closed restaurant")
        except ConflictError:
            pass


def test_non_destructive_schema_migration_preserves_existing_data(tmp_path: Path) -> None:
    """Verify upgrading a Stage 6 schema DB adds columns safely without losing carts, orders, or chats."""
    db_file = tmp_path / "legacy_upgrade_test.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    # Build exact Stage 6 tables (without new official-dataset columns) and insert existing rows
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE restaurants ("
                "id INTEGER PRIMARY KEY, "
                "name VARCHAR(150) NOT NULL UNIQUE, "
                "description TEXT NOT NULL, "
                "cuisine_type VARCHAR(100) NOT NULL, "
                "location VARCHAR(150) NOT NULL, "
                "rating FLOAT NOT NULL DEFAULT 0.0, "
                "delivery_time INTEGER NOT NULL, "
                "is_available BOOLEAN NOT NULL DEFAULT 1)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE menu_items ("
                "id INTEGER PRIMARY KEY, "
                "restaurant_id INTEGER NOT NULL REFERENCES restaurants(id) ON DELETE CASCADE, "
                "name VARCHAR(150) NOT NULL, "
                "description TEXT NOT NULL, "
                "category VARCHAR(100) NOT NULL, "
                "price NUMERIC(10, 2) NOT NULL, "
                "is_vegetarian BOOLEAN NOT NULL DEFAULT 1, "
                "is_available BOOLEAN NOT NULL DEFAULT 1)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE orders ("
                "id INTEGER PRIMARY KEY, "
                "user_id VARCHAR(100) NOT NULL, "
                "restaurant_id INTEGER NOT NULL REFERENCES restaurants(id), "
                "total_amount NUMERIC(10, 2) NOT NULL, "
                "order_status VARCHAR(32) NOT NULL, "
                "delivery_address VARCHAR(300) NOT NULL, "
                "created_at DATETIME NOT NULL)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE chat_sessions ("
                "id INTEGER PRIMARY KEY, "
                "session_id VARCHAR(100) NOT NULL UNIQUE, "
                "user_id VARCHAR(100) NOT NULL, "
                "pending_confirmation JSON, "
                "created_at DATETIME NOT NULL, "
                "updated_at DATETIME NOT NULL)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO restaurants (id, name, description, cuisine_type, location, rating, delivery_time, is_available) "
                "VALUES (1, 'Legacy Kitchen', 'Old row', 'South Indian', 'Chennai', 4.5, 25, 1)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO menu_items (id, restaurant_id, name, description, category, price, is_vegetarian, is_available) "
                "VALUES (1, 1, 'Legacy Dosa', 'Crispy dosa', 'Dosas', 120.0, 1, 1)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO orders (id, user_id, restaurant_id, total_amount, order_status, delivery_address, created_at) "
                "VALUES (1, 'u-legacy', 1, 120.0, 'PLACED', '10 Marina Beach Rd, Chennai', '2026-12-20T10:00:00Z')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO chat_sessions (id, session_id, user_id, pending_confirmation, created_at, updated_at) "
                "VALUES (1, 'sess-legacy', 'u-legacy', NULL, '2026-12-20T10:00:00Z', '2026-12-20T10:00:00Z')"
            )
        )

    # Apply safe non-destructive initialization and migration
    init_db(engine)

    inspector = inspect(engine)
    rest_cols = {c["name"] for c in inspector.get_columns("restaurants")}
    item_cols = {c["name"] for c in inspector.get_columns("menu_items")}

    assert {
        "dataset_id",
        "city",
        "cuisine",
        "latitude",
        "longitude",
        "opening_hours",
        "is_open",
        "price_band",
    }.issubset(rest_cols)
    assert {
        "dataset_id",
        "veg_type",
        "jain_friendly",
        "spice_level",
        "allergens",
        "prep_minutes",
        "rating",
    }.issubset(item_cols)

    with engine.connect() as conn:
        order_row = conn.execute(text("SELECT id, user_id, total_amount FROM orders")).fetchone()
        assert order_row == (1, "u-legacy", 120.0)
        chat_row = conn.execute(text("SELECT session_id, user_id FROM chat_sessions")).fetchone()
        assert chat_row == ("sess-legacy", "u-legacy")
        rest_row = conn.execute(
            text("SELECT name, city, cuisine, is_open FROM restaurants WHERE id = 1")
        ).fetchone()
        assert rest_row[0] == "Legacy Kitchen"
        assert rest_row[1] == "Chennai"
        assert rest_row[2] == "South Indian"
        assert bool(rest_row[3]) is True
        migrations = conn.execute(text("SELECT version FROM schema_migrations")).fetchall()
        assert (MIGRATION_VERSION_001,) in migrations

    # Running apply_migrations a second time is a no-op
    assert apply_migrations(engine) == []
    engine.dispose()


def test_legacy_stage6_sqlite_migration_and_official_dataset_import(tmp_path: Path) -> None:
    """End-to-end test: migrate a Stage 6 SQLite DB (with UNIQUE(restaurant_id, name)),
    preserve all existing data/PKs/FKs, import 120 official restaurants & 3,000 dishes,
    and verify idempotency and commerce FK operations.
    """
    db_file = tmp_path / "stage6_legacy_full.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE restaurants ("
                "id INTEGER PRIMARY KEY, "
                "name VARCHAR(150) NOT NULL UNIQUE, "
                "description TEXT NOT NULL, "
                "cuisine_type VARCHAR(100) NOT NULL, "
                "location VARCHAR(150) NOT NULL, "
                "rating FLOAT NOT NULL DEFAULT 0.0, "
                "delivery_time INTEGER NOT NULL, "
                "is_available BOOLEAN NOT NULL DEFAULT 1)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE menu_items ("
                "id INTEGER PRIMARY KEY, "
                "restaurant_id INTEGER NOT NULL REFERENCES restaurants(id) ON DELETE CASCADE, "
                "name VARCHAR(150) NOT NULL, "
                "description TEXT NOT NULL, "
                "category VARCHAR(100) NOT NULL, "
                "price NUMERIC(10, 2) NOT NULL, "
                "is_vegetarian BOOLEAN NOT NULL DEFAULT 1, "
                "is_available BOOLEAN NOT NULL DEFAULT 1, "
                "CONSTRAINT uq_menu_item_restaurant_name UNIQUE (restaurant_id, name), "
                "CONSTRAINT ck_menu_item_price_non_negative CHECK (price >= 0))"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE carts ("
                "id INTEGER PRIMARY KEY, "
                "user_id VARCHAR(100) NOT NULL UNIQUE, "
                "restaurant_id INTEGER REFERENCES restaurants(id) ON DELETE SET NULL, "
                "created_at DATETIME NOT NULL)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE cart_items ("
                "id INTEGER PRIMARY KEY, "
                "cart_id INTEGER NOT NULL REFERENCES carts(id) ON DELETE CASCADE, "
                "menu_item_id INTEGER NOT NULL REFERENCES menu_items(id) ON DELETE CASCADE, "
                "quantity INTEGER NOT NULL CHECK (quantity > 0), "
                "unit_price NUMERIC(10, 2) NOT NULL)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE orders ("
                "id INTEGER PRIMARY KEY, "
                "user_id VARCHAR(100) NOT NULL, "
                "restaurant_id INTEGER NOT NULL REFERENCES restaurants(id), "
                "total_amount NUMERIC(10, 2) NOT NULL, "
                "order_status VARCHAR(32) NOT NULL, "
                "delivery_address VARCHAR(300) NOT NULL, "
                "created_at DATETIME NOT NULL)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE order_items ("
                "id INTEGER PRIMARY KEY, "
                "order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE, "
                "menu_item_id INTEGER NOT NULL REFERENCES menu_items(id), "
                "item_name VARCHAR(150) NOT NULL, "
                "quantity INTEGER NOT NULL CHECK (quantity > 0), "
                "unit_price NUMERIC(10, 2) NOT NULL)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE chat_sessions ("
                "id INTEGER PRIMARY KEY, "
                "session_id VARCHAR(100) NOT NULL UNIQUE, "
                "user_id VARCHAR(100) NOT NULL, "
                "pending_confirmation JSON, "
                "created_at DATETIME NOT NULL, "
                "updated_at DATETIME NOT NULL)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE chat_messages ("
                "id INTEGER PRIMARY KEY, "
                "chat_session_id INTEGER NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE, "
                "role VARCHAR(20) NOT NULL, "
                "content TEXT NOT NULL, "
                "created_at DATETIME NOT NULL)"
            )
        )

        conn.execute(
            text(
                "INSERT INTO restaurants (id, name, description, cuisine_type, location, rating, delivery_time, is_available) "
                "VALUES (7, 'Legacy Dosa Corner', 'Pre-migration restaurant', 'South Indian', 'Madurai', 4.6, 22, 1)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO menu_items (id, restaurant_id, name, description, category, price, is_vegetarian, is_available) "
                "VALUES (77, 7, 'Ghee Roast', 'Crispy ghee roast', 'Dosas', 140.0, 1, 1)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO carts (id, user_id, restaurant_id, created_at) "
                "VALUES (11, 'u-cart-legacy', 7, '2026-12-20T09:00:00Z')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO cart_items (id, cart_id, menu_item_id, quantity, unit_price) "
                "VALUES (101, 11, 77, 2, 140.0)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO orders (id, user_id, restaurant_id, total_amount, order_status, delivery_address, created_at) "
                "VALUES (21, 'u-order-legacy', 7, 140.0, 'PLACED', '50 West Masi St, Madurai', '2026-12-20T09:30:00Z')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO order_items (id, order_id, menu_item_id, item_name, quantity, unit_price) "
                "VALUES (201, 21, 77, 'Ghee Roast', 1, 140.0)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO chat_sessions (id, session_id, user_id, pending_confirmation, created_at, updated_at) "
                "VALUES (31, 'sess-stage6', 'u-cart-legacy', NULL, '2026-12-20T09:00:00Z', '2026-12-20T09:00:00Z')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO chat_messages (id, chat_session_id, role, content, created_at) "
                "VALUES (301, 31, 'user', 'Show me South Indian food', '2026-12-20T09:01:00Z')"
            )
        )

    # 1. Run non-destructive migration (includes SQLite table rebuild removing UNIQUE(restaurant_id, name))
    init_db(engine)

    with engine.connect() as conn:
        migrations = {row[0] for row in conn.execute(text("SELECT version FROM schema_migrations")).fetchall()}
        assert MIGRATION_VERSION_001 in migrations
        assert MIGRATION_VERSION_002 in migrations
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
        assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []

        # Verify UNIQUE(restaurant_id, name) index is gone
        for idx in conn.execute(text("PRAGMA index_list('menu_items')")).fetchall():
            if idx[2]:
                cols = [r[2] for r in conn.execute(text(f"PRAGMA index_info('{idx[1]}')")).fetchall()]
                assert set(cols) != {"restaurant_id", "name"}

    # 2 & 3. Import official dataset into the migrated legacy database
    with _create_session(engine) as session:
        first_run = seed_database(session)
        assert first_run["restaurants_created"] == 120
        assert first_run["menu_items_created"] == 3000

        # 4. Verify preserved legacy rows + 120 official restaurants + 3,000 official dishes
        legacy_rest = session.get(Restaurant, 7)
        legacy_item = session.get(MenuItem, 77)
        assert legacy_rest is not None and legacy_rest.name == "Legacy Dosa Corner"
        assert legacy_item is not None and legacy_item.name == "Ghee Roast"

        official_rest_count = session.scalar(
            select(func.count(Restaurant.id)).where(Restaurant.dataset_id.is_not(None))
        )
        official_dish_count = session.scalar(
            select(func.count(MenuItem.id)).where(MenuItem.dataset_id.is_not(None))
        )
        assert official_rest_count == 120
        assert official_dish_count == 3000

        # 5. Verify duplicate (restaurant_id, name) pairs coexist in SQLite (e.g. R001 has two Rava Upma)
        r001 = session.scalar(select(Restaurant).where(Restaurant.dataset_id == "R001"))
        assert r001 is not None
        rava_upmas = list(
            session.scalars(
                select(MenuItem).where(
                    MenuItem.restaurant_id == r001.id,
                    MenuItem.name == "Rava Upma",
                )
            ).all()
        )
        assert len(rava_upmas) == 2
        assert {d.dataset_id for d in rava_upmas} == {"D0003", "D0004"}

        # 6. Second seed run is strictly idempotent
        second_run = seed_database(session)
        assert second_run == {
            "restaurants_created": 0,
            "restaurants_updated": 0,
            "menu_items_created": 0,
            "menu_items_updated": 0,
        }

        # 7. Pre-existing cart and order FK relationships continue working
        legacy_cart = cart_service.get_cart(session, "u-cart-legacy")
        assert legacy_cart.id == 11
        assert legacy_cart.restaurant_id == 7
        assert legacy_cart.items[0].menu_item_id == 77
        assert legacy_cart.total_amount == 280.0

        legacy_order = order_service.get_order(session, 21, "u-order-legacy")
        assert legacy_order.id == 21
        assert legacy_order.restaurant_id == 7
        assert legacy_order.items[0].menu_item_id == 77
        assert legacy_order.total_amount == 140.0

    engine.dispose()
