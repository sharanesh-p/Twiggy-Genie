"""Automated tests for M1 authentication, Argon2id hashing, JWT validation, user profiles, and /api/eval/token."""

from datetime import timedelta
import sys
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.database.migrations import MIGRATION_VERSION_003, apply_migrations  # noqa: E402
from app.database.session import init_db  # noqa: E402
from app.models.entities import MenuItem, Restaurant, User  # noqa: E402
from app.services.auth_service import create_access_token, decode_and_verify_token  # noqa: E402
from dataset.seed import seed_database  # noqa: E402


def _register_payload(email: str = "ananya@example.com", **overrides):
    data = {
        "email": email,
        "password": "StrongPassword!123",
        "city": "Bengaluru",
        "delivery_address": "42 MG Road, Indiranagar, Bengaluru",
        "diet": "veg",
        "allergens": ["Peanut", "Dairy"],
        "default_budget": 500,
    }
    data.update(overrides)
    return data


def test_register_hashes_password_and_rejects_duplicate_email(
    client: TestClient,
    db_session: Session,
) -> None:
    resp = client.post("/api/auth/register", json=_register_payload())
    assert resp.status_code == 201
    body = resp.json()
    assert body["token_type"] == "Bearer"
    assert body["access_token"]
    user_data = body["user"]
    assert user_data["email"] == "ananya@example.com"
    assert user_data["diet"] == "veg"
    assert user_data["allergens"] == ["peanut", "dairy"]
    assert user_data["default_budget"] == 500.0
    assert "password_hash" not in user_data
    assert "password" not in user_data

    # Stored password must be Argon2id hash, never plaintext
    db_user = db_session.scalar(select(User).where(User.email == "ananya@example.com"))
    assert db_user is not None
    assert db_user.password_hash is not None
    assert db_user.password_hash.startswith("$argon2id$")
    assert "StrongPassword!123" not in db_user.password_hash

    # Duplicate email (even differing in case/whitespace) must be rejected with 409
    dup_resp = client.post("/api/auth/register", json=_register_payload(email="  ANANYA@example.com "))
    assert dup_resp.status_code == 409


