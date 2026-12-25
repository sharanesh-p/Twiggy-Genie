"""Non-destructive, versioned schema migrations compatible with SQLite and PostgreSQL."""

from datetime import datetime, timezone
import logging

from sqlalchemy import Engine, inspect, text

logger = logging.getLogger(__name__)

MIGRATION_VERSION_001 = "001_official_dataset_schema"
MIGRATION_VERSION_002 = "002_sqlite_remove_legacy_constraints"
MIGRATION_VERSION_003 = "003_user_auth_profiles"
MIGRATION_VERSION_004 = "004_add_eggetarian_diet"
MIGRATION_VERSION_005 = "005_m2_order_lifecycle_and_previews"
MIGRATION_VERSION_006 = "006_m2_hardening_constraints"
MIGRATION_VERSION_007 = "007_onboarding_preferences_and_images"
MIGRATION_VERSION_008 = "008_menu_item_allergen_verification"


def _apply_001_official_dataset_schema(engine: Engine) -> None:
    """Safely extend restaurants and menu_items without dropping tables or losing rows."""
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    dialect = engine.dialect.name

    with engine.begin() as conn:
        if "restaurants" in tables:
            existing_rest_cols = {c["name"] for c in inspector.get_columns("restaurants")}
            added_rest_is_open = False
            rest_additions = [
                ("dataset_id", "VARCHAR(32)"),
                ("city", "VARCHAR(100) NOT NULL DEFAULT ''"),
                ("cuisine", "VARCHAR(100) NOT NULL DEFAULT ''"),
                ("latitude", "FLOAT"),
                ("longitude", "FLOAT"),
                ("opening_hours", "VARCHAR(50)"),
                ("is_open", "BOOLEAN NOT NULL DEFAULT TRUE"),
                ("price_band", "INTEGER"),
            ]
            for col_name, col_def in rest_additions:
                if col_name not in existing_rest_cols:
                    conn.execute(text(f"ALTER TABLE restaurants ADD COLUMN {col_name} {col_def}"))
                    if col_name == "is_open":
                        added_rest_is_open = True

            # Synchronize legacy rows only when newly upgraded
            if "city" not in existing_rest_cols and "location" in existing_rest_cols:
                conn.execute(text("UPDATE restaurants SET city = location WHERE city = ''"))
            if "cuisine" not in existing_rest_cols and "cuisine_type" in existing_rest_cols:
                conn.execute(text("UPDATE restaurants SET cuisine = cuisine_type WHERE cuisine = ''"))
            if added_rest_is_open and "is_available" in existing_rest_cols:
                conn.execute(text("UPDATE restaurants SET is_open = is_available"))

            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS ix_restaurants_dataset_id "
                    "ON restaurants (dataset_id)"
                )
            )
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_restaurants_city ON restaurants (city)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_restaurants_cuisine ON restaurants (cuisine)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_restaurants_is_open ON restaurants (is_open)"))

            if dialect == "postgresql":
                conn.execute(text("ALTER TABLE restaurants ALTER COLUMN delivery_time DROP NOT NULL"))

        if "menu_items" in tables:
            existing_item_cols = {c["name"] for c in inspector.get_columns("menu_items")}
            added_veg_type = False
            item_additions = [
                ("dataset_id", "VARCHAR(32)"),
                ("veg_type", "VARCHAR(20) NOT NULL DEFAULT 'veg'"),
                ("jain_friendly", "BOOLEAN NOT NULL DEFAULT FALSE"),
                ("spice_level", "INTEGER"),
                ("allergens", "JSON NOT NULL DEFAULT '[]'"),
                ("prep_minutes", "INTEGER"),
                ("rating", "FLOAT"),
            ]
            for col_name, col_def in item_additions:
                if col_name not in existing_item_cols:
                    conn.execute(text(f"ALTER TABLE menu_items ADD COLUMN {col_name} {col_def}"))
                    if col_name == "veg_type":
                        added_veg_type = True

            if added_veg_type and "is_vegetarian" in existing_item_cols:
                conn.execute(
                    text(
                        "UPDATE menu_items SET veg_type = CASE "
                        "WHEN is_vegetarian THEN 'veg' ELSE 'nonveg' END"
                    )
                )

            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS ix_menu_items_dataset_id "
                    "ON menu_items (dataset_id)"
                )
            )
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_menu_items_name ON menu_items (name)"))
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_menu_items_restaurant_name "
                    "ON menu_items (restaurant_id, name)"
                )
            )
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_menu_items_veg_type ON menu_items (veg_type)"))
            conn.execute(
                text("CREATE INDEX IF NOT EXISTS ix_menu_items_jain_friendly ON menu_items (jain_friendly)")
            )

            if dialect == "postgresql":
                conn.execute(
                    text(
                        "ALTER TABLE menu_items DROP CONSTRAINT IF EXISTS uq_menu_item_restaurant_name"
                    )
                )
                conn.execute(text("ALTER TABLE menu_items ALTER COLUMN description DROP NOT NULL"))
                conn.execute(text("ALTER TABLE menu_items ALTER COLUMN category DROP NOT NULL"))


