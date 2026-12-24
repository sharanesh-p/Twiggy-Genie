"""Comprehensive tests for M5.1 centralized backend safety enforcement layer."""

from dataclasses import FrozenInstanceError
from decimal import Decimal
import json
from pathlib import Path
import sys

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.core.exceptions import ValidationDomainError  # noqa: E402
from app.database.migrations import MIGRATION_VERSION_008, apply_migrations  # noqa: E402
from app.database.session import Base  # noqa: E402
from app.models.entities import MenuItem, Restaurant, User  # noqa: E402
from app.services.preference_catalog import (  # noqa: E402
    OFFICIAL_DISHES_PATH,
    build_preference_catalog,
)
from app.services.restaurant_service import get_personalized_recommendations  # noqa: E402
from app.services.safety_service import (  # noqa: E402
    SUPPORTED_DATASET_ALLERGENS,
    BudgetScope,
    SafetyRejectionReason,
    TrustedSafetyContext,
    build_safety_context,
    compute_authoritative_total,
    evaluate_allergen_safety,
    evaluate_budget_safety,
    evaluate_diet_safety,
    evaluate_menu_item_safety,
    get_unsupported_allergens,
    normalize_allergen_list,
    to_money_decimal,
)
from dataset.seed import seed_database  # noqa: E402


def _make_user(
    *,
    user_id: str = "usr_safety_1",
    diet: str = "veg",
    allergens: list[str] | None = None,
    default_budget: float | None = None,
    is_eval: bool = False,
) -> User:
    return User(
        user_id=user_id,
        diet=diet,
        allergens=list(allergens or []),
        default_budget=default_budget,
        is_eval=is_eval,
    )


def _make_dish(
    *,
    name: str = "Test Dish",
    veg_type: str = "veg",
    jain_friendly: bool = False,
    allergens: list[str] | None = None,
    allergens_verified: bool = True,
    price: float = 200.0,
) -> MenuItem:
    return MenuItem(
        id=101,
        restaurant_id=1,
        name=name,
        veg_type=veg_type,
        jain_friendly=jain_friendly,
        allergens=allergens if allergens is not None else [],  # type: ignore[arg-type]
        allergens_verified=allergens_verified,
        price=price,
        is_vegetarian=(veg_type == "veg"),
        is_available=True,
    )


# ---------------------------------------------------------------------------
# Dietary rules (1-9)
# ---------------------------------------------------------------------------


def test_dietary_rules_across_veg_jain_eggetarian_and_nonveg() -> None:
    veg_dish = _make_dish(veg_type="veg", jain_friendly=False)
    jain_dish = _make_dish(veg_type="veg", jain_friendly=True)
    egg_dish = _make_dish(veg_type="egg", jain_friendly=False, allergens=["egg"])
    nonveg_dish = _make_dish(veg_type="nonveg", jain_friendly=False)

    # 1-3: Vegetarian accepts verified veg, rejects egg and nonveg
    veg_ctx = build_safety_context(_make_user(diet="veg"))
    assert evaluate_menu_item_safety(veg_ctx, veg_dish).safe is True
    egg_for_veg = evaluate_menu_item_safety(veg_ctx, egg_dish)
    assert egg_for_veg.safe is False
    assert egg_for_veg.reason == SafetyRejectionReason.DIETARY_INCOMPATIBLE
    nonveg_for_veg = evaluate_menu_item_safety(veg_ctx, nonveg_dish)
    assert nonveg_for_veg.safe is False
    assert nonveg_for_veg.reason == SafetyRejectionReason.DIETARY_INCOMPATIBLE

    # 4-6: Jain accepts jain_friendly veg, rejects non-Jain veg, egg, and nonveg
    jain_ctx = build_safety_context(_make_user(diet="jain"))
    assert evaluate_menu_item_safety(jain_ctx, jain_dish).safe is True
    for disallowed in (veg_dish, egg_dish, nonveg_dish):
        dec = evaluate_menu_item_safety(jain_ctx, disallowed)
        assert dec.safe is False
        assert dec.reason == SafetyRejectionReason.DIETARY_INCOMPATIBLE

    # 7-8: Eggetarian accepts veg and egg (without egg allergy), rejects nonveg
    egg_ctx = build_safety_context(_make_user(diet="eggetarian"))
    assert evaluate_menu_item_safety(egg_ctx, veg_dish).safe is True
    assert evaluate_menu_item_safety(egg_ctx, egg_dish).safe is True
    assert evaluate_menu_item_safety(egg_ctx, nonveg_dish).safe is False

    # 9: Non-veg permits veg, egg, nonveg and preserves veg vs egg distinction
    nonveg_ctx = build_safety_context(_make_user(diet="nonveg"))
    assert evaluate_menu_item_safety(nonveg_ctx, veg_dish).safe is True
    assert evaluate_menu_item_safety(nonveg_ctx, egg_dish).safe is True
    assert evaluate_menu_item_safety(nonveg_ctx, nonveg_dish).safe is True
    assert evaluate_diet_safety(veg_type="egg", jain_friendly=False, diet="veg").safe is False


