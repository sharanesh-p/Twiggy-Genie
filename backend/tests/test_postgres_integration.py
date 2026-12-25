"""Real PostgreSQL migration, concurrency, and API integration tests.

Requires an isolated, NON-PRODUCTION PostgreSQL URL in TEST_POSTGRES_URL.
Never point TEST_POSTGRES_URL at the live Render production database.

Usage (PowerShell):
    $env:TEST_POSTGRES_URL="postgresql+psycopg://postgres:postgres@127.0.0.1:5432/postgres"
    cd backend
    ..\\.venv\\Scripts\\python.exe scripts/run_postgres_tests.py
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import threading
from urllib.parse import urlparse
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.core.exceptions import ConflictError, ForbiddenError  # noqa: E402
from app.database.migrations import (  # noqa: E402
    MIGRATION_VERSION_005,
    MIGRATION_VERSION_006,
    MIGRATION_VERSION_007,
    MIGRATION_VERSION_008,
    MIGRATIONS,
    _apply_010_multi_restaurant_checkouts,
    apply_migrations,
)
from app.database.session import Base, get_db, normalize_database_url  # noqa: E402
from app.main import app  # noqa: E402
from app.models.entities import (  # noqa: E402
    AllergyAcknowledgement,
    Cart,
    CartItem,
    Checkout,
    MenuItem,
    Order,
    OrderItem,
    OrderPreview,
    OrderStatus,
    OrderStatusHistory,
    Restaurant,
    User,
)
from app.schemas.cart import AddCartItemRequest, UpdateCartItemRequest  # noqa: E402
from app.schemas.order import CreateOrderRequest, OrderPreviewRequest  # noqa: E402
from app.services import cart_service, order_service  # noqa: E402
from dataset.seed import seed_database  # noqa: E402

pytestmark = pytest.mark.postgres

_BLOCKED_HOST_TOKENS = (
    "render.com",
    "onrender.com",
    "neon.tech",
    "supabase",
    "amazonaws.com",
    "azure.com",
    "googleapis.com",
)
_SAFE_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "postgres", "db"}


def _get_validated_test_postgres_url() -> str:
    raw = os.environ.get("TEST_POSTGRES_URL", "").strip()
    if not raw:
        pytest.skip("TEST_POSTGRES_URL is not set; skipping real PostgreSQL integration tests.")
    normalized = normalize_database_url(raw)
    if not normalized.startswith("postgresql"):
        raise RuntimeError("TEST_POSTGRES_URL must be a PostgreSQL connection URL.")

    parsed = urlparse(normalized.replace("postgresql+psycopg://", "postgresql://"))
    host = (parsed.hostname or "").lower()
    db_name = (parsed.path or "").lstrip("/").lower()

    if any(tok in host for tok in _BLOCKED_HOST_TOKENS) or "prod" in db_name:
        raise RuntimeError(
            "Refusing to run destructive PostgreSQL integration tests against a suspected "
            "production/managed host or database name."
        )
    if host not in _SAFE_LOCAL_HOSTS and os.environ.get("ALLOW_ISOLATED_STAGING_POSTGRES") != "1":
        raise RuntimeError(
            f"Refusing non-local PostgreSQL host '{host}' without "
            "ALLOW_ISOLATED_STAGING_POSTGRES=1."
        )
    return normalized


def _create_temp_pg_database(admin_url: str) -> tuple[str, Engine, sessionmaker]:
    """Create a fresh isolated database on the test PostgreSQL server and return (db_name, engine, SM)."""
    db_name = f"twiggy_qa_{uuid.uuid4().hex[:12]}"
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT", pool_pre_ping=True)
    try:
        with admin_engine.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{db_name}"'))
    finally:
        admin_engine.dispose()

    parsed = urlparse(admin_url.replace("postgresql+psycopg://", "postgresql://"))
    base_no_path = admin_url.rsplit("/", 1)[0]
    test_url = f"{base_no_path}/{db_name}"
    if parsed.query:
        test_url = f"{base_no_path}/{db_name}?{parsed.query}"

    engine = create_engine(test_url, pool_size=12, max_overflow=8, pool_pre_ping=True)
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine, class_=Session)
    return db_name, engine, session_factory


def _drop_temp_pg_database(admin_url: str, db_name: str, engine: Engine) -> None:
    engine.dispose()
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT", pool_pre_ping=True)
    try:
        with admin_engine.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :db_name AND pid <> pg_backend_pid()"
                ),
                {"db_name": db_name},
            )
            conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}"'))
    finally:
        admin_engine.dispose()


@pytest.fixture()
def isolated_pg():
    admin_url = _get_validated_test_postgres_url()
    db_name, engine, session_factory = _create_temp_pg_database(admin_url)
    try:
        yield engine, session_factory, db_name
    finally:
        _drop_temp_pg_database(admin_url, db_name, engine)


def _create_m1_schema_on_postgres(engine: Engine) -> None:
    """Create the exact historical M1 (7401072) PostgreSQL schema prior to migrations 005 & 006."""
    ddl_statements = [
        """
        CREATE TABLE restaurants (
            id SERIAL PRIMARY KEY,
            dataset_id VARCHAR(32) UNIQUE,
            name VARCHAR(150) NOT NULL UNIQUE,
            city VARCHAR(100) NOT NULL DEFAULT '',
            cuisine VARCHAR(100) NOT NULL DEFAULT '',
            cuisine_type VARCHAR(100) NOT NULL,
            description TEXT NOT NULL,
            location VARCHAR(150) NOT NULL,
            latitude DOUBLE PRECISION,
            longitude DOUBLE PRECISION,
            rating DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            opening_hours VARCHAR(50),
            is_open BOOLEAN NOT NULL DEFAULT TRUE,
            price_band INTEGER,
            delivery_time INTEGER,
            is_available BOOLEAN NOT NULL DEFAULT TRUE
        )
        """,
        """
        CREATE TABLE menu_items (
            id SERIAL PRIMARY KEY,
            dataset_id VARCHAR(32) UNIQUE,
            restaurant_id INTEGER NOT NULL REFERENCES restaurants(id) ON DELETE CASCADE,
            name VARCHAR(150) NOT NULL,
            description TEXT,
            category VARCHAR(100),
            veg_type VARCHAR(20) NOT NULL DEFAULT 'veg',
            jain_friendly BOOLEAN NOT NULL DEFAULT FALSE,
            spice_level INTEGER,
            allergens JSON NOT NULL DEFAULT '[]',
            price NUMERIC(10, 2) NOT NULL,
            prep_minutes INTEGER,
            rating DOUBLE PRECISION,
            is_vegetarian BOOLEAN NOT NULL DEFAULT TRUE,
            is_available BOOLEAN NOT NULL DEFAULT TRUE,
            CONSTRAINT ck_menu_item_price_non_negative CHECK (price >= 0)
        )
        """,
        """
        CREATE TABLE users (
            id SERIAL PRIMARY KEY,
            user_id VARCHAR(100) NOT NULL UNIQUE,
            email VARCHAR(255) UNIQUE,
            password_hash VARCHAR(255),
            delivery_address VARCHAR(300),
            city VARCHAR(100) NOT NULL DEFAULT '',
            diet VARCHAR(20) NOT NULL DEFAULT 'veg',
            allergens JSON NOT NULL DEFAULT '[]',
            default_budget NUMERIC(10, 2),
            is_eval BOOLEAN NOT NULL DEFAULT FALSE,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
            CONSTRAINT ck_user_diet CHECK (diet IN ('veg', 'nonveg', 'jain', 'eggetarian')),
            CONSTRAINT ck_user_default_budget_positive CHECK (default_budget IS NULL OR default_budget > 0)
        )
        """,
        """
        CREATE TABLE carts (
            id SERIAL PRIMARY KEY,
            user_id VARCHAR(100) NOT NULL UNIQUE,
            restaurant_id INTEGER REFERENCES restaurants(id) ON DELETE SET NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL
        )
        """,
        """
        CREATE TABLE cart_items (
            id SERIAL PRIMARY KEY,
            cart_id INTEGER NOT NULL REFERENCES carts(id) ON DELETE CASCADE,
            menu_item_id INTEGER NOT NULL REFERENCES menu_items(id) ON DELETE CASCADE,
            quantity INTEGER NOT NULL,
            unit_price NUMERIC(10, 2) NOT NULL,
            CONSTRAINT uq_cart_menu_item UNIQUE (cart_id, menu_item_id),
            CONSTRAINT ck_cart_item_quantity_positive CHECK (quantity > 0),
            CONSTRAINT ck_cart_item_price_non_negative CHECK (unit_price >= 0)
        )
        """,
        """
        CREATE TABLE orders (
            id SERIAL PRIMARY KEY,
            user_id VARCHAR(100) NOT NULL,
            restaurant_id INTEGER NOT NULL REFERENCES restaurants(id) ON DELETE RESTRICT,
            total_amount NUMERIC(10, 2) NOT NULL,
            order_status VARCHAR(16) NOT NULL,
            delivery_address VARCHAR(300) NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL,
            CONSTRAINT ck_order_total_non_negative CHECK (total_amount >= 0)
        )
        """,
        """
        CREATE TABLE order_items (
            id SERIAL PRIMARY KEY,
            order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
            menu_item_id INTEGER NOT NULL REFERENCES menu_items(id) ON DELETE RESTRICT,
            item_name VARCHAR(150) NOT NULL,
            quantity INTEGER NOT NULL,
            unit_price NUMERIC(10, 2) NOT NULL,
            CONSTRAINT ck_order_item_quantity_positive CHECK (quantity > 0),
            CONSTRAINT ck_order_item_price_non_negative CHECK (unit_price >= 0)
        )
        """,
        """
        CREATE TABLE chat_sessions (
            id SERIAL PRIMARY KEY,
            session_id VARCHAR(100) NOT NULL UNIQUE,
            user_id VARCHAR(100) NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL,
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
            pending_confirmation_token VARCHAR(100),
            pending_cart_fingerprint VARCHAR(64),
            pending_cart_snapshot JSON,
            pending_delivery_address VARCHAR(300),
            pending_created_at TIMESTAMP WITH TIME ZONE
        )
        """,
        """
        CREATE TABLE chat_messages (
            id SERIAL PRIMARY KEY,
            chat_session_id INTEGER NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
            role VARCHAR(20) NOT NULL,
            content TEXT NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL,
            CONSTRAINT ck_chat_message_role CHECK (role IN ('user', 'assistant'))
        )
        """,
        """
        CREATE TABLE schema_migrations (
            version VARCHAR(64) PRIMARY KEY,
            description VARCHAR(255) NOT NULL,
            applied_at VARCHAR(64) NOT NULL
        )
        """,
    ]
    now_iso = datetime.now(timezone.utc).isoformat()
    with engine.begin() as conn:
        for ddl in ddl_statements:
            conn.execute(text(ddl))
        for ver in (
            "001_official_dataset_schema",
            "002_sqlite_remove_legacy_constraints",
            "003_user_auth_profiles",
            "004_add_eggetarian_diet",
        ):
            conn.execute(
                text(
                    "INSERT INTO schema_migrations (version, description, applied_at) "
                    "VALUES (:v, :d, :t)"
                ),
                {"v": ver, "d": f"Historical M1 migration {ver}", "t": now_iso},
            )


def test_postgres_m1_to_current_migration_preserves_data(isolated_pg) -> None:
    engine, session_factory, _db_name = isolated_pg
    _create_m1_schema_on_postgres(engine)

    # Seed the historical M1 schema via raw SQL (before migration 007 added image_url!)
    restaurants_data = json.loads((REPO_ROOT / "dataset" / "restaurants.json").read_text(encoding="utf-8"))
    dishes_data = json.loads((REPO_ROOT / "dataset" / "dishes.json").read_text(encoding="utf-8"))
    rest_id_map: dict[str, int] = {}
    with engine.begin() as conn:
        pg_version = conn.execute(text("SELECT version()")).scalar()
        assert pg_version and "PostgreSQL" in pg_version
        for r in restaurants_data:
            rid = conn.execute(
                text(
                    "INSERT INTO restaurants "
                    "(dataset_id, name, city, cuisine, cuisine_type, description, location, latitude, longitude, rating, opening_hours, is_open, price_band, is_available) "
                    "VALUES (:did, :name, :city, :cuisine, :cuisine, :desc, :city, :lat, :lng, :rating, :hours, :is_open, :pb, :is_open) "
                    "RETURNING id"
                ),
                {
                    "did": r["id"],
                    "name": r["name"],
                    "city": r["city"],
                    "cuisine": r["cuisine"],
                    "desc": r["description"],
                    "lat": float(r["lat"]),
                    "lng": float(r["lng"]),
                    "rating": float(r["rating"]),
                    "hours": r["open_hours"],
                    "is_open": bool(r["is_open"]),
                    "pb": int(r["price_band"]),
                },
            ).scalar()
            rest_id_map[r["id"]] = int(rid)

        for d in dishes_data:
            conn.execute(
                text(
                    "INSERT INTO menu_items "
                    "(dataset_id, restaurant_id, name, veg_type, jain_friendly, spice_level, allergens, price, prep_minutes, rating, is_vegetarian, is_available) "
                    "VALUES (:did, :rid, :name, :vt, :jf, :sp, CAST(:alg AS json), :price, :prep, :rating, :is_veg, TRUE)"
                ),
                {
                    "did": d["id"],
                    "rid": rest_id_map[d["restaurant_id"]],
                    "name": d["name"],
                    "vt": d["veg_type"],
                    "jf": bool(d["jain_friendly"]),
                    "sp": int(d["spice_level"]),
                    "alg": json.dumps(list(d["allergens"])),
                    "price": float(d["price"]),
                    "prep": int(d["prep_minutes"]),
                    "rating": float(d["rating"]),
                    "is_veg": d["veg_type"] == "veg",
                },
            )

        r001_id = rest_id_map["R001"]
        d001_row = conn.execute(
            text("SELECT id, price FROM menu_items WHERE dataset_id = 'D0001'")
        ).fetchone()
        assert d001_row is not None
        d001_id, d001_price = int(d001_row[0]), float(d001_row[1])

    now = datetime(2026, 12, 20, 10, 0, 0, tzinfo=timezone.utc)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (user_id, email, password_hash, delivery_address, city, diet, allergens, default_budget, is_eval, created_at, updated_at) "
                "VALUES ('usr_m1_pg', 'm1pg@example.com', 'hash_placeholder', '12 MG Road, Bengaluru', 'Bengaluru', 'eggetarian', '[\"peanut\"]', 500, FALSE, :ts, :ts)"
            ),
            {"ts": now},
        )
        cart_id = conn.execute(
            text(
                "INSERT INTO carts (user_id, restaurant_id, created_at) "
                "VALUES ('usr_m1_pg', :rid, :ts) RETURNING id"
            ),
            {"rid": r001_id, "ts": now},
        ).scalar()
        conn.execute(
            text(
                "INSERT INTO cart_items (cart_id, menu_item_id, quantity, unit_price) "
                "VALUES (:cid, :did, 2, :price)"
            ),
            {"cid": cart_id, "did": d001_id, "price": d001_price},
        )
        order_id = conn.execute(
            text(
                "INSERT INTO orders (user_id, restaurant_id, total_amount, order_status, delivery_address, created_at) "
                "VALUES ('usr_m1_pg', :rid, :tot, 'CONFIRMED', '12 MG Road, Bengaluru', :ts) RETURNING id"
            ),
            {"rid": r001_id, "tot": d001_price * 2, "ts": now},
        ).scalar()
        conn.execute(
            text(
                "INSERT INTO order_items (order_id, menu_item_id, item_name, quantity, unit_price) "
                "VALUES (:oid, :did, 'Legacy Snapshot', 2, :price)"
            ),
            {"oid": order_id, "did": d001_id, "price": d001_price},
        )
        sess_id = conn.execute(
            text(
                "INSERT INTO chat_sessions (session_id, user_id, created_at, updated_at) "
                "VALUES ('sess_m1_pg', 'usr_m1_pg', :ts, :ts) RETURNING id"
            ),
            {"ts": now},
        ).scalar()
        conn.execute(
            text(
                "INSERT INTO chat_messages (chat_session_id, role, content, created_at) "
                "VALUES (:sid, 'user', 'Hello Genie', :ts)"
            ),
            {"sid": sess_id, "ts": now},
        )

    # Exact production startup sequence
    Base.metadata.create_all(bind=engine)
    applied = apply_migrations(engine)
    assert MIGRATION_VERSION_005 in applied
    assert MIGRATION_VERSION_006 in applied
    assert MIGRATION_VERSION_007 in applied
    assert MIGRATION_VERSION_008 in applied
    assert "009_allergy_acknowledgements" in applied

    # Verify migration 007 and 008 columns added cleanly on PostgreSQL
    user_cols = {c["name"] for c in inspect(engine).get_columns("users")}
    assert {"full_name", "latitude", "longitude", "food_preferences", "onboarding_completed", "onboarding_step"}.issubset(user_cols)
    assert "image_url" in {c["name"] for c in inspect(engine).get_columns("restaurants")}
    menu_item_cols = {c["name"] for c in inspect(engine).get_columns("menu_items")}
    assert {"image_url", "allergens_verified"}.issubset(menu_item_cols)

    # Re-running migrations must be a no-op
    assert apply_migrations(engine) == []

    tables = set(inspect(engine).get_table_names())
    assert {"order_previews", "order_status_history", "allergy_acknowledgements"}.issubset(tables)

    with engine.begin() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM restaurants")).scalar() == 120
        assert conn.execute(text("SELECT COUNT(*) FROM menu_items")).scalar() == 3000
        assert conn.execute(text("SELECT COUNT(*) FROM users WHERE user_id = 'usr_m1_pg'")).scalar() == 1
        assert conn.execute(text("SELECT COUNT(*) FROM cart_items")).scalar() == 1
        assert conn.execute(text("SELECT COUNT(*) FROM chat_sessions")).scalar() == 1
        assert conn.execute(text("SELECT COUNT(*) FROM chat_messages")).scalar() == 1

        row = conn.execute(
            text("SELECT order_status, status_updated_at FROM orders WHERE id = :oid"),
            {"oid": order_id},
        ).fetchone()
        assert row is not None
        assert row[0] == "ACCEPTED"
        assert row[1] is not None

        hist_count = conn.execute(
            text("SELECT COUNT(*) FROM order_status_history WHERE order_id = :oid"),
            {"oid": order_id},
        ).scalar()
        assert hist_count == 1

        # Verify SERIAL sequence works after migration
        new_hist_id = conn.execute(
            text(
                "INSERT INTO order_status_history (order_id, status, previous_status, note, transitioned_at) "
                "VALUES (:oid, 'PREPARING', 'ACCEPTED', 'Sequence check', :ts) RETURNING id"
            ),
            {"oid": order_id, "ts": datetime.now(timezone.utc)},
        ).scalar()
        assert new_hist_id is not None and new_hist_id > 1


def test_postgres_concurrent_checkout_and_invalidations(isolated_pg) -> None:
    engine, session_factory, _db_name = isolated_pg
    Base.metadata.create_all(bind=engine)
    apply_migrations(engine)

    with session_factory() as s:
        seed_database(s)
        d001 = s.scalar(select(MenuItem).where(MenuItem.dataset_id == "D0001"))
        d002 = s.scalar(select(MenuItem).where(MenuItem.dataset_id == "D0002"))
        assert d001 is not None and d002 is not None
        d001_id, d002_id, d001_price = d001.id, d002.id, float(d001.price)
        rest_id = d001.restaurant_id

    uid = "usr_pg_conc_checkout"
    uid2 = "usr_pg_two_confs"
    uid3 = "usr_pg_invalidations"
    with session_factory() as s:
        s.add_all(
            [
                User(user_id=uid, diet="nonveg", allergens=[]),
                User(user_id=uid2, diet="nonveg", allergens=[]),
                User(user_id=uid3, diet="nonveg", allergens=[]),
            ]
        )
        s.commit()

    with session_factory() as s:
        cart_service.add_item_to_cart(
            s,
            AddCartItemRequest(menu_item_id=d001_id, quantity=2),
            authenticated_user_id=uid,
        )
        preview = order_service.preview_order(
            s, uid, OrderPreviewRequest(delivery_address="42 MG Road, Bengaluru")
        )
        conf_id = preview.confirmation_id

    # 6 synchronized concurrent checkout requests with separate PG connections
    workers = 6
    barrier = threading.Barrier(workers)

    def attempt_place(_idx: int):
        with session_factory() as s:
            barrier.wait(timeout=10)
            try:
                order = order_service.create_order_from_preview(
                    s, uid, CreateOrderRequest(confirmation_id=conf_id)
                )
                return ("ok", order.id)
            except ConflictError as exc:
                return ("conflict", str(exc))

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(attempt_place, range(workers)))

    oks = [r for r in results if r[0] == "ok"]
    conflicts = [r for r in results if r[0] == "conflict"]
    assert len(oks) == 1, f"Expected exactly 1 order, got {results}"
    assert len(conflicts) == workers - 1

    with session_factory() as s:
        orders = list(s.scalars(select(Order).where(Order.user_id == uid)).all())
        assert len(orders) == 1
        assert len(list(s.scalars(select(OrderItem).where(OrderItem.order_id == orders[0].id)).all())) == 1
        cart = s.scalar(select(Cart).where(Cart.user_id == uid))
        assert cart is not None and cart.restaurant_id is None
        used_preview = s.scalar(select(OrderPreview).where(OrderPreview.confirmation_id == conf_id))
        assert used_preview is not None and used_preview.order_id == orders[0].id

    # Test two different confirmation IDs for same cart -> only 1 succeeds
    with session_factory() as s:
        cart_service.add_item_to_cart(
            s,
            AddCartItemRequest(menu_item_id=d001_id, quantity=1),
            authenticated_user_id=uid2,
        )
        p1 = order_service.preview_order(s, uid2, OrderPreviewRequest(delivery_address="10 Indiranagar, Bengaluru"))
        p2 = order_service.preview_order(s, uid2, OrderPreviewRequest(delivery_address="10 Indiranagar, Bengaluru"))

    b2 = threading.Barrier(2)

    def place_specific(cid: str):
        with session_factory() as s:
            b2.wait(timeout=10)
            try:
                return ("ok", order_service.create_order_from_preview(s, uid2, CreateOrderRequest(confirmation_id=cid)).id)
            except (ConflictError, Exception) as exc:
                return ("err", str(exc))

    with ThreadPoolExecutor(max_workers=2) as pool:
        r2 = list(pool.map(place_specific, [p1.confirmation_id, p2.confirmation_id]))
    assert sum(1 for k, _ in r2 if k == "ok") == 1

    # Invalidations & rollback checks
    with session_factory() as s:
        cart_service.add_item_to_cart(s, AddCartItemRequest(menu_item_id=d001_id, quantity=1), authenticated_user_id=uid3)
        p_addr = order_service.preview_order(s, uid3, OrderPreviewRequest(delivery_address="11 Church St, Bengaluru"))

    with session_factory() as s:
        s.add(User(user_id="other_user", diet="nonveg", allergens=[]))
        s.commit()

        with pytest.raises(ForbiddenError):
            order_service.create_order_from_preview(
                s,
                "other_user",
                CreateOrderRequest(confirmation_id=p_addr.confirmation_id),
            )
        # Verify cross-user rejection left preview unused and created no orders
        still_unused_cross = s.scalar(
            select(OrderPreview).where(OrderPreview.confirmation_id == p_addr.confirmation_id)
        )
        assert still_unused_cross is not None
        assert still_unused_cross.used_at is None
        assert still_unused_cross.order_id is None
        assert s.scalar(select(Order).where(Order.user_id == "other_user")) is None
        assert s.scalar(select(Order).where(Order.user_id == uid3)) is None

        with pytest.raises(ConflictError):
            order_service.create_order_from_preview(
                s,
                uid3,
                CreateOrderRequest(confirmation_id=p_addr.confirmation_id, delivery_address="99 Different Rd, Bengaluru"),
            )
        # Verify rollback left confirmation unused!
        still_unused = s.scalar(select(OrderPreview).where(OrderPreview.confirmation_id == p_addr.confirmation_id))
        assert still_unused is not None and still_unused.used_at is None and still_unused.order_id is None

        # Price change invalidates and rolls back claim
        item = s.get(MenuItem, d001_id)
        assert item is not None
        item.price = d001_price + 25.0
        s.commit()
        with pytest.raises(ConflictError):
            order_service.create_order_from_preview(s, uid3, CreateOrderRequest(confirmation_id=p_addr.confirmation_id))
        item = s.get(MenuItem, d001_id)
        item.price = d001_price
        s.commit()

        # Expired confirmation rejected
        p_exp = order_service.preview_order(
            s,
            uid3,
            OrderPreviewRequest(delivery_address="11 Church St, Bengaluru"),
            now=datetime.now(timezone.utc) - timedelta(hours=2),
        )
        with pytest.raises(ConflictError):
            order_service.create_order_from_preview(s, uid3, CreateOrderRequest(confirmation_id=p_exp.confirmation_id))

        # Closed restaurant rejected and rolled back
        rest = s.get(Restaurant, rest_id)
        assert rest is not None
        rest.is_open = False
        s.commit()
        with pytest.raises(ConflictError):
            order_service.create_order_from_preview(s, uid3, CreateOrderRequest(confirmation_id=p_addr.confirmation_id))
        rest = s.get(Restaurant, rest_id)
        rest.is_open = True
        s.commit()

        # Unavailable dish rejected
        item2 = s.get(MenuItem, d002_id)
        assert item2 is not None
        orig_avail = item2.is_available
        item = s.get(MenuItem, d001_id)
        item.is_available = False
        s.commit()
        with pytest.raises(ConflictError):
            order_service.create_order_from_preview(s, uid3, CreateOrderRequest(confirmation_id=p_addr.confirmation_id))
        item = s.get(MenuItem, d001_id)
        item.is_available = orig_avail
        s.commit()


def test_postgres_concurrent_cart_operations(isolated_pg) -> None:
    engine, session_factory, _db_name = isolated_pg
    Base.metadata.create_all(bind=engine)
    apply_migrations(engine)

    with session_factory() as s:
        seed_database(s)
        r1_items = list(
            s.scalars(select(MenuItem).join(Restaurant).where(Restaurant.dataset_id == "R001").order_by(MenuItem.id)).all()
        )
        r2_item = s.scalar(select(MenuItem).join(Restaurant).where(Restaurant.dataset_id == "R002"))
        assert len(r1_items) >= 6 and r2_item is not None
        item_ids_r1 = [i.id for i in r1_items[:6]]
        r2_item_id = r2_item.id

    uid_same = "usr_pg_cart_same"
    uid_diff = "usr_pg_cart_diff"
    uid_mix = "usr_pg_cart_mix"
    with session_factory() as s:
        s.add_all(
            [
                User(user_id=uid_same, diet="nonveg", allergens=[]),
                User(user_id=uid_diff, diet="nonveg", allergens=[]),
                User(user_id=uid_mix, diet="nonveg", allergens=[]),
            ]
        )
        s.commit()

    # 1) 6 concurrent adds of qty 2 to SAME dish -> exactly 1 row, qty 12
    barrier = threading.Barrier(6)

    def add_same(_idx: int):
        with session_factory() as s:
            barrier.wait(timeout=10)
            return cart_service.add_item_to_cart(
                s,
                AddCartItemRequest(menu_item_id=item_ids_r1[0], quantity=2),
                authenticated_user_id=uid_same,
            )

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(add_same, range(6)))

    with session_factory() as s:
        carts = list(s.scalars(select(Cart).where(Cart.user_id == uid_same)).all())
        assert len(carts) == 1
        rows = list(s.scalars(select(CartItem).where(CartItem.cart_id == carts[0].id)).all())
        assert len(rows) == 1
        assert rows[0].quantity == 12

    # 2) Concurrent initial cart creation with 6 different dishes from same restaurant
    b_diff = threading.Barrier(6)

    def add_diff(idx: int):
        with session_factory() as s:
            b_diff.wait(timeout=10)
            return cart_service.add_item_to_cart(
                s,
                AddCartItemRequest(menu_item_id=item_ids_r1[idx], quantity=1),
                authenticated_user_id=uid_diff,
            )

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(add_diff, range(6)))

    with session_factory() as s:
        cart = s.scalar(select(Cart).where(Cart.user_id == uid_diff))
        assert cart is not None
        rows = list(s.scalars(select(CartItem).where(CartItem.cart_id == cart.id)).all())
        assert len(rows) == 6

    # 3) Concurrent additions from DIFFERENT restaurants BOTH succeed safely in unified cart
    b_mix = threading.Barrier(2)

    def add_mixed(mid: int):
        with session_factory() as s:
            b_mix.wait(timeout=10)
            cart_service.add_item_to_cart(
                s,
                AddCartItemRequest(menu_item_id=mid, quantity=1),
                authenticated_user_id=uid_mix,
            )
            return "ok"

    with ThreadPoolExecutor(max_workers=2) as pool:
        mix_res = list(pool.map(add_mixed, [item_ids_r1[0], r2_item_id]))

    assert mix_res == ["ok", "ok"]
    with session_factory() as s:
        mix_cart = cart_service.get_cart(s, uid_mix)
        assert mix_cart.restaurant_count == 2
        assert mix_cart.is_multi_restaurant is True
        assert mix_cart.restaurant_id is None
        assert len(mix_cart.items) == 2


def test_postgres_api_end_to_end_journey(isolated_pg) -> None:
    engine, session_factory, _db_name = isolated_pg
    Base.metadata.create_all(bind=engine)
    apply_migrations(engine)
    with session_factory() as s:
        seed_database(s)

    def _override_db():
        with session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = _override_db
    try:
        client = TestClient(app)

        reg = client.post(
            "/api/auth/register",
            json={
                "email": "pg_api@example.com",
                "password": "StrongPassword!123",
                "city": "Bengaluru",
                "diet": "eggetarian",
                "allergens": ["peanut"],
                "default_budget": 800,
                "delivery_address": "12 MG Road, Bengaluru",
            },
        )
        assert reg.status_code == 201
        token = reg.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        assert client.post("/api/auth/login", json={"email": "pg_api@example.com", "password": "StrongPassword!123"}).status_code == 200
        rests_resp = client.get("/api/restaurants", headers=headers)
        assert rests_resp.status_code == 200
        rests = rests_resp.json()
        assert len(rests) > 0

        hits_resp = client.get(
            "/api/restaurants/food-search",
            headers=headers,
            params={"query": "Egg Fried Rice"},
        )
        assert hits_resp.status_code == 200
        hits = hits_resp.json()
        assert hits["count"] > 0

        open_rest = next(r for r in rests if r["is_open"] and r["is_available"])
        menu_resp = client.get(f"/api/restaurants/{open_rest['id']}/menu", headers=headers)
        assert menu_resp.status_code == 200
        menu = menu_resp.json()
        d1 = next(
            i
            for i in menu
            if i["is_available"]
            and i["veg_type"] in {"veg", "egg"}
            and "peanut" not in [a.lower() for a in (i.get("allergens") or [])]
        )

        # Verify selected dish safety metadata directly in PostgreSQL before adding to cart
        with session_factory() as verify_s:
            db_item = verify_s.get(MenuItem, d1["id"])
            assert db_item is not None
            assert db_item.restaurant_id == open_rest["id"]
            assert db_item.veg_type in {"veg", "egg"}
            assert "peanut" not in [a.lower() for a in (db_item.allergens or [])]
            assert db_item.allergens_verified is True

        added = client.post("/api/cart/items", headers=headers, json={"menu_item_id": d1["id"], "quantity": 2})
        assert added.status_code == 201, (
            f"Expected HTTP 201 adding safe item {d1['id']}, got {added.status_code}: {added.text}"
        )
        ci_id = added.json()["items"][0]["id"]
        assert client.patch(f"/api/cart/items/{ci_id}", headers=headers, json={"quantity": 3}).status_code == 200

        prev = client.post("/api/orders/preview", headers=headers, json={"delivery_address": "12 MG Road, Bengaluru"})
        assert prev.status_code == 200
        placed = client.post("/api/orders", headers=headers, json={"confirmation_id": prev.json()["confirmation_id"]})
        assert placed.status_code == 201
        oid = placed.json()["id"]
        assert placed.json()["order_status"] == OrderStatus.PLACED.value

        history = client.get("/api/orders/me", headers=headers).json()
        assert len(history) == 1 and history[0]["id"] == oid
        assert len(history[0]["status_history"]) >= 1

        cancelled = client.post(f"/api/orders/{oid}/cancel", headers=headers)
        assert cancelled.status_code == 200
        assert cancelled.json()["order_status"] == OrderStatus.CANCELLED.value
    finally:
        app.dependency_overrides.clear()


def test_postgres_migration_009_and_allergy_acknowledgement_hardening(isolated_pg) -> None:
    """Verify clean migration 009, idempotency, lifecycle, expiry, cross-user & concurrent token consumption on PG."""
    engine, session_factory, _db_name = isolated_pg

    # 1. Clean PostgreSQL database migration + idempotent re-execution
    Base.metadata.create_all(bind=engine)
    applied = apply_migrations(engine)
    assert "009_allergy_acknowledgements" in applied
    assert apply_migrations(engine) == []

    inspector = inspect(engine)
    assert "allergy_acknowledgements" in set(inspector.get_table_names())
    ack_cols = {c["name"] for c in inspector.get_columns("allergy_acknowledgements")}
    assert {
        "id",
        "token",
        "user_id",
        "menu_item_id",
        "quantity",
        "matched_allergens",
        "cart_fingerprint",
        "purpose",
        "created_at",
        "expires_at",
        "acknowledged_at",
        "used_at",
    }.issubset(ack_cols)

    # Seed isolated restaurant + verified peanut dish
    with session_factory() as db:
        rest = Restaurant(
            dataset_id="R909",
            name="PG Allergy Test Kitchen",
            city="Bengaluru",
            cuisine="South Indian",
            cuisine_type="South Indian",
            description="Isolated PG test restaurant",
            location="Bengaluru",
            latitude=12.9716,
            longitude=77.5946,
            rating=4.5,
            is_open=True,
            is_available=True,
        )
        db.add(rest)
        db.flush()
        peanut_item = MenuItem(
            dataset_id=None,
            restaurant_id=rest.id,
            name="Peanut Chikki",
            veg_type="veg",
            jain_friendly=True,
            allergens=["peanut"],
            allergens_verified=True,
            price=120.0,
            prep_minutes=5,
            is_vegetarian=True,
            is_available=True,
        )
        db.add(peanut_item)
        db.commit()
        peanut_item_id = peanut_item.id

    def _override_get_db():
        with session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = _override_get_db
    try:
        client = TestClient(app)
        tok_a_jwt = client.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500},
        ).json()["token"]
        tok_b_jwt = client.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500},
        ).json()["token"]
        headers_a = {"Authorization": f"Bearer {tok_a_jwt}"}
        headers_b = {"Authorization": f"Bearer {tok_b_jwt}"}
        uid_a = client.get("/api/users/me", headers=headers_a).json()["user_id"]

        # 2. Allergy acknowledgement creation
        warn = client.post(
            "/api/cart/items",
            headers=headers_a,
            json={"menu_item_id": peanut_item_id, "quantity": 1},
        )
        assert warn.status_code == 409
        warn_body = warn.json()
        assert warn_body["requires_allergy_acknowledgement"] is True
        ack_token = warn_body["acknowledgement_token"]
        assert ack_token.startswith("aa_")

        # 3. Cross-user confirmation rejection
        cross_resp = client.post(
            f"/api/cart/allergy-acknowledgements/{ack_token}/confirm",
            headers=headers_b,
        )
        assert cross_resp.status_code == 403

        # 4. Correct-user confirmation
        conf_resp = client.post(
            f"/api/cart/allergy-acknowledgements/{ack_token}/confirm",
            headers=headers_a,
        )
        assert conf_resp.status_code == 200
        assert conf_resp.json()["acknowledged"] is True

        # 5. Concurrent token-consumption protection (SELECT ... FOR UPDATE)
        barrier = threading.Barrier(2)

        def _consume_token() -> tuple[str, str | None]:
            barrier.wait()
            with session_factory() as thread_db:
                try:
                    cart_service.add_item_to_cart(
                        db=thread_db,
                        payload=AddCartItemRequest(
                            menu_item_id=peanut_item_id,
                            quantity=1,
                            allergy_acknowledgement_token=ack_token,
                        ),
                        authenticated_user_id=uid_a,
                    )
                    return ("ok", None)
                except ConflictError as exc:
                    thread_db.rollback()
                    return ("conflict", exc.message)

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda _i: _consume_token(), range(2)))

        statuses = sorted(o[0] for o in outcomes)
        assert statuses == ["conflict", "ok"], f"Expected exactly one winner, got: {outcomes}"

        # 6. Single-use token enforcement (cart quantity must remain 1, reuse fails with 409)
        cart_state = client.get("/api/cart/me", headers=headers_a).json()
        assert cart_state["item_count"] == 1
        assert cart_state["items"][0]["quantity"] == 1

        reuse_resp = client.post(
            "/api/cart/items",
            headers=headers_a,
            json={
                "menu_item_id": peanut_item_id,
                "quantity": 1,
                "allergy_acknowledgement_token": ack_token,
            },
        )
        assert reuse_resp.status_code == 409

        # 7. Expired-token rejection (both confirm & use fail with 409)
        warn_exp = client.post(
            "/api/cart/items",
            headers=headers_b,
            json={"menu_item_id": peanut_item_id, "quantity": 1},
        )
        assert warn_exp.status_code == 409
        exp_token = warn_exp.json()["acknowledgement_token"]
        with session_factory() as db:
            ack_row = db.scalar(
                select(AllergyAcknowledgement).where(AllergyAcknowledgement.token == exp_token)
            )
            assert ack_row is not None
            ack_row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
            db.commit()

        exp_confirm = client.post(
            f"/api/cart/allergy-acknowledgements/{exp_token}/confirm",
            headers=headers_b,
        )
        assert exp_confirm.status_code == 409

        # Even if previously confirmed before expiry, expired token cannot be consumed
        with session_factory() as db:
            ack_row = db.scalar(
                select(AllergyAcknowledgement).where(AllergyAcknowledgement.token == exp_token)
            )
            assert ack_row is not None
            ack_row.acknowledged_at = datetime.now(timezone.utc) - timedelta(minutes=5)
            db.commit()

        exp_use = client.post(
            "/api/cart/items",
            headers=headers_b,
            json={
                "menu_item_id": peanut_item_id,
                "quantity": 1,
                "allergy_acknowledgement_token": exp_token,
            },
        )
        assert exp_use.status_code == 409
    finally:
        app.dependency_overrides.clear()


def test_postgres_concurrent_update_and_remove_cart_item_serialization(isolated_pg) -> None:
    """Concurrent update_cart_item + remove_cart_item serialize via parent Cart lock without deadlocks or stale acks."""
    engine, session_factory, _db_name = isolated_pg
    Base.metadata.create_all(bind=engine)
    apply_migrations(engine)

    with session_factory() as db:
        rest = Restaurant(
            dataset_id="R915",
            name="PG Lock Order Kitchen",
            city="Bengaluru",
            cuisine="South Indian",
            cuisine_type="South Indian",
            description="Concurrent cart mutation test restaurant",
            location="Bengaluru",
            latitude=12.9716,
            longitude=77.5946,
            rating=4.5,
            is_open=True,
            is_available=True,
        )
        db.add(rest)
        db.flush()
        safe_item = MenuItem(
            dataset_id=None,
            restaurant_id=rest.id,
            name="Idli Sambar",
            veg_type="veg",
            jain_friendly=True,
            allergens=[],
            allergens_verified=True,
            price=150.0,
            prep_minutes=10,
            is_vegetarian=True,
            is_available=True,
        )
        peanut_item = MenuItem(
            dataset_id=None,
            restaurant_id=rest.id,
            name="Peanut Chikki",
            veg_type="veg",
            jain_friendly=True,
            allergens=["peanut"],
            allergens_verified=True,
            price=120.0,
            prep_minutes=5,
            is_vegetarian=True,
            is_available=True,
        )
        db.add_all([safe_item, peanut_item])
        db.commit()
        safe_item_id = safe_item.id
        peanut_item_id = peanut_item.id

    def _override_get_db():
        with session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = _override_get_db
    try:
        client = TestClient(app)
        jwt_tok = client.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 1000},
        ).json()["token"]
        headers = {"Authorization": f"Bearer {jwt_tok}"}
        uid = client.get("/api/users/me", headers=headers).json()["user_id"]

        # Seed cart: [safe_item x1, peanut_item x1 (explicitly acknowledged)]
        safe_add = client.post(
            "/api/cart/items",
            headers=headers,
            json={"menu_item_id": safe_item_id, "quantity": 1},
        )
        assert safe_add.status_code == 201
        safe_ci_id = safe_add.json()["items"][0]["id"]

        warn_add = client.post(
            "/api/cart/items",
            headers=headers,
            json={"menu_item_id": peanut_item_id, "quantity": 1},
        )
        assert warn_add.status_code == 409
        tok_add = warn_add.json()["acknowledgement_token"]
        assert client.post(f"/api/cart/allergy-acknowledgements/{tok_add}/confirm", headers=headers).status_code == 200
        peanut_add = client.post(
            "/api/cart/items",
            headers=headers,
            json={
                "menu_item_id": peanut_item_id,
                "quantity": 1,
                "allergy_acknowledgement_token": tok_add,
            },
        )
        assert peanut_add.status_code == 201
        peanut_ci_id = next(i["id"] for i in peanut_add.json()["items"] if i["menu_item_id"] == peanut_item_id)

        # Obtain and confirm a cart_update token for peanut_item qty 1 -> 2 against [safe x1, peanut x1]
        warn_upd = client.patch(
            f"/api/cart/items/{peanut_ci_id}",
            headers=headers,
            json={"quantity": 2},
        )
        assert warn_upd.status_code == 409
        assert warn_upd.json()["purpose"] == "cart_update"
        tok_upd = warn_upd.json()["acknowledgement_token"]
        assert client.post(f"/api/cart/allergy-acknowledgements/{tok_upd}/confirm", headers=headers).status_code == 200

        # Run update_cart_item(peanut -> 2) and remove_cart_item(safe) concurrently under parent Cart lock
        barrier = threading.Barrier(2)

        def _do_update() -> tuple[str, str, str | None]:
            barrier.wait()
            with session_factory() as tdb:
                try:
                    cart_service.update_cart_item(
                        db=tdb,
                        cart_item_id=peanut_ci_id,
                        payload=UpdateCartItemRequest(
                            quantity=2,
                            allergy_acknowledgement_token=tok_upd,
                        ),
                        authenticated_user_id=uid,
                    )
                    return ("update", "ok", None)
                except ConflictError as exc:
                    tdb.rollback()
                    return ("update", "conflict", exc.message)

        def _do_remove() -> tuple[str, str, str | None]:
            barrier.wait()
            with session_factory() as tdb:
                try:
                    cart_service.remove_cart_item(
                        db=tdb,
                        cart_item_id=safe_ci_id,
                        user_id=uid,
                    )
                    return ("remove", "ok", None)
                except ConflictError as exc:
                    tdb.rollback()
                    return ("remove", "conflict", exc.message)

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_upd = pool.submit(_do_update)
            f_rem = pool.submit(_do_remove)
            res_upd = f_upd.result(timeout=15)
            res_rem = f_rem.result(timeout=15)

        assert res_rem[1] == "ok", f"remove_cart_item unexpectedly failed: {res_rem}"
        assert res_upd[1] in {"ok", "conflict"}, f"unexpected update outcome: {res_upd}"

        # Final cart state and totals must be strictly consistent with the winning serialization
        final_cart = client.get("/api/cart/me", headers=headers).json()
        assert len(final_cart["items"]) == 1
        remaining = final_cart["items"][0]
        assert remaining["menu_item_id"] == peanut_item_id
        if res_upd[1] == "ok":
            # Serialization A: update committed before remove -> [peanut x2]
            assert remaining["quantity"] == 2
            assert final_cart["item_count"] == 2
            assert final_cart["total_amount"] == 240.0
        else:
            # Serialization B: remove committed before update -> [peanut x1]
            assert remaining["quantity"] == 1
            assert final_cart["item_count"] == 1
            assert final_cart["total_amount"] == 120.0

        # Neither old token may be reused or authorize checkout on the changed cart fingerprint
        reuse_upd = client.patch(
            f"/api/cart/items/{peanut_ci_id}",
            headers=headers,
            json={"quantity": 2, "allergy_acknowledgement_token": tok_upd},
        )
        assert reuse_upd.status_code == 409

        prev = client.post(
            "/api/orders/preview",
            headers=headers,
            json={"delivery_address": "12 MG Road, Bengaluru"},
        )
        assert prev.status_code == 409
        assert prev.json().get("requires_allergy_acknowledgement") is True
    finally:
        app.dependency_overrides.clear()


def test_postgres_migration_010_multi_restaurant_checkouts(isolated_pg) -> None:
    """Verify migration 010 upgrade from pre-010 schema, FK, indexes, idempotency, and order preservation."""
    engine, session_factory, _db_name = isolated_pg

    # 1. Start from realistic pre-010 PostgreSQL schema containing an existing order
    Base.metadata.create_all(bind=engine)
    now_iso = datetime.now(timezone.utc).isoformat()
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE orders DROP COLUMN IF EXISTS checkout_id CASCADE"))
        conn.execute(text("DROP TABLE IF EXISTS checkouts"))
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "version VARCHAR(64) PRIMARY KEY, "
                "description VARCHAR(255) NOT NULL, "
                "applied_at VARCHAR(64) NOT NULL"
                ")"
            )
        )
        for version, description, _fn in MIGRATIONS:
            if version == "010_multi_restaurant_checkouts":
                continue
            conn.execute(
                text(
                    "INSERT INTO schema_migrations (version, description, applied_at) "
                    "VALUES (:version, :description, :applied_at) "
                    "ON CONFLICT (version) DO NOTHING"
                ),
                {"version": version, "description": description, "applied_at": now_iso},
            )

    with engine.begin() as conn:
        rest_id = conn.execute(
            text(
                "INSERT INTO restaurants "
                "(dataset_id, name, city, cuisine, cuisine_type, description, location, "
                "latitude, longitude, rating, is_open, is_available) "
                "VALUES ('R910', 'PG Migration 010 Kitchen', 'Bengaluru', 'North Indian', "
                "'North Indian', 'Pre-010 migration test restaurant', 'Bengaluru', "
                "12.9716, 77.5946, 4.4, true, true) RETURNING id"
            )
        ).scalar_one()
        item_id = conn.execute(
            text(
                "INSERT INTO menu_items "
                "(restaurant_id, name, veg_type, jain_friendly, allergens, allergens_verified, "
                "price, prep_minutes, is_vegetarian, is_available) "
                "VALUES (:rid, 'Legacy Dal Tadka', 'veg', true, '[]', true, "
                "220.00, 15, true, true) RETURNING id"
            ),
            {"rid": rest_id},
        ).scalar_one()
        legacy_order_id = conn.execute(
            text(
                "INSERT INTO orders "
                "(user_id, restaurant_id, total_amount, order_status, delivery_address, created_at) "
                "VALUES ('legacy-user-010', :rid, 220.00, 'PLACED', '42 Indiranagar, Bengaluru', NOW()) "
                "RETURNING id"
            ),
            {"rid": rest_id},
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO order_items (order_id, menu_item_id, item_name, quantity, unit_price) "
                "VALUES (:oid, :mid, 'Legacy Dal Tadka', 1, 220.00)"
            ),
            {"oid": legacy_order_id, "mid": item_id},
        )

    pre_inspector = inspect(engine)
    assert "checkouts" not in set(pre_inspector.get_table_names())
    assert "checkout_id" not in {c["name"] for c in pre_inspector.get_columns("orders")}

    # 2. Apply migration 010
    newly_applied = apply_migrations(engine)
    assert newly_applied == ["010_multi_restaurant_checkouts"]

    # 3. Verify checkouts table and columns exist
    inspector = inspect(engine)
    assert "checkouts" in set(inspector.get_table_names())
    checkout_cols = {c["name"] for c in inspector.get_columns("checkouts")}
    assert {
        "id",
        "checkout_ref",
        "user_id",
        "delivery_address",
        "subtotal_amount",
        "delivery_fee",
        "tax_amount",
        "total_amount",
        "confirmation_id",
        "created_at",
    }.issubset(checkout_cols)

    # 4. Verify orders.checkout_id exists, is nullable, and FK references checkouts.id ON DELETE SET NULL
    order_cols_by_name = {c["name"]: c for c in inspector.get_columns("orders")}
    assert "checkout_id" in order_cols_by_name
    assert order_cols_by_name["checkout_id"]["nullable"] is True

    fks = inspector.get_foreign_keys("orders")
    checkout_fks = [
        fk
        for fk in fks
        if fk.get("constrained_columns") == ["checkout_id"]
        and fk.get("referred_table") == "checkouts"
        and fk.get("referred_columns") == ["id"]
    ]
    assert len(checkout_fks) == 1
    assert (checkout_fks[0].get("options") or {}).get("ondelete", "").upper() == "SET NULL"

    # 5. Verify indexes exist
    checkout_indexes = {idx["name"]: idx["column_names"] for idx in inspector.get_indexes("checkouts")}
    assert checkout_indexes.get("ix_checkouts_user_id") == ["user_id"]
    order_indexes = {idx["name"]: idx["column_names"] for idx in inspector.get_indexes("orders")}
    assert order_indexes.get("ix_orders_checkout_id") == ["checkout_id"]

    # 6. Verify migration idempotency (both registry re-run and direct DDL re-run)
    assert apply_migrations(engine) == []
    _apply_010_multi_restaurant_checkouts(engine)

    # 7. Verify existing pre-010 order and its line item remain completely intact
    with session_factory() as db:
        legacy_order = db.get(Order, legacy_order_id)
        assert legacy_order is not None
        assert legacy_order.user_id == "legacy-user-010"
        assert legacy_order.restaurant_id == rest_id
        assert legacy_order.checkout_id is None
        assert float(legacy_order.total_amount) == 220.0
        assert legacy_order.order_status == OrderStatus.PLACED
        assert legacy_order.delivery_address == "42 Indiranagar, Bengaluru"
        assert len(legacy_order.items) == 1
        assert legacy_order.items[0].item_name == "Legacy Dal Tadka"
        assert legacy_order.items[0].quantity == 1

        # 8. Verify ORM write + ON DELETE SET NULL FK enforcement on PostgreSQL
        chk = Checkout(
            checkout_ref="chk_pg_mig010_test",
            user_id="legacy-user-010",
            delivery_address="42 Indiranagar, Bengaluru",
            subtotal_amount=220.0,
            delivery_fee=0.0,
            tax_amount=0.0,
            total_amount=220.0,
            confirmation_id="conf_pg_mig010_test",
        )
        db.add(chk)
        db.flush()
        linked_order = Order(
            user_id="legacy-user-010",
            restaurant_id=rest_id,
            checkout_id=chk.id,
            total_amount=220.0,
            order_status=OrderStatus.PLACED,
            delivery_address="42 Indiranagar, Bengaluru",
        )
        db.add(linked_order)
        db.commit()
        linked_order_id = linked_order.id
        chk_id = chk.id

    with engine.begin() as conn:
        conn.execute(text("DELETE FROM checkouts WHERE id = :cid"), {"cid": chk_id})

    with session_factory() as db:
        reloaded = db.get(Order, linked_order_id)
        assert reloaded is not None
        assert reloaded.checkout_id is None