def _sqlite_needs_restaurants_rebuild(conn) -> bool:
    """Return True if SQLite restaurants table still enforces NOT NULL on delivery_time."""
    cols = conn.execute(text("PRAGMA table_info('restaurants')")).fetchall()
    for col in cols:
        # PRAGMA table_info: (cid, name, type, notnull, dflt_value, pk)
        if col[1] == "delivery_time" and col[3] == 1:
            return True
    return False


def _sqlite_needs_menu_items_rebuild(conn) -> bool:
    """Return True if SQLite menu_items retains UNIQUE(restaurant_id, name) or NOT NULL desc/cat."""
    cols = conn.execute(text("PRAGMA table_info('menu_items')")).fetchall()
    for col in cols:
        if col[1] in {"description", "category"} and col[3] == 1:
            return True

    indexes = conn.execute(text("PRAGMA index_list('menu_items')")).fetchall()
    for idx in indexes:
        # PRAGMA index_list: (seq, name, unique, origin, partial)
        idx_name = idx[1]
        is_unique = bool(idx[2])
        if not is_unique:
            continue
        idx_cols = [
            row[2]
            for row in conn.execute(text(f"PRAGMA index_info('{idx_name}')")).fetchall()
        ]
        if set(idx_cols) == {"restaurant_id", "name"}:
            return True
    return False