# ---------------------------------------------------------------------------
# Allergen rules (10-19)
# ---------------------------------------------------------------------------


def test_allergen_matching_normalization_deduplication_and_egg_override() -> None:
    # 10-12: Exact match, case differences, and whitespace differences
    peanut_dish = _make_dish(allergens=["Peanut"])
    ctx_case_ws = build_safety_context(_make_user(diet="veg", allergens=["  PEANUT  "]))
    dec = evaluate_menu_item_safety(ctx_case_ws, peanut_dish)
    assert dec.safe is False
    assert dec.reason == SafetyRejectionReason.ALLERGEN_MATCH
    assert dec.matched_allergens == ("peanut",)

    ctx_multi = build_safety_context(
        _make_user(diet="veg", allergens=["Dairy", "  GLUTEN ", "dairy", "PEANUT"])
    )
    # 13-14: Deduplicated and all multiple allergens enforced
    assert ctx_multi.excluded_allergens == ("dairy", "gluten", "peanut")
    assert evaluate_menu_item_safety(ctx_multi, _make_dish(allergens=["soy", "GLUTEN"])).safe is False
    assert evaluate_menu_item_safety(ctx_multi, _make_dish(allergens=["dairy"])).safe is False

    # 15-16: Egg allergy rejects veg_type == "egg" even when allergens=[] & verified, and overrides eggetarian
    egg_ctx_with_allergy = build_safety_context(_make_user(diet="eggetarian", allergens=["Egg"], is_eval=True))
    egg_empty_array = _make_dish(veg_type="egg", allergens=[], allergens_verified=True)
    egg_dec = evaluate_menu_item_safety(egg_ctx_with_allergy, egg_empty_array)
    assert egg_dec.safe is False
    assert egg_dec.reason == SafetyRejectionReason.ALLERGEN_MATCH
    assert egg_dec.matched_allergens == ("egg",)
    # Safe veg dish remains permitted for that eval user
    assert evaluate_menu_item_safety(egg_ctx_with_allergy, _make_dish(veg_type="veg", allergens=[])).safe is True