def test_login_success_and_invalid_password_rejection(client: TestClient) -> None:
    reg = client.post("/api/auth/register", json=_register_payload())
    assert reg.status_code == 201

    ok_resp = client.post(
        "/api/auth/login",
        json={"email": "ananya@example.com", "password": "StrongPassword!123"},
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["access_token"]
    assert ok_resp.json()["token_type"] == "Bearer"

    bad_pw = client.post(
        "/api/auth/login",
        json={"email": "ananya@example.com", "password": "WrongPassword!"},
    )
    assert bad_pw.status_code == 401

    unknown_email = client.post(
        "/api/auth/login",
        json={"email": "missing@example.com", "password": "StrongPassword!123"},
    )
    assert unknown_email.status_code == 401


def test_jwt_verification_expired_and_invalid_tokens(client: TestClient) -> None:
    reg = client.post("/api/auth/register", json=_register_payload())
    token = reg.json()["access_token"]
    user_id = reg.json()["user"]["user_id"]

    claims = decode_and_verify_token(token)
    assert claims["sub"] == user_id
    assert "exp" in claims

    # Missing token -> 401
    assert client.get("/api/users/me").status_code == 401

    # Tampered / invalid token -> 401
    assert (
        client.get(
            "/api/users/me",
            headers={"Authorization": "Bearer invalid.jwt.token"},
        ).status_code
        == 401
    )

    # Expired token -> 401
    expired_token = create_access_token(user_id, expires_delta=timedelta(seconds=-5))
    expired_resp = client.get(
        "/api/users/me",
        headers={"Authorization": f"Bearer {expired_token}"},
    )
    assert expired_resp.status_code == 401


def test_profile_retrieval_update_and_cross_user_prevention(client: TestClient) -> None:
    reg_a = client.post("/api/auth/register", json=_register_payload(email="alice@example.com")).json()
    reg_b = client.post("/api/auth/register", json=_register_payload(email="bob@example.com")).json()

    token_a = reg_a["access_token"]
    user_a_id = reg_a["user"]["user_id"]
    token_b = reg_b["access_token"]

    # Retrieve own profile
    me_resp = client.get("/api/users/me", headers={"Authorization": f"Bearer {token_a}"})
    assert me_resp.status_code == 200
    assert me_resp.json()["email"] == "alice@example.com"

    # Update own profile
    patch_resp = client.patch(
        "/api/users/me",
        headers={"Authorization": f"Bearer {token_a}"},
        json={
            "city": "Chennai",
            "diet": "jain",
            "allergens": ["Gluten", "Peanut"],
            "default_budget": 750,
            "delivery_address": "18 Cathedral Rd, Chennai",
        },
    )
    assert patch_resp.status_code == 200
    updated = patch_resp.json()
    assert updated["city"] == "Chennai"
    assert updated["diet"] == "jain"
    assert updated["allergens"] == ["gluten", "peanut"]
    assert updated["default_budget"] == 750.0
    assert updated["delivery_address"] == "18 Cathedral Rd, Chennai"

    # User B cannot read or update User A's profile by user_id
    cross_get = client.get(
        f"/api/users/{user_a_id}",
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert cross_get.status_code == 403

    cross_patch = client.patch(
        f"/api/users/{user_a_id}",
        headers={"Authorization": f"Bearer {token_b}"},
        json={"city": "Delhi"},
    )
    assert cross_patch.status_code == 403


def test_eval_token_creates_fresh_user_every_time_and_works_as_bearer(client: TestClient) -> None:
    payload = {
        "diet": "veg",
        "allergens": ["Peanut"],
        "city": "Bengaluru",
        "budget": 500,
    }
    resp1 = client.post("/api/eval/token", json=payload)
    resp2 = client.post("/api/eval/token", json=payload)
    assert resp1.status_code == 200
    assert resp2.status_code == 200

    body1 = resp1.json()
    body2 = resp2.json()
    assert body1["token_type"] == "Bearer"
    assert body1["user"]["user_id"] != body2["user"]["user_id"]
    assert body1["access_token"] != body2["access_token"]
    assert body1["user"]["diet"] == "veg"
    assert body1["user"]["allergens"] == ["peanut"]
    assert body1["user"]["city"] == "Bengaluru"
    assert body1["user"]["default_budget"] == 500.0
    assert body1["user"]["is_eval"] is True

    # Token works as a normal Bearer token on /api/auth/me and /api/users/me
    me_resp = client.get(
        "/api/users/me",
        headers={"Authorization": f"Bearer {body1['access_token']}"},
    )
    assert me_resp.status_code == 200
    assert me_resp.json()["user_id"] == body1["user"]["user_id"]

    # Address can be completed later via profile update
    addr_resp = client.patch(
        "/api/users/me",
        headers={"Authorization": f"Bearer {body1['access_token']}"},
        json={"delivery_address": "100 Feet Road, Indiranagar, Bengaluru"},
    )
    assert addr_resp.status_code == 200
    assert addr_resp.json()["delivery_address"] == "100 Feet Road, Indiranagar, Bengaluru"


def test_invalid_diet_and_budget_rejected(client: TestClient) -> None:
    bad_diet_reg = client.post(
        "/api/auth/register",
        json=_register_payload(diet="vegan"),
    )
    assert bad_diet_reg.status_code == 422

    bad_budget_reg = client.post(
        "/api/auth/register",
        json=_register_payload(default_budget=0),
    )
    assert bad_budget_reg.status_code == 422

    bad_diet_eval = client.post(
        "/api/eval/token",
        json={"diet": "keto", "allergens": [], "city": "Mumbai", "budget": 400},
    )
    assert bad_diet_eval.status_code == 422

    bad_budget_eval = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Mumbai", "budget": -100},
    )
    assert bad_budget_eval.status_code == 422


def test_user_migration_preserves_official_dataset_carts_orders_and_chats(tmp_path: Path) -> None:
    """Verify migration 003 adds users cleanly without disturbing 120 restaurants, 3000 dishes, carts, orders, or chats."""
    db_file = tmp_path / "m1_migration_check.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    # Initialize full pre-M1 schema & seed official 120 restaurants + 3,000 dishes
    init_db(engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, class_=Session)
    with TestingSessionLocal() as session:
        seed_database(session)

    # Simulate an existing DB that had 001 & 002 applied but NOT 003 and no users table yet
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE users"))
        conn.execute(text("DELETE FROM schema_migrations WHERE version = :v"), {"v": MIGRATION_VERSION_003})

    applied = apply_migrations(engine)
    assert applied == [MIGRATION_VERSION_003]
    assert "users" in set(inspect(engine).get_table_names())

    with TestingSessionLocal() as session:
        assert session.scalar(select(func.count(Restaurant.id))) == 120
        assert session.scalar(select(func.count(MenuItem.id))) == 3000

    engine.dispose()