def _apply_002_sqlite_remove_legacy_constraints(engine: Engine) -> None:
    """Safely rebuild legacy Stage 6 SQLite tables without losing rows, PKs, or FKs."""
    if engine.dialect.name != "sqlite":
        return

    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    if "restaurants" not in tables and "menu_items" not in tables:
        return

    with engine.connect() as probe_conn:
        rebuild_rest = "restaurants" in tables and _sqlite_needs_restaurants_rebuild(probe_conn)
        rebuild_items = "menu_items" in tables and _sqlite_needs_menu_items_rebuild(probe_conn)

    if not rebuild_rest and not rebuild_items:
        return

    raw_conn = engine.raw_connection()
    try:
        cursor = raw_conn.cursor()
        # Must be set outside any transaction in SQLite
        cursor.execute("PRAGMA foreign_keys = OFF")
        cursor.execute("BEGIN")
        try:
            if rebuild_rest:
                cursor.execute(
                    """
                    CREATE TABLE restaurants_new (
                        id INTEGER NOT NULL PRIMARY KEY,
                        dataset_id VARCHAR(32),
                        name VARCHAR(150) NOT NULL UNIQUE,
                        city VARCHAR(100) NOT NULL DEFAULT '',
                        cuisine VARCHAR(100) NOT NULL DEFAULT '',
                        cuisine_type VARCHAR(100) NOT NULL,
                        description TEXT NOT NULL,
                        location VARCHAR(150) NOT NULL,
                        latitude FLOAT,
                        longitude FLOAT,
                        rating FLOAT NOT NULL DEFAULT 0.0,
                        opening_hours VARCHAR(50),
                        is_open BOOLEAN NOT NULL DEFAULT TRUE,
                        price_band INTEGER,
                        delivery_time INTEGER,
                        is_available BOOLEAN NOT NULL DEFAULT TRUE
                    )
                    """
                )
                cursor.execute(
                    """
                    INSERT INTO restaurants_new (
                        id, dataset_id, name, city, cuisine, cuisine_type, description,
                        location, latitude, longitude, rating, opening_hours, is_open,
                        price_band, delivery_time, is_available
                    )
                    SELECT
                        id, dataset_id, name, city, cuisine, cuisine_type, description,
                        location, latitude, longitude, rating, opening_hours, is_open,
                        price_band, delivery_time, is_available
                    FROM restaurants
                    """
                )
                cursor.execute("DROP TABLE restaurants")
                cursor.execute("ALTER TABLE restaurants_new RENAME TO restaurants")
                cursor.execute("CREATE INDEX IF NOT EXISTS ix_restaurants_id ON restaurants (id)")
                cursor.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS ix_restaurants_dataset_id "
                    "ON restaurants (dataset_id)"
                )
                cursor.execute("CREATE INDEX IF NOT EXISTS ix_restaurants_city ON restaurants (city)")
                cursor.execute("CREATE INDEX IF NOT EXISTS ix_restaurants_cuisine ON restaurants (cuisine)")
                cursor.execute(
                    "CREATE INDEX IF NOT EXISTS ix_restaurants_cuisine_type "
                    "ON restaurants (cuisine_type)"
                )
                cursor.execute(
                    "CREATE INDEX IF NOT EXISTS ix_restaurants_location ON restaurants (location)"
                )
                cursor.execute("CREATE INDEX IF NOT EXISTS ix_restaurants_is_open ON restaurants (is_open)")

            if rebuild_items:
                cursor.execute(
                    """
                    CREATE TABLE menu_items_new (
                        id INTEGER NOT NULL PRIMARY KEY,
                        dataset_id VARCHAR(32),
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
                        rating FLOAT,
                        is_vegetarian BOOLEAN NOT NULL DEFAULT TRUE,
                        is_available BOOLEAN NOT NULL DEFAULT TRUE,
                        CONSTRAINT ck_menu_item_price_non_negative CHECK (price >= 0)
                    )
                    """
                )
                cursor.execute(
                    """
                    INSERT INTO menu_items_new (
                        id, dataset_id, restaurant_id, name, description, category,
                        veg_type, jain_friendly, spice_level, allergens, price,
                        prep_minutes, rating, is_vegetarian, is_available
                    )
                    SELECT
                        id, dataset_id, restaurant_id, name, description, category,
                        veg_type, jain_friendly, spice_level, allergens, price,
                        prep_minutes, rating, is_vegetarian, is_available
                    FROM menu_items
                    """
                )
                cursor.execute("DROP TABLE menu_items")
                cursor.execute("ALTER TABLE menu_items_new RENAME TO menu_items")
                cursor.execute("CREATE INDEX IF NOT EXISTS ix_menu_items_id ON menu_items (id)")
                cursor.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS ix_menu_items_dataset_id "
                    "ON menu_items (dataset_id)"
                )
                cursor.execute(
                    "CREATE INDEX IF NOT EXISTS ix_menu_items_restaurant_id "
                    "ON menu_items (restaurant_id)"
                )
                cursor.execute("CREATE INDEX IF NOT EXISTS ix_menu_items_name ON menu_items (name)")
                cursor.execute(
                    "CREATE INDEX IF NOT EXISTS ix_menu_items_category ON menu_items (category)"
                )
                cursor.execute(
                    "CREATE INDEX IF NOT EXISTS ix_menu_items_restaurant_name "
                    "ON menu_items (restaurant_id, name)"
                )
                cursor.execute(
                    "CREATE INDEX IF NOT EXISTS ix_menu_items_veg_type ON menu_items (veg_type)"
                )
                cursor.execute(
                    "CREATE INDEX IF NOT EXISTS ix_menu_items_jain_friendly "
                    "ON menu_items (jain_friendly)"
                )

            fk_violations = cursor.execute("PRAGMA foreign_key_check").fetchall()
            if fk_violations:
                raise RuntimeError(f"SQLite foreign key check failed after rebuild: {fk_violations}")

            cursor.execute("COMMIT")
        except Exception:
            cursor.execute("ROLLBACK")
            raise
        finally:
            cursor.execute("PRAGMA foreign_keys = ON")
            cursor.close()
    finally:
        raw_conn.close()