def test_unknown_allergen_metadata_unrelated_allergens_and_no_fabrication() -> None:
    peanut_ctx = build_safety_context(_make_user(diet="veg", allergens=["peanut"]))

    # 17: Unverified empty array MUST NOT be silently declared safe for allergen-sensitive user
    unverified_empty = _make_dish(allergens=[], allergens_verified=False)
    unk_dec = evaluate_menu_item_safety(peanut_ctx, unverified_empty)
    assert unk_dec.safe is False
    assert unk_dec.reason == SafetyRejectionReason.UNKNOWN_ALLERGEN_METADATA

    # None allergen array MUST NOT be declared safe even if flag were passed
    none_allergens = evaluate_allergen_safety(
        dish_allergens=None,
        excluded_allergens=["peanut"],
        veg_type="veg",
        allergens_verified=True,
    )
    assert none_allergens.safe is False
    assert none_allergens.reason == SafetyRejectionReason.UNKNOWN_ALLERGEN_METADATA

    # Partial unverified list: known hit returns ALLERGEN_MATCH, non-hit returns UNKNOWN_ALLERGEN_METADATA
    unverified_partial = _make_dish(allergens=["soy"], allergens_verified=False)
    assert evaluate_menu_item_safety(peanut_ctx, unverified_partial).reason == SafetyRejectionReason.UNKNOWN_ALLERGEN_METADATA
    soy_ctx = build_safety_context(_make_user(diet="veg", allergens=["soy"]))
    assert evaluate_menu_item_safety(soy_ctx, unverified_partial).reason == SafetyRejectionReason.ALLERGEN_MATCH

    # User with NO allergen exclusions is NOT blocked by unverified allergen metadata
    no_allergy_ctx = build_safety_context(_make_user(diet="veg", allergens=[]))
    assert evaluate_menu_item_safety(no_allergy_ctx, unverified_empty).safe is True

    # 18: Unrelated verified allergens and distinct peanut vs tree_nut do not false-reject
    tree_nut_dish = _make_dish(allergens=["tree_nut"], allergens_verified=True)
    assert evaluate_menu_item_safety(peanut_ctx, tree_nut_dish).safe is True
    assert evaluate_menu_item_safety(peanut_ctx, _make_dish(allergens=["dairy"], allergens_verified=True)).safe is True

    # 19: Verified empty dish passes cleanly without inventing allergens
    verified_empty = _make_dish(allergens=[], allergens_verified=True)
    ok_dec = evaluate_menu_item_safety(peanut_ctx, verified_empty)
    assert ok_dec.safe is True
    assert ok_dec.matched_allergens == ()


# ---------------------------------------------------------------------------
# Budget rules (20-25)
# ---------------------------------------------------------------------------


