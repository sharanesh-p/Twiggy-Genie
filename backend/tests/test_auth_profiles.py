"""Automated tests for M1 authentication, Argon2id hashing, JWT hardening, user profiles, and /api/eval/token."""

from datetime import datetime, timedelta, timezone
import sys
from pathlib import Path

from fastapi.testclient import TestClient
import jwt
import pytest
from sqlalchemy import create_engine, event, func, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.core.config import get_settings  # noqa: E402
from app.core.exceptions import UnauthorizedError  # noqa: E402
from app.database.migrations import (  # noqa: E402
    MIGRATION_VERSION_003,
    MIGRATION_VERSION_004,
    apply_migrations,
)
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


def test_register_concurrent_duplicate_integrity_error_returns_409(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Simulated unique-constraint race during register returns 409 Conflict instead of 500."""
    from sqlalchemy.orm import Session as _Session

    original_commit = _Session.commit
    raised = False

    def _race_commit(self):
        nonlocal raised
        if not raised:
            raised = True
            raise IntegrityError("INSERT INTO users ...", {}, Exception("UNIQUE constraint failed: users.email"))
        return original_commit(self)

    monkeypatch.setattr(_Session, "commit", _race_commit)
    resp = client.post("/api/auth/register", json=_register_payload(email="race.user@example.com"))
    assert resp.status_code == 409
    assert "already exists" in resp.json()["detail"].lower()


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


def test_jwt_verification_expired_invalid_signature_missing_sub_and_bad_token_type(
    client: TestClient,
) -> None:
    cfg = get_settings()
    reg = client.post("/api/auth/register", json=_register_payload())
    token = reg.json()["access_token"]
    user_id = reg.json()["user"]["user_id"]

    claims = decode_and_verify_token(token)
    assert claims["sub"] == user_id
    assert claims["token_type"] == "access"
    assert "exp" in claims

    # Missing token -> 401
    assert client.get("/api/users/me").status_code == 401

    # Malformed token -> 401
    assert (
        client.get(
            "/api/users/me",
            headers={"Authorization": "Bearer invalid.jwt.token"},
        ).status_code
        == 401
    )

    # Wrong signature -> 401
    now = datetime.now(timezone.utc)
    wrong_sig = jwt.encode(
        {"sub": user_id, "exp": now + timedelta(minutes=15), "token_type": "access"},
        "completely-different-signing-secret",
        algorithm=cfg.jwt_algorithm,
    )
    assert (
        client.get(
            "/api/users/me",
            headers={"Authorization": f"Bearer {wrong_sig}"},
        ).status_code
        == 401
    )

    # Missing token_type -> rejected
    missing_type = jwt.encode(
        {"sub": user_id, "exp": now + timedelta(minutes=15)},
        cfg.resolved_jwt_secret(),
        algorithm=cfg.jwt_algorithm,
    )
    with pytest.raises(UnauthorizedError):
        decode_and_verify_token(missing_type)
    assert (
        client.get(
            "/api/users/me",
            headers={"Authorization": f"Bearer {missing_type}"},
        ).status_code
        == 401
    )

    # Wrong token_type (e.g. refresh) -> rejected
    wrong_type = jwt.encode(
        {"sub": user_id, "exp": now + timedelta(minutes=15), "token_type": "refresh"},
        cfg.resolved_jwt_secret(),
        algorithm=cfg.jwt_algorithm,
    )
    with pytest.raises(UnauthorizedError):
        decode_and_verify_token(wrong_type)
    assert (
        client.get(
            "/api/users/me",
            headers={"Authorization": f"Bearer {wrong_type}"},
        ).status_code
        == 401
    )

    # Missing subject -> rejected
    missing_sub = jwt.encode(
        {"exp": now + timedelta(minutes=15), "token_type": "access"},
        cfg.resolved_jwt_secret(),
        algorithm=cfg.jwt_algorithm,
    )
    with pytest.raises(UnauthorizedError):
        decode_and_verify_token(missing_sub)
    assert (
        client.get(
            "/api/users/me",
            headers={"Authorization": f"Bearer {missing_sub}"},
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

    # Update own profile including eggetarian and jain
    patch_egg = client.patch(
        "/api/users/me",
        headers={"Authorization": f"Bearer {token_a}"},
        json={"diet": "eggetarian"},
    )
    assert patch_egg.status_code == 200
    assert patch_egg.json()["diet"] == "eggetarian"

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


def test_eval_token_exact_contract_fresh_user_and_bearer_auth(client: TestClient) -> None:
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

    # Exact response contract: {"token": "..."} only
    assert set(body1.keys()) == {"token"}
    assert set(body2.keys()) == {"token"}
    assert isinstance(body1["token"], str) and body1["token"]
    assert body1["token"] != body2["token"]

    claims1 = decode_and_verify_token(body1["token"])
    claims2 = decode_and_verify_token(body2["token"])
    assert claims1["token_type"] == "access"
    assert claims2["token_type"] == "access"
    assert claims1["sub"] != claims2["sub"]

    # Token works as a normal Bearer token on /api/users/me
    me_resp = client.get(
        "/api/users/me",
        headers={"Authorization": f"Bearer {body1['token']}"},
    )
    assert me_resp.status_code == 200
    profile = me_resp.json()
    assert profile["user_id"] == claims1["sub"]
    assert profile["diet"] == "veg"
    assert profile["allergens"] == ["peanut"]
    assert profile["city"] == "Bengaluru"
    assert profile["default_budget"] == 500.0
    assert profile["is_eval"] is True

    # Address can be completed later via profile update
    addr_resp = client.patch(
        "/api/users/me",
        headers={"Authorization": f"Bearer {body1['token']}"},
        json={"delivery_address": "100 Feet Road, Indiranagar, Bengaluru"},
    )
    assert addr_resp.status_code == 200
    assert addr_resp.json()["delivery_address"] == "100 Feet Road, Indiranagar, Bengaluru"


@pytest.mark.parametrize("diet", ["veg", "nonveg", "jain", "eggetarian"])
def test_all_four_supported_diets_preserved_in_register_eval_and_profile(
    client: TestClient,
    diet: str,
) -> None:
    reg_resp = client.post(
        "/api/auth/register",
        json=_register_payload(email=f"{diet}@example.com", diet=diet),
    )
    assert reg_resp.status_code == 201
    assert reg_resp.json()["user"]["diet"] == diet

    eval_resp = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": [], "city": "Mumbai", "budget": 450},
    )
    assert eval_resp.status_code == 200
    token = eval_resp.json()["token"]

    me_resp = client.get(
        "/api/users/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert me_resp.status_code == 200
    assert me_resp.json()["diet"] == diet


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


def test_user_migration_003_and_004_upgrade_preserves_existing_users_and_dataset(
    tmp_path: Path,
) -> None:
    """Verify upgrading a migration-003 DB with existing users to migration 004:
    - preserves existing user rows, IDs, and values
    - allows inserting 'eggetarian' users
    - keeps rejecting invalid diet values (e.g. 'keto') at the DB CHECK level
    - preserves all 120 official restaurants and 3,000 dishes
    - is idempotent on repeated calls
    """
    db_file = tmp_path / "m1_migration_003_to_004.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    # Initialize schema & seed official 120 restaurants + 3,000 dishes
    init_db(engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, class_=Session)
    with TestingSessionLocal() as session:
        seed_database(session)

    # Simulate an existing DB stuck at migration 003 (old ck_user_diet without 'eggetarian')
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE users"))
        conn.execute(
            text(
                "DELETE FROM schema_migrations WHERE version IN (:v3, :v4)"
            ),
            {"v3": MIGRATION_VERSION_003, "v4": MIGRATION_VERSION_004},
        )

    assert apply_migrations(engine) == [MIGRATION_VERSION_003, MIGRATION_VERSION_004]

    # Reset explicitly to ONLY migration 003 table definition + existing user rows
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE users"))
        conn.execute(
            text("DELETE FROM schema_migrations WHERE version = :v4"),
            {"v4": MIGRATION_VERSION_004},
        )
        conn.execute(
            text(
                "CREATE TABLE users ("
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
        conn.execute(text("CREATE UNIQUE INDEX ix_users_user_id ON users (user_id)"))
        conn.execute(text("CREATE UNIQUE INDEX ix_users_email ON users (email)"))
        conn.execute(text("CREATE INDEX ix_users_city ON users (city)"))
        conn.execute(
            text(
                "INSERT INTO users (id, user_id, email, password_hash, delivery_address, city, diet, allergens, default_budget, is_eval, created_at, updated_at) "
                "VALUES (42, 'usr_existing_42', 'existing@example.com', '$argon2id$stub', '10 MG Road, Bengaluru', 'Bengaluru', 'jain', '[\"peanut\"]', 600, 0, '2026-12-23T10:00:00Z', '2026-12-23T10:00:00Z')"
            )
        )

    # Confirm migration 003 DB rejects 'eggetarian' BEFORE migration 004
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, user_id, email, password_hash, city, diet, allergens, is_eval, created_at, updated_at) "
                    "VALUES (99, 'usr_egg_fail', 'egg@example.com', '$argon2id$stub', 'Pune', 'eggetarian', '[]', 0, '2026-12-23T10:00:00Z', '2026-12-23T10:00:00Z')"
                )
            )

    # Apply migration 004
    assert apply_migrations(engine) == [MIGRATION_VERSION_004]
    assert apply_migrations(engine) == []  # Idempotent

    with engine.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
        assert conn.execute(text("PRAGMA foreign_key_check")).fetchall() == []
        row = conn.execute(
            text("SELECT id, user_id, email, city, diet, default_budget FROM users WHERE id = 42")
        ).fetchone()
        assert row == (42, "usr_existing_42", "existing@example.com", "Bengaluru", "jain", 600)

    # Inserting 'eggetarian' now succeeds
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, user_id, email, password_hash, city, diet, allergens, is_eval, created_at, updated_at) "
                "VALUES (43, 'usr_egg_ok', 'egg@example.com', '$argon2id$stub', 'Pune', 'eggetarian', '[]', 0, '2026-12-23T10:00:00Z', '2026-12-23T10:00:00Z')"
            )
        )

    # Invalid diet ('keto') is still rejected by DB CHECK constraint
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, user_id, email, password_hash, city, diet, allergens, is_eval, created_at, updated_at) "
                    "VALUES (44, 'usr_keto_fail', 'keto@example.com', '$argon2id$stub', 'Pune', 'keto', '[]', 0, '2026-12-23T10:00:00Z', '2026-12-23T10:00:00Z')"
                )
            )

    # Confirm all 120 official restaurants & 3,000 dishes are intact
    with TestingSessionLocal() as session:
        assert session.scalar(select(func.count(Restaurant.id))) == 120
        assert session.scalar(select(func.count(MenuItem.id))) == 3000

    assert "users" in set(inspect(engine).get_table_names())
    engine.dispose()


def test_city_address_consistency_validation_on_register_and_profile_update(
    client: TestClient,
) -> None:
    expected_err = (
        "The delivery address mentions Bengaluru, but your selected city is Chennai. "
        "Please correct one of these fields."
    )

    # 1. Conflicting official city during registration is rejected cleanly with 400
    bad_reg = client.post(
        "/api/auth/register",
        json=_register_payload(
            email="mismatch_reg@example.com",
            city="Chennai",
            delivery_address="42 MG Road, Bengaluru",
        ),
    )
    assert bad_reg.status_code == 400
    assert bad_reg.json()["detail"] == expected_err

    # Case-insensitive + punctuation variant also caught
    bad_reg_case = client.post(
        "/api/auth/register",
        json=_register_payload(
            email="mismatch_case@example.com",
            city="hyderabad",
            delivery_address="  42 MG ROAD,  BENGALURU!! ",
        ),
    )
    assert bad_reg_case.status_code == 400
    assert "Bengaluru" in bad_reg_case.json()["detail"]

    # 2. Matching official city is accepted
    ok_reg = client.post(
        "/api/auth/register",
        json=_register_payload(
            email="chennai_ok@example.com",
            city="Chennai",
            delivery_address="18 Marina Beach Road, Chennai",
        ),
    )
    assert ok_reg.status_code == 201
    token = ok_reg.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # 3. Updating profile to conflicting address rejects with 400 and preserves DB state
    bad_patch = client.patch(
        "/api/users/me",
        headers=headers,
        json={"city": "Chennai", "delivery_address": "42 MG Road, Bengaluru"},
    )
    assert bad_patch.status_code == 400
    assert bad_patch.json()["detail"] == expected_err

    profile_after_fail = client.get("/api/users/me", headers=headers).json()
    assert profile_after_fail["city"] == "Chennai"
    assert profile_after_fail["delivery_address"] == "18 Marina Beach Road, Chennai"

    # 4. Street-only address without conflicting official city is allowed
    street_only = client.patch(
        "/api/users/me",
        headers=headers,
        json={"city": "Chennai", "delivery_address": "42 MG Road, Indiranagar"},
    )
    assert street_only.status_code == 200
    assert street_only.json()["delivery_address"] == "42 MG Road, Indiranagar"

    # 5. Substring false-positive check: "Puner Road" must NOT trigger "Pune" conflict
    substring_ok = client.patch(
        "/api/users/me",
        headers=headers,
        json={"city": "Chennai", "delivery_address": "12 Puner Road, T Nagar"},
    )
    assert substring_ok.status_code == 200

    # 6. Custom non-official city skips official-city conflict restriction
    custom_city_ok = client.patch(
        "/api/users/me",
        headers=headers,
        json={"city": "Coimbatore", "delivery_address": "42 MG Road, Bengaluru"},
    )
    assert custom_city_ok.status_code == 200
    assert custom_city_ok.json()["city"] == "Coimbatore"

    # 7. Unrelated PATCH field (full_name) succeeds without touching city/address
    unrelated_patch = client.patch(
        "/api/users/me",
        headers=headers,
        json={"full_name": "Karthik R"},
    )
    assert unrelated_patch.status_code == 200
    assert unrelated_patch.json()["full_name"] == "Karthik R"


def test_production_startup_fails_fast_without_jwt_secret_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Production lifespan startup must reject missing/placeholder JWT_SECRET_KEY without leaking values."""
    import app.main as app_main
    from app.core.config import get_settings

    monkeypatch.setattr(app_main, "init_db", lambda: None)
    monkeypatch.setenv("APP_ENV", "production")

    try:
        # Missing JWT_SECRET_KEY
        monkeypatch.setenv("JWT_SECRET_KEY", "")
        get_settings.cache_clear()
        with pytest.raises(ValueError, match="JWT_SECRET_KEY must be configured in production"):
            with TestClient(app_main.app):
                pass

        # Placeholder JWT_SECRET_KEY
        placeholder = "change_me_to_a_long_random_secret"
        monkeypatch.setenv("JWT_SECRET_KEY", placeholder)
        get_settings.cache_clear()
        with pytest.raises(ValueError, match="JWT_SECRET_KEY must be configured in production") as exc_info:
            with TestClient(app_main.app):
                pass
        assert placeholder not in str(exc_info.value)

        # Valid JWT_SECRET_KEY allows startup without exposing secret value
        valid_secret = "unit-test-only-valid-jwt-secret-key-987654"
        monkeypatch.setenv("JWT_SECRET_KEY", valid_secret)
        get_settings.cache_clear()
        with TestClient(app_main.app) as prod_client:
            resp = prod_client.get("/health")
            assert resp.status_code == 200
            assert valid_secret not in resp.text
    finally:
        get_settings.cache_clear()