def _apply_003_user_auth_profiles(engine: Engine) -> None:
    """Create the users table non-destructively if upgrading an existing database."""
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    if "users" in tables:
        return

    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS users ("
                "id INTEGER PRIMARY KEY, "
                "user_id VARCHAR(100) NOT NULL UNIQUE, "
                "email VARCHAR(255) UNIQUE, "
                "password_hash VARCHAR(255), "
                "delivery_address VARCHAR(300), "
                "city VARCHAR(100) NOT NULL DEFAULT '', "
                "diet VARCHAR(20) NOT NULL DEFAULT 'veg', "
                "allergens JSON NOT NULL DEFAULT '[]', "
                "default_budget NUMERIC(10, 2), "
                "is_eval BOOLEAN NOT NULL DEFAULT FALSE, "
                "created_at TIMESTAMP NOT NULL, "
                "updated_at TIMESTAMP NOT NULL, "
                "CONSTRAINT ck_user_diet CHECK (diet IN ('veg', 'nonveg', 'jain')), "
                "CONSTRAINT ck_user_default_budget_positive "
                "CHECK (default_budget IS NULL OR default_budget > 0)"
                ")"
            )
        )
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_user_id ON users (user_id)"))
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_email ON users (email)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_users_city ON users (city)"))


def _apply_004_add_eggetarian_diet(engine: Engine) -> None:
    """Safely update ck_user_diet to allow veg, nonveg, jain, and eggetarian."""
    inspector = inspect(engine)
    if "users" not in set(inspector.get_table_names()):
        return

    dialect = engine.dialect.name
    if dialect == "postgresql":
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE users DROP CONSTRAINT IF EXISTS ck_user_diet"))
            conn.execute(
                text(
                    "ALTER TABLE users ADD CONSTRAINT ck_user_diet "
                    "CHECK (diet IN ('veg', 'nonveg', 'jain', 'eggetarian'))"
                )
            )
        return

    if dialect != "sqlite":
        return

    with engine.connect() as probe_conn:
        table_sql = probe_conn.execute(
            text("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'users'")
        ).scalar()
    if table_sql and "eggetarian" in table_sql.lower():
        return

    raw_conn = engine.raw_connection()
    try:
        cursor = raw_conn.cursor()
        # Must be toggled outside an active transaction in SQLite
        cursor.execute("PRAGMA foreign_keys = OFF")
        cursor.execute("BEGIN")
        try:
            cursor.execute(
                """
                CREATE TABLE users_new (
                    id INTEGER NOT NULL PRIMARY KEY,
                    user_id VARCHAR(100) NOT NULL UNIQUE,
                    email VARCHAR(255) UNIQUE,
                    password_hash VARCHAR(255),
                    delivery_address VARCHAR(300),
                    city VARCHAR(100) NOT NULL DEFAULT '',
                    diet VARCHAR(20) NOT NULL DEFAULT 'veg',
                    allergens JSON NOT NULL DEFAULT '[]',
                    default_budget NUMERIC(10, 2),
                    is_eval BOOLEAN NOT NULL DEFAULT FALSE,
                    created_at TIMESTAMP NOT NULL,
                    updated_at TIMESTAMP NOT NULL,
                    CONSTRAINT ck_user_diet CHECK (diet IN ('veg', 'nonveg', 'jain', 'eggetarian')),
                    CONSTRAINT ck_user_default_budget_positive
                        CHECK (default_budget IS NULL OR default_budget > 0)
                )
                """
            )
            cursor.execute(
                """
                INSERT INTO users_new (
                    id, user_id, email, password_hash, delivery_address,
                    city, diet, allergens, default_budget, is_eval,
                    created_at, updated_at
                )
                SELECT
                    id, user_id, email, password_hash, delivery_address,
                    city, diet, allergens, default_budget, is_eval,
                    created_at, updated_at
                FROM users
                """
            )
            cursor.execute("DROP TABLE users")
            cursor.execute("ALTER TABLE users_new RENAME TO users")
            cursor.execute("CREATE INDEX IF NOT EXISTS ix_users_id ON users (id)")
            cursor.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_user_id ON users (user_id)"
            )
            cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_email ON users (email)")
            cursor.execute("CREATE INDEX IF NOT EXISTS ix_users_city ON users (city)")

            fk_violations = cursor.execute("PRAGMA foreign_key_check").fetchall()
            if fk_violations:
                raise RuntimeError(f"SQLite foreign key check failed after users rebuild: {fk_violations}")

            cursor.execute("COMMIT")
        except Exception:
            cursor.execute("ROLLBACK")
            raise
        finally:
            cursor.execute("PRAGMA foreign_keys = ON")
            cursor.close()
    finally:
        raw_conn.close()