def test_budget_semantics_scopes_decimal_precision_and_authoritative_pricing() -> None:
    # 20: Default profile budget is soft preference ONLY — never causes BUDGET_EXCEEDED
    soft_ctx = build_safety_context(_make_user(diet="veg", default_budget=150.0))
    expensive_dish = _make_dish(price=450.0)
    assert evaluate_menu_item_safety(soft_ctx, expensive_dish).safe is True

    # 21: Explicit per-dish hard budget enforces authoritative dish price
    per_dish_ctx = build_safety_context(
        _make_user(diet="veg", default_budget=1000.0),
        explicit_budget=Decimal("250.00"),
        budget_scope=BudgetScope.PER_DISH,
    )
    assert evaluate_menu_item_safety(per_dish_ctx, _make_dish(price=250.0)).safe is True
    over_dish = evaluate_menu_item_safety(per_dish_ctx, _make_dish(price=250.01))
    assert over_dish.safe is False
    assert over_dish.reason == SafetyRejectionReason.BUDGET_EXCEEDED
    assert over_dish.budget_scope == BudgetScope.PER_DISH
    assert over_dish.authoritative_amount == Decimal("250.01")

    # 22: Explicit order-total hard budget rejects cart + item exceeding limit
    total_ctx = build_safety_context(
        _make_user(diet="veg"),
        explicit_budget="500.00",
        budget_scope=BudgetScope.ORDER_TOTAL,
    )
    ok_add = evaluate_menu_item_safety(
        total_ctx,
        _make_dish(price=120.50),
        current_cart_total="379.50",
        quantity=1,
    )
    assert ok_add.safe is True
    over_add = evaluate_menu_item_safety(
        total_ctx,
        _make_dish(price=120.51),
        current_cart_total="379.50",
        quantity=1,
    )
    assert over_add.safe is False
    assert over_add.reason == SafetyRejectionReason.BUDGET_EXCEEDED
    assert over_add.budget_scope == BudgetScope.ORDER_TOTAL
    assert over_add.authoritative_amount == Decimal("500.01")

    # 23: Per-dish vs order-total scopes cannot be silently confused
    missing_total = evaluate_menu_item_safety(total_ctx, _make_dish(price=100.0))
    assert missing_total.safe is False
    assert missing_total.reason == SafetyRejectionReason.INVALID_CONTEXT

    unscoped_ctx = build_safety_context(_make_user(diet="veg"), explicit_budget=300)
    assert unscoped_ctx.is_valid is False
    assert evaluate_menu_item_safety(unscoped_ctx, _make_dish(price=100.0)).reason == SafetyRejectionReason.INVALID_CONTEXT

    # 24: Exact Decimal arithmetic for fractional prices (0.10 + 0.20 == 0.30, 3 * 33.33 == 99.99)
    assert to_money_decimal("0.10") + to_money_decimal("0.20") == Decimal("0.30")
    assert compute_authoritative_total([("33.33", 3), ("0.01", 1)]) == Decimal("100.00")
    frac_dec = evaluate_budget_safety(
        cart_or_order_total=compute_authoritative_total([("0.10", 1), ("0.20", 1)]),
        explicit_budget="0.30",
        budget_scope=BudgetScope.ORDER_TOTAL,
    )
    assert frac_dec.safe is True

    # 25: Authoritative MenuItem.price is used (LLM/client cannot pass fake price to bypass)
    item_expensive = _make_dish(price=600.0)
    llm_fake_price_ctx = build_safety_context(
        _make_user(diet="veg"),
        explicit_budget="300.00",
        budget_scope=BudgetScope.PER_DISH,
    )
    assert evaluate_menu_item_safety(llm_fake_price_ctx, item_expensive).reason == SafetyRejectionReason.BUDGET_EXCEEDED


# ---------------------------------------------------------------------------
# Identity, immutability & conservative invalid-context handling (26-31)
# ---------------------------------------------------------------------------


def test_identity_immutability_and_conservative_context_handling(
    client: TestClient,
    db_session: Session,
) -> None:
    seed_database(db_session)

    # 26 & 29: Immutable TrustedSafetyContext bound to stored DB user
    stored_user = _make_user(user_id="usr_auth_real", diet="jain", allergens=["peanut", "dairy"])
    ctx = build_safety_context(stored_user)
    assert ctx.user_id == "usr_auth_real"
    assert ctx.diet == "jain"
    assert ctx.excluded_allergen_set == frozenset({"peanut", "dairy"})
    with pytest.raises(FrozenInstanceError):
        ctx.diet = "nonveg"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        ctx.excluded_allergens = ()  # type: ignore[misc]

    # 30: Invalid/unknown diet handled conservatively (never falls back to veg/nonveg)
    bad_diet_ctx = build_safety_context(_make_user(diet="pescatarian"))
    assert bad_diet_ctx.is_valid is False
    bad_dec = evaluate_menu_item_safety(bad_diet_ctx, _make_dish(veg_type="veg"))
    assert bad_dec.safe is False
    assert bad_dec.reason == SafetyRejectionReason.INVALID_CONTEXT

    direct_invalid = get_personalized_recommendations(
        db_session,
        diet="unknown_diet",
        allergens=[],
        food_preferences=[],
        city="Bengaluru",
        latitude=None,
        longitude=None,
        default_budget=None,
    )
    assert direct_invalid["recommended_dishes"] == []

    # 27-29: Endpoint ignores caller-supplied query params trying to spoof user_id/diet/allergens
    reg = client.post(
        "/api/auth/register",
        json={
            "email": "strict_owner@example.com",
            "password": "Password123!",
            "diet": "jain",
            "allergens": ["peanut", "dairy"],
            "default_budget": 100,
        },
    )
    assert reg.status_code == 201
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    spoof_resp = client.get(
        "/api/restaurants/recommendations",
        params={"user_id": "other_user", "diet": "nonveg", "allergens": ""},
        headers=headers,
    )
    assert spoof_resp.status_code == 200
    payload = spoof_resp.json()
    assert payload["diet"] == "jain"
    assert payload["excluded_allergens"] == ["dairy", "peanut"]
    # Note: default_budget=100 is soft — dishes > 100 can still appear with within_budget=False,
    # while ALL dishes satisfy Jain + no dairy/peanut
    assert len(payload["recommended_dishes"]) > 0
    for rec in payload["recommended_dishes"]:
        dish = rec["item"]
        assert dish["veg_type"] == "veg"
        assert dish["jain_friendly"] is True
        assert "peanut" not in dish["allergens"]
        assert "dairy" not in dish["allergens"]

    # 31: Eval token contract compatibility
    ev = client.post(
        "/api/eval/token",
        json={"diet": "eggetarian", "allergens": ["egg"], "city": "Bengaluru", "budget": 500},
    )
    assert ev.status_code == 200
    assert list(ev.json().keys()) == ["token"]
    ev_recs = client.get(
        "/api/restaurants/recommendations",
        headers={"Authorization": f"Bearer {ev.json()['token']}"},
    )
    assert ev_recs.status_code == 200
    for rec in ev_recs.json()["recommended_dishes"]:
        assert rec["item"]["veg_type"] != "egg"


# ---------------------------------------------------------------------------
# Migration 008 isolated SQLite upgrade & unverified legacy row safety
# ---------------------------------------------------------------------------


def test_migration_008_distinguishes_official_verified_from_legacy_unverified_dishes(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "m5_migration_008.db"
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
    assert apply_migrations(engine) != []

    SM = sessionmaker(autocommit=False, autoflush=False, bind=engine, class_=Session)
    with SM() as session:
        seed_database(session)
        rest = session.scalar(select(Restaurant).where(Restaurant.dataset_id == "R001"))
        assert rest is not None
        legacy_dish = MenuItem(
            restaurant_id=rest.id,
            dataset_id=None,
            name="Legacy Mystery Curry",
            veg_type="veg",
            jain_friendly=False,
            allergens=[],
            allergens_verified=False,
            price=180.0,
            is_vegetarian=True,
            is_available=True,
        )
        session.add(legacy_dish)
        session.commit()
        legacy_id = legacy_dish.id

    # Simulate pre-008 state: reset allergens_verified to FALSE on all rows & remove 008 version
    with engine.begin() as conn:
        conn.execute(text("UPDATE menu_items SET allergens_verified = FALSE"))
        conn.execute(
            text("DELETE FROM schema_migrations WHERE version = :v8"),
            {"v8": MIGRATION_VERSION_008},
        )

    assert apply_migrations(engine) == [MIGRATION_VERSION_008]
    assert apply_migrations(engine) == []  # Idempotent

    assert "allergens_verified" in {c["name"] for c in inspect(engine).get_columns("menu_items")}

    with SM() as session:
        legacy_row = session.get(MenuItem, legacy_id)
        official_empty = session.scalar(
            select(MenuItem).where(MenuItem.dataset_id == "D0001")
        )
        assert legacy_row is not None
        assert official_empty is not None
        assert legacy_row.allergens_verified is False
        assert official_empty.allergens_verified is True

        # Allergen-sensitive recommendation excludes unverified legacy [] dish, keeps verified official [] dish
        recs = get_personalized_recommendations(
            session,
            diet="veg",
            allergens=["peanut"],
            food_preferences=["Legacy Mystery Curry"],
            city="Bengaluru",
            latitude=None,
            longitude=None,
            default_budget=None,
            limit_dishes=100,
        )
        rec_names = {entry["item"]["name"] for entry in recs["recommended_dishes"]}
        assert "Legacy Mystery Curry" not in rec_names

    engine.dispose()


# ---------------------------------------------------------------------------
# M5.1.1 — Official taxonomy, unsupported allergens, malformed inputs & catalog diet filter
# ---------------------------------------------------------------------------


def test_supported_allergen_taxonomy_matches_official_dataset_and_distinguishes_nuts() -> None:
    """Tests 1-6: Official dataset taxonomy sync, case/whitespace normalization, no false equivalence."""
    dishes = json.loads(OFFICIAL_DISHES_PATH.read_text(encoding="utf-8"))
    dataset_allergens = {
        str(a).strip().lower()
        for dish in dishes
        for a in dish["allergens"]
    }
    assert SUPPORTED_DATASET_ALLERGENS == dataset_allergens
    assert SUPPORTED_DATASET_ALLERGENS == frozenset(
        {"dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"}
    )

    # Distinct categories: peanut != tree_nut, cashew is unsupported and != tree_nut
    assert get_unsupported_allergens(["  PEANUT ", "Tree_Nut"]) == ()
    assert get_unsupported_allergens(["cashew"]) == ("cashew",)
    assert get_unsupported_allergens(["sesame_seed", "PEANUT"]) == ("sesame_seed",)

    tree_nut_only = _make_dish(allergens=["tree_nut"], allergens_verified=True)
    peanut_ctx = build_safety_context(_make_user(diet="veg", allergens=["peanut"]))
    assert evaluate_menu_item_safety(peanut_ctx, tree_nut_only).safe is True

    cashew_ctx = build_safety_context(_make_user(diet="veg", allergens=["cashew"]))
    cashew_dec = evaluate_menu_item_safety(cashew_ctx, tree_nut_only)
    assert cashew_dec.safe is False
    assert cashew_dec.reason == SafetyRejectionReason.UNSUPPORTED_ALLERGEN_COVERAGE


def test_unsupported_allergens_fail_conservatively_without_false_match_claims() -> None:
    """Tests 7-13: Unsupported user allergies fail safely even on verified empty dishes."""
    verified_empty = _make_dish(allergens=[], allergens_verified=True)
    peanut_dish = _make_dish(allergens=["peanut"], allergens_verified=True)

    # Supported-only user succeeds on verified empty dish
    supported_ctx = build_safety_context(_make_user(diet="veg", allergens=["peanut"]))
    assert evaluate_menu_item_safety(supported_ctx, verified_empty).safe is True

    # Unsupported allergen user fails explicitly with UNSUPPORTED_ALLERGEN_COVERAGE
    sesame_ctx = build_safety_context(_make_user(diet="veg", allergens=["Sesame"]))
    dec = evaluate_menu_item_safety(sesame_ctx, verified_empty)
    assert dec.safe is False
    assert dec.reason == SafetyRejectionReason.UNSUPPORTED_ALLERGEN_COVERAGE
    assert dec.matched_allergens == ()
    assert "contains sesame" not in dec.message.lower()

    # Multiple allergens including one unsupported fails conservatively when known allergen doesn't hit
    mixed_ctx = build_safety_context(
        _make_user(diet="veg", allergens=["peanut", "sesame"], is_eval=True)
    )
    mixed_empty = evaluate_menu_item_safety(mixed_ctx, verified_empty)
    assert mixed_empty.safe is False
    assert mixed_empty.reason == SafetyRejectionReason.UNSUPPORTED_ALLERGEN_COVERAGE

    # Known hit alongside unsupported still rejects factually as ALLERGEN_MATCH
    mixed_hit = evaluate_menu_item_safety(mixed_ctx, peanut_dish)
    assert mixed_hit.safe is False
    assert mixed_hit.reason == SafetyRejectionReason.ALLERGEN_MATCH
    assert mixed_hit.matched_allergens == ("peanut",)


def test_malformed_allergen_collections_and_stored_profiles_rejected() -> None:
    """Tests 14-20: Reject str/bytes/non-str/blank entries and fail conservatively on malformed DB rows."""
    for bad_collection in (
        None,
        "peanut",
        b"peanut",
        {"peanut": True},
        123,
        [123],
        [True],
        [None],
        [""],
        ["   "],
        ["peanut", ""],
    ):
        with pytest.raises(ValidationDomainError):
            normalize_allergen_list(bad_collection)  # type: ignore[arg-type]

    assert normalize_allergen_list(["  Tree_Nut ", "DAIRY", "tree_nut"]) == ["tree_nut", "dairy"]

    # Malformed stored DB User.allergens values never silently degrade into permissive empty []
    for bad_stored in (None, "peanut", b"peanut", {"a": 1}, [123], [""], ["peanut", "  "]):
        corrupt_user = User(
            user_id="usr_corrupt",
            diet="veg",
            allergens=bad_stored,  # type: ignore[arg-type]
        )
        ctx = build_safety_context(corrupt_user)
        assert ctx.is_valid is False
        dec = evaluate_menu_item_safety(ctx, _make_dish(allergens=[], allergens_verified=True))
        assert dec.safe is False
        assert dec.reason == SafetyRejectionReason.INVALID_CONTEXT
        assert str(bad_stored) not in dec.message or bad_stored is None

    # Direct evaluate_allergen_safety also rejects malformed string/element inputs conservatively
    str_dec = evaluate_allergen_safety(
        dish_allergens=[],
        excluded_allergens="peanut",  # type: ignore[arg-type]
        allergens_verified=True,
    )
    assert str_dec.safe is False
    assert str_dec.reason == SafetyRejectionReason.INVALID_CONTEXT

    # Immutability preserved
    frozen_ctx = build_safety_context(_make_user(diet="veg", allergens=["sesame"]))
    with pytest.raises(FrozenInstanceError):
        frozen_ctx.unsupported_allergens = ()  # type: ignore[misc]


def test_allergen_api_paths_register_profile_update_and_eval_token(
    client: TestClient,
    db_session: Session,
) -> None:
    """Tests 21-27: Consistent validation, preservation, and conservative eval/recommendations across all 3 paths."""
    seed_database(db_session)

    # 22: Registration rejects malformed allergen payloads
    for bad_payload in ("peanut", [123], [""], ["   "], [None]):
        bad_reg = client.post(
            "/api/auth/register",
            json={
                "email": "bad_allergen@example.com",
                "password": "Password123!",
                "diet": "veg",
                "allergens": bad_payload,
            },
        )
        assert bad_reg.status_code == 422, (bad_payload, bad_reg.text)

    # 21: Registration normalizes and preserves unsupported valid allergens
    good_reg = client.post(
        "/api/auth/register",
        json={
            "email": "unsupported_user@example.com",
            "password": "Password123!",
            "diet": "veg",
            "allergens": ["Peanut", "  Cashew  ", "Sesame", "cashew"],
        },
    )
    assert good_reg.status_code == 201
    user_data = good_reg.json()["user"]
    assert user_data["allergens"] == ["peanut", "cashew", "sesame"]
    headers = {"Authorization": f"Bearer {good_reg.json()['access_token']}"}

    # Unsupported allergen prevents recommendations instead of falsely approving dishes
    rec_unsupported = client.get("/api/restaurants/recommendations", headers=headers)
    assert rec_unsupported.status_code == 200
    assert rec_unsupported.json()["excluded_allergens"] == ["cashew", "peanut", "sesame"]
    assert rec_unsupported.json()["recommended_dishes"] == []
    assert rec_unsupported.json()["recommended_restaurants"] == []

    # 23-24: Partial update cannot erase restrictions & rejects malformed payloads without wiping stored state
    city_upd = client.patch("/api/users/me", json={"city": "Chennai"}, headers=headers)
    assert city_upd.status_code == 200
    assert city_upd.json()["allergens"] == ["peanut", "cashew", "sesame"]

    null_upd = client.patch("/api/users/me", json={"allergens": None}, headers=headers)
    assert null_upd.status_code == 200
    assert null_upd.json()["allergens"] == ["peanut", "cashew", "sesame"]

    for bad_upd in ("peanut", [123], ["  "]):
        err_upd = client.patch("/api/users/me", json={"allergens": bad_upd}, headers=headers)
        assert err_upd.status_code == 422
    assert client.get("/api/users/me", headers=headers).json()["allergens"] == [
        "peanut",
        "cashew",
        "sesame",
    ]

    # Updating to supported-only unlocks safe recommendations
    ok_upd = client.patch("/api/users/me", json={"allergens": ["  PEANUT  "]}, headers=headers)
    assert ok_upd.status_code == 200
    assert ok_upd.json()["allergens"] == ["peanut"]
    rec_supported = client.get("/api/restaurants/recommendations", headers=headers)
    assert rec_supported.status_code == 200
    assert len(rec_supported.json()["recommended_dishes"]) > 0
    assert all(
        "peanut" not in d["item"]["allergens"]
        for d in rec_supported.json()["recommended_dishes"]
    )

    # 25-26: Eval token preserves exact {"token": ...} contract and blocks unsupported allergies conservatively
    eval_bad = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["  "], "city": "Bengaluru", "budget": 500},
    )
    assert eval_bad.status_code == 422

    eval_unsup = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["Sesame"], "city": "Bengaluru", "budget": 500},
    )
    assert eval_unsup.status_code == 200
    assert list(eval_unsup.json().keys()) == ["token"]
    eval_headers = {"Authorization": f"Bearer {eval_unsup.json()['token']}"}
    assert client.get("/api/users/me", headers=eval_headers).json()["allergens"] == ["sesame"]
    eval_recs = client.get("/api/restaurants/recommendations", headers=eval_headers)
    assert eval_recs.status_code == 200
    assert eval_recs.json()["recommended_dishes"] == []
    assert eval_recs.json()["recommended_restaurants"] == []