def _apply_005_m2_order_lifecycle_and_previews(engine: Engine) -> None:
    """Safely add order status timestamps, history, previews, and map CONFIRMED -> ACCEPTED."""
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())

    with engine.begin() as conn:
        if "orders" in tables:
            existing_order_cols = {c["name"] for c in inspector.get_columns("orders")}
            if "status_updated_at" not in existing_order_cols:
                conn.execute(text("ALTER TABLE orders ADD COLUMN status_updated_at TIMESTAMP"))
                conn.execute(
                    text(
                        "UPDATE orders SET status_updated_at = created_at "
                        "WHERE status_updated_at IS NULL"
                    )
                )
            # Align legacy CONFIRMED rows with the official PLACED -> ACCEPTED lifecycle
            conn.execute(
                text("UPDATE orders SET order_status = 'ACCEPTED' WHERE order_status = 'CONFIRMED'")
            )

        pk_def = "SERIAL PRIMARY KEY" if engine.dialect.name == "postgresql" else "INTEGER PRIMARY KEY"
        if "order_status_history" not in tables:
            conn.execute(
                text(
                    "CREATE TABLE IF NOT EXISTS order_status_history ("
                    f"id {pk_def}, "
                    "order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE, "
                    "status VARCHAR(32) NOT NULL, "
                    "previous_status VARCHAR(32), "
                    "note VARCHAR(255), "
                    "transitioned_at TIMESTAMP NOT NULL"
                    ")"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_order_status_history_order_id "
                    "ON order_status_history (order_id)"
                )
            )

        if "order_previews" not in tables:
            conn.execute(
                text(
                    "CREATE TABLE IF NOT EXISTS order_previews ("
                    f"id {pk_def}, "
                    "confirmation_id VARCHAR(100) NOT NULL UNIQUE, "
                    "user_id VARCHAR(100) NOT NULL, "
                    "restaurant_id INTEGER NOT NULL REFERENCES restaurants(id) ON DELETE CASCADE, "
                    "cart_fingerprint VARCHAR(64) NOT NULL, "
                    "cart_snapshot JSON NOT NULL, "
                    "delivery_address VARCHAR(300) NOT NULL, "
                    "total_amount NUMERIC(10, 2) NOT NULL, "
                    "created_at TIMESTAMP NOT NULL, "
                    "expires_at TIMESTAMP NOT NULL, "
                    "used_at TIMESTAMP, "
                    "order_id INTEGER UNIQUE REFERENCES orders(id) ON DELETE SET NULL, "
                    "CONSTRAINT ck_order_preview_total_non_negative CHECK (total_amount >= 0)"
                    ")"
                )
            )
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS ix_order_previews_confirmation_id "
                    "ON order_previews (confirmation_id)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_order_previews_user_id "
                    "ON order_previews (user_id)"
                )
            )

        # Backfill initial status history entries for any pre-existing orders
        if "orders" in tables:
            existing_orders = conn.execute(
                text("SELECT id, order_status, created_at FROM orders")
            ).fetchall()
            for oid, status_val, created_at_val in existing_orders:
                has_hist = conn.execute(
                    text("SELECT 1 FROM order_status_history WHERE order_id = :oid LIMIT 1"),
                    {"oid": oid},
                ).fetchone()
                if has_hist is None:
                    conn.execute(
                        text(
                            "INSERT INTO order_status_history (order_id, status, previous_status, note, transitioned_at) "
                            "VALUES (:oid, :status, NULL, 'Backfilled initial status', :ts)"
                        ),
                        {"oid": oid, "status": status_val, "ts": created_at_val},
                    )


def _apply_006_m2_hardening_constraints(engine: Engine) -> None:
    """Ensure unique indexes preventing duplicate order previews, carts, and cart items."""
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    with engine.begin() as conn:
        if "order_previews" in tables:
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS ix_order_previews_order_id "
                    "ON order_previews (order_id)"
                )
            )
        if "carts" in tables:
            conn.execute(
                text("CREATE UNIQUE INDEX IF NOT EXISTS ix_carts_user_id ON carts (user_id)")
            )
        if "cart_items" in tables:
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_cart_menu_item "
                    "ON cart_items (cart_id, menu_item_id)"
                )
            )