def test_preference_catalog_diet_filter_validation(
    client: TestClient,
    db_session: Session,
) -> None:
    """Tests 28-34: All 4 valid diets work, omitted/blank is unrestricted, invalid raises 400."""
    seed_database(db_session)

    # Unrestricted when omitted or blank
    unrestricted = client.get("/api/preferences/catalog")
    assert unrestricted.status_code == 200
    assert unrestricted.json()["count"] == 46

    blank_diet = client.get("/api/preferences/catalog", params={"diet": "   "})
    assert blank_diet.status_code == 200
    assert blank_diet.json()["count"] == 46

    # Supported diets
    veg = client.get("/api/preferences/catalog", params={"diet": "veg"}).json()
    nonveg = client.get("/api/preferences/catalog", params={"diet": "nonveg"}).json()
    jain = client.get("/api/preferences/catalog", params={"diet": "jain"}).json()
    egg = client.get("/api/preferences/catalog", params={"diet": "eggetarian"}).json()

    assert 0 < len(jain["items"]) < len(veg["items"]) <= len(egg["items"]) <= len(nonveg["items"]) == 46
    assert all("veg" in item["veg_types"] for item in veg["items"])
    assert all(item["jain_friendly"] is True and "veg" in item["veg_types"] for item in jain["items"])
    assert all(any(vt in {"veg", "egg"} for vt in item["veg_types"]) for item in egg["items"])

    # Invalid non-empty diet filters must return 400 and never silently return all 46
    for bad_diet in ("keto", "pescatarian", "vegan", "invalid"):
        resp = client.get("/api/preferences/catalog", params={"diet": bad_diet})
        assert resp.status_code == 400, (bad_diet, resp.text)
        assert "supported values" in resp.json()["detail"].lower()

        with pytest.raises(ValidationDomainError, match="Unsupported diet filter"):
            build_preference_catalog(db_session, diet=bad_diet)