def _apply_007_onboarding_preferences_and_images(engine: Engine) -> None:
    """Safely add onboarding profile columns and restaurant/dish image_url references."""
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())

    with engine.begin() as conn:
        if "users" in tables:
            user_cols = {c["name"] for c in inspector.get_columns("users")}
            user_additions = [
                ("full_name", "VARCHAR(120)"),
                ("latitude", "FLOAT"),
                ("longitude", "FLOAT"),
                ("food_preferences", "JSON NOT NULL DEFAULT '[]'"),
                ("onboarding_completed", "BOOLEAN NOT NULL DEFAULT FALSE"),
                ("onboarding_step", "INTEGER NOT NULL DEFAULT 1"),
            ]
            for col_name, col_def in user_additions:
                if col_name not in user_cols:
                    conn.execute(text(f"ALTER TABLE users ADD COLUMN {col_name} {col_def}"))

        if "restaurants" in tables:
            rest_cols = {c["name"] for c in inspector.get_columns("restaurants")}
            if "image_url" not in rest_cols:
                conn.execute(text("ALTER TABLE restaurants ADD COLUMN image_url VARCHAR(500)"))

        if "menu_items" in tables:
            item_cols = {c["name"] for c in inspector.get_columns("menu_items")}
            if "image_url" not in item_cols:
                conn.execute(text("ALTER TABLE menu_items ADD COLUMN image_url VARCHAR(500)"))


def _apply_008_menu_item_allergen_verification(engine: Engine) -> None:
    """Distinguish verified official allergen arrays from unverified legacy defaults."""
    from app.services.preference_catalog import load_official_dataset_ids

    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    if "menu_items" not in tables:
        return

    item_cols = {c["name"] for c in inspector.get_columns("menu_items")}
    with engine.begin() as conn:
        if "allergens_verified" not in item_cols:
            conn.execute(
                text(
                    "ALTER TABLE menu_items ADD COLUMN allergens_verified "
                    "BOOLEAN NOT NULL DEFAULT FALSE"
                )
            )

        _rest_ids, official_dish_ids = load_official_dataset_ids()
        if official_dish_ids:
            sorted_ids = sorted(official_dish_ids)
            chunk_size = 500
            for idx in range(0, len(sorted_ids), chunk_size):
                chunk = sorted_ids[idx : idx + chunk_size]
                params = {f"did_{i}": val for i, val in enumerate(chunk)}
                placeholders = ", ".join(f":did_{i}" for i in range(len(chunk)))
                conn.execute(
                    text(
                        f"UPDATE menu_items SET allergens_verified = TRUE "
                        f"WHERE dataset_id IN ({placeholders})"
                    ),
                    params,
                )


def _apply_009_allergy_acknowledgements(engine: Engine) -> None:
    """Create allergy_acknowledgements table portably for SQLite and PostgreSQL."""
    is_pg = engine.dialect.name == "postgresql"
    id_col = "SERIAL PRIMARY KEY" if is_pg else "INTEGER PRIMARY KEY AUTOINCREMENT"
    ts_col = "TIMESTAMPTZ" if is_pg else "DATETIME"
    with engine.begin() as conn:
        conn.execute(
            text(
                f"CREATE TABLE IF NOT EXISTS allergy_acknowledgements ("
                f"id {id_col}, "
                "token VARCHAR(100) NOT NULL UNIQUE, "
                "user_id VARCHAR(100) NOT NULL, "
                "menu_item_id INTEGER NOT NULL REFERENCES menu_items(id) ON DELETE CASCADE, "
                "quantity INTEGER NOT NULL CHECK (quantity > 0), "
                "matched_allergens JSON NOT NULL, "
                "cart_fingerprint VARCHAR(64) NOT NULL, "
                "purpose VARCHAR(32) NOT NULL DEFAULT 'cart_add', "
                f"created_at {ts_col} NOT NULL, "
                f"expires_at {ts_col} NOT NULL, "
                f"acknowledged_at {ts_col}, "
                f"used_at {ts_col}"
                ")"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_allergy_acknowledgements_user_id "
                "ON allergy_acknowledgements (user_id)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_allergy_acknowledgements_menu_item_id "
                "ON allergy_acknowledgements (menu_item_id)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_allergy_acknowledgements_cart_fingerprint "
                "ON allergy_acknowledgements (cart_fingerprint)"
            )
        )


def _apply_010_multi_restaurant_checkouts(engine: Engine) -> None:
    """Create checkouts table and add nullable orders.checkout_id portably for SQLite and PostgreSQL."""
    is_pg = engine.dialect.name == "postgresql"
    id_col = "SERIAL PRIMARY KEY" if is_pg else "INTEGER PRIMARY KEY AUTOINCREMENT"
    ts_col = "TIMESTAMPTZ" if is_pg else "DATETIME"
    with engine.begin() as conn:
        conn.execute(
            text(
                f"CREATE TABLE IF NOT EXISTS checkouts ("
                f"id {id_col}, "
                "checkout_ref VARCHAR(100) NOT NULL UNIQUE, "
                "user_id VARCHAR(100) NOT NULL, "
                "delivery_address VARCHAR(300) NOT NULL, "
                "subtotal_amount NUMERIC(10, 2) NOT NULL CHECK (subtotal_amount >= 0), "
                "delivery_fee NUMERIC(10, 2) NOT NULL DEFAULT 0 CHECK (delivery_fee >= 0), "
                "tax_amount NUMERIC(10, 2) NOT NULL DEFAULT 0 CHECK (tax_amount >= 0), "
                "total_amount NUMERIC(10, 2) NOT NULL CHECK (total_amount >= 0), "
                "confirmation_id VARCHAR(100) UNIQUE, "
                f"created_at {ts_col} NOT NULL"
                ")"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_checkouts_user_id ON checkouts (user_id)"
            )
        )

        order_cols = {c["name"] for c in inspect(conn).get_columns("orders")}
        if "checkout_id" not in order_cols:
            fk_clause = " REFERENCES checkouts(id) ON DELETE SET NULL" if is_pg else ""
            conn.execute(
                text(f"ALTER TABLE orders ADD COLUMN checkout_id INTEGER{fk_clause}")
            )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_orders_checkout_id ON orders (checkout_id)"
            )
        )


MIGRATIONS = [
    (
        MIGRATION_VERSION_001,
        "Add official Round 2 restaurant and dish dataset columns and indexes",
        _apply_001_official_dataset_schema,
    ),
    (
        MIGRATION_VERSION_002,
        "Rebuild legacy Stage 6 SQLite tables to remove UNIQUE(restaurant_id, name) and relax nullable fields",
        _apply_002_sqlite_remove_legacy_constraints,
    ),
    (
        MIGRATION_VERSION_003,
        "Create users table for authentication and customer profiles",
        _apply_003_user_auth_profiles,
    ),
    (
        MIGRATION_VERSION_004,
        "Update ck_user_diet CHECK constraint to support eggetarian",
        _apply_004_add_eggetarian_diet,
    ),
    (
        MIGRATION_VERSION_005,
        "Add order previews, status history, status_updated_at, and migrate CONFIRMED to ACCEPTED",
        _apply_005_m2_order_lifecycle_and_previews,
    ),
    (
        MIGRATION_VERSION_006,
        "Ensure unique indexes on order_previews.order_id, carts.user_id, and cart_items(cart_id, menu_item_id)",
        _apply_006_m2_hardening_constraints,
    ),
    (
        MIGRATION_VERSION_007,
        "Add user onboarding/preference/location columns and restaurant/dish image_url references",
        _apply_007_onboarding_preferences_and_images,
    ),
    (
        MIGRATION_VERSION_008,
        "Add menu_items.allergens_verified and backfill official dataset dishes",
        _apply_008_menu_item_allergen_verification,
    ),
    (
        "009_allergy_acknowledgements",
        "Create allergy_acknowledgements table for explicit profile-allergy warnings",
        _apply_009_allergy_acknowledgements,
    ),
    (
        "010_multi_restaurant_checkouts",
        "Add checkouts parent table and orders.checkout_id for atomic multi-restaurant checkout",
        _apply_010_multi_restaurant_checkouts,
    ),
]


def apply_migrations(engine: Engine) -> list[str]:
    """Run any unapplied versioned schema migrations non-destructively.

    Returns the list of migration versions newly applied during this call.
    """
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "version VARCHAR(64) PRIMARY KEY, "
                "description VARCHAR(255) NOT NULL, "
                "applied_at VARCHAR(64) NOT NULL"
                ")"
            )
        )
        applied_rows = conn.execute(text("SELECT version FROM schema_migrations")).fetchall()
        applied_versions = {row[0] for row in applied_rows}

    newly_applied: list[str] = []
    for version, description, fn in MIGRATIONS:
        if version in applied_versions:
            continue
        logger.info("Applying schema migration %s: %s", version, description)
        fn(engine)
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO schema_migrations (version, description, applied_at) "
                    "VALUES (:version, :description, :applied_at)"
                ),
                {
                    "version": version,
                    "description": description,
                    "applied_at": datetime.now(timezone.utc).isoformat(),
                },
            )
        newly_applied.append(version)

    return newly_applied
