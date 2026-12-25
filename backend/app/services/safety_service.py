"""Centralized, reusable backend safety enforcement layer for Twiggy Genie.

All dietary, allergen, and explicit hard-budget safety decisions are evaluated here
using the authenticated user's persisted profile and authoritative database records.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
from functools import lru_cache
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import (
    ConflictError,
    ForbiddenError,
    UnauthorizedError,
    ValidationDomainError,
)

if TYPE_CHECKING:
    from app.models.entities import MenuItem, User

VALID_DIETS: frozenset[str] = frozenset({"veg", "nonveg", "jain", "eggetarian"})
VALID_DISH_VEG_TYPES: frozenset[str] = frozenset({"veg", "egg", "nonveg"})
SUPPORTED_DATASET_ALLERGENS: frozenset[str] = frozenset(
    {"dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"}
)

EGG_ALLERGY_CONFLICT_MESSAGE = (
    "Eggetarian includes eggs and is incompatible with your declared egg allergy. "
    "Change your dietary preference or remove 'egg' from allergens."
)


class BudgetScope(str, Enum):
    """Explicit scope for a hard ordering budget constraint."""

    PER_DISH = "per_dish"
    ORDER_TOTAL = "order_total"


class SafetyRejectionReason(str, Enum):
    """Structured reason codes for safety evaluation outcomes."""

    DIETARY_INCOMPATIBLE = "dietary_incompatible"
    ALLERGEN_MATCH = "allergen_match"
    UNSUPPORTED_ALLERGEN_COVERAGE = "unsupported_allergen_coverage"
    UNKNOWN_ALLERGEN_METADATA = "unknown_allergen_metadata"
    BUDGET_EXCEEDED = "budget_exceeded"
    INVALID_CONTEXT = "invalid_context"


@dataclass(frozen=True)
class TrustedSafetyContext:
    """Immutable safety profile built strictly from verified backend user state."""

    user_id: str
    diet: str | None
    excluded_allergens: tuple[str, ...] = ()
    unsupported_allergens: tuple[str, ...] = ()
    default_budget: Decimal | None = None
    explicit_budget: Decimal | None = None
    budget_scope: BudgetScope | None = None
    is_eval: bool = False
    is_valid: bool = True

    @property
    def excluded_allergen_set(self) -> frozenset[str]:
        """Return deduplicated canonical allergen exclusions."""
        return frozenset(self.excluded_allergens)

    @property
    def has_unsupported_allergens(self) -> bool:
        """Return True when any declared exclusion falls outside official dataset coverage."""
        return bool(self.unsupported_allergens or get_unsupported_allergens(self.excluded_allergens))


@dataclass(frozen=True)
class SafetyDecision:
    """Typed result returned by centralized safety policy evaluators."""

    safe: bool
    reason: SafetyRejectionReason | None = None
    message: str = ""
    matched_allergens: tuple[str, ...] = ()
    budget_scope: BudgetScope | None = None
    authoritative_amount: Decimal | None = None
    budget_limit: Decimal | None = None


def normalize_diet(diet: str | None) -> str | None:
    """Normalize supported diet strings without silently converting unknown values."""
    if diet is None or not isinstance(diet, str):
        return None
    cleaned = " ".join(diet.strip().lower().split())
    if cleaned == "egg":
        cleaned = "eggetarian"
    return cleaned if cleaned in VALID_DIETS else None


def parse_optional_diet_filter(diet: str | None) -> str | None:
    """Parse an optional diet filter: None/blank means unrestricted; invalid non-empty raises."""
    if diet is None:
        return None
    if not isinstance(diet, str):
        raise ValidationDomainError(
            "Unsupported diet filter. Supported values: veg, nonveg, jain, eggetarian."
        )
    if not diet.strip():
        return None
    normalized = normalize_diet(diet)
    if normalized is None:
        raise ValidationDomainError(
            "Unsupported diet filter. Supported values: veg, nonveg, jain, eggetarian."
        )
    return normalized


@lru_cache(maxsize=64)
def _normalize_dish_veg_type_cached(raw: str) -> str | None:
    cleaned = " ".join(raw.strip().lower().split())
    if cleaned == "eggetarian":
        cleaned = "egg"
    return cleaned if cleaned in VALID_DISH_VEG_TYPES else None


def normalize_dish_veg_type(veg_type: str | None) -> str | None:
    """Normalize MenuItem.veg_type values strictly to veg, egg, or nonveg."""
    if veg_type is None or not isinstance(veg_type, str):
        return None
    return _normalize_dish_veg_type_cached(veg_type)


@lru_cache(maxsize=256)
def _normalize_allergen_cached(raw: str) -> str | None:
    cleaned = " ".join(raw.strip().lower().split())
    return cleaned or None


def normalize_allergen(value: str | None) -> str | None:
    """Normalize case and internal/surrounding whitespace for a single string allergen label."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValidationDomainError("Each allergen entry must be a text string.")
    return _normalize_allergen_cached(value)


def normalize_allergen_list(
    values: Sequence[str] | set[str] | frozenset[str] | None,
) -> list[str]:
    """Validate, normalize, and deduplicate a collection of non-blank allergen strings.

    Rejects strings, bytes, dicts, None, non-string elements, and blank entries rather
    than iterating characters or silently dropping malformed entries.
    """
    if isinstance(values, (str, bytes, bytearray, dict)) or not isinstance(
        values, (list, tuple, set, frozenset)
    ):
        raise ValidationDomainError("Allergens must be provided as a list of allergen names.")

    seen: set[str] = set()
    normalized: list[str] = []
    for item in values:
        if not isinstance(item, str):
            raise ValidationDomainError("Each allergen entry must be a text string.")
        cleaned = normalize_allergen(item)
        if not cleaned:
            raise ValidationDomainError("Allergen entries must not be blank.")
        if cleaned not in seen:
            seen.add(cleaned)
            normalized.append(cleaned)
    return normalized


def normalize_allergens(
    values: Sequence[str] | set[str] | frozenset[str] | None,
) -> frozenset[str]:
    """Normalize an optional allergen collection, validating structure whenever provided."""
    if values is None:
        return frozenset()
    return frozenset(normalize_allergen_list(values))


def get_unsupported_allergens(
    values: Sequence[str] | set[str] | frozenset[str] | None,
) -> tuple[str, ...]:
    """Return sorted normalized allergen labels not covered by SUPPORTED_DATASET_ALLERGENS."""
    normalized = normalize_allergens(values)
    return tuple(sorted(a for a in normalized if a not in SUPPORTED_DATASET_ALLERGENS))


def has_egg_diet_allergy_conflict(
    diet: str | None,
    allergens: Iterable[str] | None,
) -> bool:
    """Return True when diet is eggetarian and 'egg' is declared as an allergen."""
    return normalize_diet(diet) == "eggetarian" and "egg" in normalize_allergens(allergens)


def validate_diet_allergen_compatibility(
    diet: str | None,
    allergens: Iterable[str] | None,
) -> None:
    """Reject contradictory eggetarian + egg-allergy combinations for normal user profiles."""
    if has_egg_diet_allergy_conflict(diet, allergens):
        raise ValidationDomainError(EGG_ALLERGY_CONFLICT_MESSAGE)


def to_money_decimal(value: Decimal | float | int | str) -> Decimal:
    """Convert a numeric or string monetary value into a 2-decimal-place Decimal."""
    if isinstance(value, bool):
        raise ValidationDomainError("Monetary amount must be numeric.")
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValidationDomainError("Invalid monetary amount.") from exc
    if not dec.is_finite():
        raise ValidationDomainError("Monetary amount must be finite.")
    return dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def compute_authoritative_total(
    line_items: Sequence[tuple[Decimal | float | int | str, int]],
) -> Decimal:
    """Compute exact Decimal total from authoritative unit prices and positive quantities."""
    total = Decimal("0.00")
    for unit_price, quantity in line_items:
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
            raise ValidationDomainError("Item quantity must be a positive integer.")
        unit_dec = to_money_decimal(unit_price)
        if unit_dec < Decimal("0.00"):
            raise ValidationDomainError("Item price must not be negative.")
        total = to_money_decimal(total + (unit_dec * quantity))
    return total


def build_safety_context(
    user: "User",
    *,
    explicit_budget: Decimal | float | int | str | None = None,
    budget_scope: BudgetScope | None = None,
) -> TrustedSafetyContext:
    """Build an immutable TrustedSafetyContext strictly from the authenticated User row.

    Ignores no security checks: caller/LLM overrides are never accepted by this builder.
    """
    if user is None:
        return TrustedSafetyContext(user_id="", diet=None, is_valid=False)

    cleaned_user_id = (getattr(user, "user_id", None) or "").strip()
    normalized_diet = normalize_diet(getattr(user, "diet", None))
    raw_allergens = getattr(user, "allergens", None)

    if raw_allergens is None:
        return TrustedSafetyContext(
            user_id=cleaned_user_id,
            diet=normalized_diet,
            is_eval=bool(getattr(user, "is_eval", False)),
            is_valid=False,
        )

    try:
        excluded_list = normalize_allergen_list(raw_allergens)
    except ValidationDomainError:
        return TrustedSafetyContext(
            user_id=cleaned_user_id,
            diet=normalized_diet,
            is_eval=bool(getattr(user, "is_eval", False)),
            is_valid=False,
        )

    excluded = tuple(excluded_list)
    unsupported = get_unsupported_allergens(excluded)

    default_budget_dec: Decimal | None = None
    raw_default_budget = getattr(user, "default_budget", None)
    if raw_default_budget is not None:
        try:
            default_budget_dec = to_money_decimal(raw_default_budget)
        except ValidationDomainError:
            return TrustedSafetyContext(
                user_id=cleaned_user_id,
                diet=normalized_diet,
                excluded_allergens=excluded,
                unsupported_allergens=unsupported,
                is_eval=bool(getattr(user, "is_eval", False)),
                is_valid=False,
            )

    explicit_budget_dec: Decimal | None = None
    context_valid = bool(cleaned_user_id) and (normalized_diet is not None)

    if explicit_budget is not None:
        try:
            explicit_budget_dec = to_money_decimal(explicit_budget)
        except ValidationDomainError:
            context_valid = False
        if budget_scope is None or not isinstance(budget_scope, BudgetScope):
            context_valid = False
        elif explicit_budget_dec is not None and explicit_budget_dec <= Decimal("0.00"):
            context_valid = False
    elif budget_scope is not None:
        context_valid = False

    return TrustedSafetyContext(
        user_id=cleaned_user_id,
        diet=normalized_diet,
        excluded_allergens=excluded,
        unsupported_allergens=unsupported,
        default_budget=default_budget_dec,
        explicit_budget=explicit_budget_dec,
        budget_scope=budget_scope,
        is_eval=bool(getattr(user, "is_eval", False)),
        is_valid=context_valid,
    )


def evaluate_diet_safety(
    *,
    veg_type: str | None,
    jain_friendly: bool | None,
    diet: str | None,
) -> SafetyDecision:
    """Evaluate dish compatibility against the user's verified dietary restriction."""
    eff_diet = normalize_diet(diet)
    if eff_diet is None:
        return SafetyDecision(
            safe=False,
            reason=SafetyRejectionReason.INVALID_CONTEXT,
            message="Dietary preference is missing or unrecognized.",
        )

    eff_veg_type = normalize_dish_veg_type(veg_type)
    if eff_veg_type is None:
        return SafetyDecision(
            safe=False,
            reason=SafetyRejectionReason.DIETARY_INCOMPATIBLE,
            message="Dish dietary classification is missing or unrecognized.",
        )

    if eff_diet == "nonveg":
        return SafetyDecision(safe=True)

    if eff_diet == "veg":
        if eff_veg_type == "veg":
            return SafetyDecision(safe=True)
        return SafetyDecision(
            safe=False,
            reason=SafetyRejectionReason.DIETARY_INCOMPATIBLE,
            message="This dish does not satisfy a vegetarian dietary preference.",
        )

    if eff_diet == "jain":
        if eff_veg_type == "veg" and jain_friendly is True:
            return SafetyDecision(safe=True)
        return SafetyDecision(
            safe=False,
            reason=SafetyRejectionReason.DIETARY_INCOMPATIBLE,
            message="This dish is not marked Jain-friendly.",
        )

    if eff_diet == "eggetarian":
        if eff_veg_type in {"veg", "egg"}:
            return SafetyDecision(safe=True)
        return SafetyDecision(
            safe=False,
            reason=SafetyRejectionReason.DIETARY_INCOMPATIBLE,
            message="This dish is not compatible with an eggetarian diet.",
        )

    return SafetyDecision(
        safe=False,
        reason=SafetyRejectionReason.INVALID_CONTEXT,
        message="Dietary preference could not be verified.",
    )


def evaluate_allergen_safety(
    *,
    dish_allergens: Sequence[str] | None,
    excluded_allergens: Sequence[str] | set[str] | frozenset[str] | None,
    veg_type: str | None = None,
    allergens_verified: bool = False,
) -> SafetyDecision:
    """Evaluate dish allergen safety using verified taxonomy coverage, dish metadata, and veg_type."""
    if excluded_allergens is None:
        return SafetyDecision(safe=True)

    try:
        excluded = normalize_allergens(excluded_allergens)
    except ValidationDomainError:
        return SafetyDecision(
            safe=False,
            reason=SafetyRejectionReason.INVALID_CONTEXT,
            message="Allergen exclusion context is malformed and cannot be verified.",
        )

    if not excluded:
        return SafetyDecision(safe=True)

    eff_veg_type = normalize_dish_veg_type(veg_type)
    if "egg" in excluded and eff_veg_type == "egg":
        return SafetyDecision(
            safe=False,
            reason=SafetyRejectionReason.ALLERGEN_MATCH,
            message="Dish contains egg based on its dietary classification.",
            matched_allergens=("egg",),
        )

    if dish_allergens is not None:
        if isinstance(dish_allergens, (str, bytes, bytearray, dict)) or not isinstance(
            dish_allergens, (list, tuple, set, frozenset)
        ):
            return SafetyDecision(
                safe=False,
                reason=SafetyRejectionReason.UNKNOWN_ALLERGEN_METADATA,
                message="Dish allergen metadata is malformed and cannot be confirmed safe.",
            )
        if dish_allergens:
            try:
                present = normalize_allergens(dish_allergens)
            except ValidationDomainError:
                return SafetyDecision(
                    safe=False,
                    reason=SafetyRejectionReason.UNKNOWN_ALLERGEN_METADATA,
                    message="Dish allergen metadata is malformed and cannot be confirmed safe.",
                )
            overlap = tuple(sorted(present & excluded))
            if overlap:
                return SafetyDecision(
                    safe=False,
                    reason=SafetyRejectionReason.ALLERGEN_MATCH,
                    message="Dish contains one or more excluded allergens.",
                    matched_allergens=overlap,
                )

    unsupported = tuple(sorted(a for a in excluded if a not in SUPPORTED_DATASET_ALLERGENS))
    if unsupported:
        return SafetyDecision(
            safe=False,
            reason=SafetyRejectionReason.UNSUPPORTED_ALLERGEN_COVERAGE,
            message=(
                "Allergen safety cannot be verified because one or more declared allergen "
                "restrictions are outside the dataset's supported allergen coverage."
            ),
        )

    if dish_allergens is None:
        return SafetyDecision(
            safe=False,
            reason=SafetyRejectionReason.UNKNOWN_ALLERGEN_METADATA,
            message="Allergen metadata for this dish is unavailable and cannot be confirmed safe.",
        )

    if not allergens_verified:
        return SafetyDecision(
            safe=False,
            reason=SafetyRejectionReason.UNKNOWN_ALLERGEN_METADATA,
            message="Allergen metadata for this dish is unverified and cannot be confirmed safe.",
        )

    return SafetyDecision(safe=True)


def evaluate_budget_safety(
    *,
    dish_price: Decimal | float | int | str | None = None,
    cart_or_order_total: Decimal | float | int | str | None = None,
    explicit_budget: Decimal | float | int | str | None = None,
    budget_scope: BudgetScope | None = None,
) -> SafetyDecision:
    """Evaluate an explicit hard budget constraint for its declared scope.

    Note: Profile `default_budget` is NOT passed here because it is a soft
    recommendation ranking preference, not a hard checkout constraint.
    """
    if explicit_budget is None and budget_scope is None:
        return SafetyDecision(safe=True)

    if explicit_budget is None or budget_scope is None or not isinstance(budget_scope, BudgetScope):
        return SafetyDecision(
            safe=False,
            reason=SafetyRejectionReason.INVALID_CONTEXT,
            message="Explicit budget and budget scope must both be specified.",
        )

    try:
        limit_dec = to_money_decimal(explicit_budget)
    except ValidationDomainError:
        return SafetyDecision(
            safe=False,
            reason=SafetyRejectionReason.INVALID_CONTEXT,
            message="Budget limit must be a valid positive amount.",
        )

    if limit_dec <= Decimal("0.00"):
        return SafetyDecision(
            safe=False,
            reason=SafetyRejectionReason.INVALID_CONTEXT,
            message="Budget limit must be greater than zero.",
        )

    target_raw = dish_price if budget_scope == BudgetScope.PER_DISH else cart_or_order_total
    if target_raw is None:
        return SafetyDecision(
            safe=False,
            reason=SafetyRejectionReason.INVALID_CONTEXT,
            message="Authoritative monetary total is required for the requested budget scope.",
            budget_scope=budget_scope,
            budget_limit=limit_dec,
        )

    try:
        amount_dec = to_money_decimal(target_raw)
    except ValidationDomainError:
        return SafetyDecision(
            safe=False,
            reason=SafetyRejectionReason.INVALID_CONTEXT,
            message="Authoritative price is invalid.",
            budget_scope=budget_scope,
            budget_limit=limit_dec,
        )

    if amount_dec < Decimal("0.00"):
        return SafetyDecision(
            safe=False,
            reason=SafetyRejectionReason.INVALID_CONTEXT,
            message="Authoritative price must not be negative.",
            budget_scope=budget_scope,
            authoritative_amount=amount_dec,
            budget_limit=limit_dec,
        )

    if amount_dec > limit_dec:
        scope_label = "dish price" if budget_scope == BudgetScope.PER_DISH else "order total"
        return SafetyDecision(
            safe=False,
            reason=SafetyRejectionReason.BUDGET_EXCEEDED,
            message=f"Authoritative {scope_label} exceeds the explicit budget limit.",
            budget_scope=budget_scope,
            authoritative_amount=amount_dec,
            budget_limit=limit_dec,
        )

    return SafetyDecision(
        safe=True,
        budget_scope=budget_scope,
        authoritative_amount=amount_dec,
        budget_limit=limit_dec,
    )


def evaluate_menu_item_safety(
    context: TrustedSafetyContext,
    menu_item: "MenuItem",
    *,
    current_cart_total: Decimal | float | int | str | None = None,
    quantity: int = 1,
) -> SafetyDecision:
    """Evaluate dietary, allergen, and optional explicit budget safety for an authoritative MenuItem."""
    if (
        context is None
        or not isinstance(context, TrustedSafetyContext)
        or not context.is_valid
        or not context.user_id.strip()
        or menu_item is None
    ):
        return SafetyDecision(
            safe=False,
            reason=SafetyRejectionReason.INVALID_CONTEXT,
            message="Trusted safety context or menu item is invalid.",
        )

    diet_decision = evaluate_diet_safety(
        veg_type=getattr(menu_item, "veg_type", None),
        jain_friendly=getattr(menu_item, "jain_friendly", None),
        diet=context.diet,
    )
    if not diet_decision.safe:
        return diet_decision

    allergen_decision = evaluate_allergen_safety(
        dish_allergens=getattr(menu_item, "allergens", None),
        excluded_allergens=context.excluded_allergens,
        veg_type=getattr(menu_item, "veg_type", None),
        allergens_verified=bool(getattr(menu_item, "allergens_verified", False)),
    )
    if not allergen_decision.safe:
        return allergen_decision

    if context.explicit_budget is None:
        return SafetyDecision(safe=True)

    raw_price = getattr(menu_item, "price", None)
    if raw_price is None:
        return SafetyDecision(
            safe=False,
            reason=SafetyRejectionReason.INVALID_CONTEXT,
            message="Menu item price is unavailable.",
        )

    if context.budget_scope == BudgetScope.PER_DISH:
        return evaluate_budget_safety(
            dish_price=raw_price,
            explicit_budget=context.explicit_budget,
            budget_scope=BudgetScope.PER_DISH,
        )

    if context.budget_scope == BudgetScope.ORDER_TOTAL:
        if current_cart_total is None:
            return SafetyDecision(
                safe=False,
                reason=SafetyRejectionReason.INVALID_CONTEXT,
                message="Current cart total is required for order-total budget evaluation.",
                budget_scope=BudgetScope.ORDER_TOTAL,
                budget_limit=context.explicit_budget,
            )
        try:
            existing_dec = to_money_decimal(current_cart_total)
            line_dec = compute_authoritative_total([(raw_price, quantity)])
            projected_dec = to_money_decimal(existing_dec + line_dec)
        except ValidationDomainError as exc:
            return SafetyDecision(
                safe=False,
                reason=SafetyRejectionReason.INVALID_CONTEXT,
                message=exc.message,
                budget_scope=BudgetScope.ORDER_TOTAL,
                budget_limit=context.explicit_budget,
            )
        return evaluate_budget_safety(
            cart_or_order_total=projected_dec,
            explicit_budget=context.explicit_budget,
            budget_scope=BudgetScope.ORDER_TOTAL,
        )

    return SafetyDecision(
        safe=False,
        reason=SafetyRejectionReason.INVALID_CONTEXT,
        message="Budget scope is missing or unsupported.",
    )


def load_trusted_safety_context(
    db: Session,
    user_id: str,
    *,
    for_update: bool = False,
    provided_context: TrustedSafetyContext | None = None,
) -> TrustedSafetyContext:
    """Resolve the authoritative TrustedSafetyContext from the latest database User record.

    Always fails closed if the user record is missing or the provided context does not
    match the requested user_id. Re-reads the DB user row so profile updates made after
    cart addition or order preview are enforced immediately.
    """
    from app.models.entities import User

    cleaned_user_id = (user_id or "").strip()
    if not cleaned_user_id:
        raise UnauthorizedError("Authenticated user identity is required.")

    if provided_context is not None:
        if (provided_context.user_id or "").strip() != cleaned_user_id:
            raise ForbiddenError("Safety context does not match authenticated user.")

    stmt = select(User).where(User.user_id == cleaned_user_id)
    if for_update and db.bind is not None and db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    # Force fresh DB state so concurrent or same-session profile updates are never missed
    stmt = stmt.execution_options(populate_existing=True)

    user = db.scalar(stmt)
    if user is None:
        raise UnauthorizedError("Authenticated user safety profile could not be verified.")

    return build_safety_context(user)


def assert_dish_safe(
    context: TrustedSafetyContext,
    menu_item: "MenuItem",
    *,
    cart_conflict: bool = False,
) -> None:
    """Raise a safe domain error if the authoritative MenuItem fails safety validation."""
    decision = evaluate_menu_item_safety(context, menu_item)
    if decision.safe:
        return

    if decision.reason == SafetyRejectionReason.INVALID_CONTEXT:
        raise ValidationDomainError(
            "Safety profile could not be verified. Please review your dietary and allergen settings."
        )

    if cart_conflict:
        raise ConflictError(
            "Your cart contains an item that no longer satisfies your dietary or allergen "
            "restrictions. Remove incompatible items or clear your cart before continuing."
        )

    raise ConflictError(
        decision.message or "Dish does not satisfy your dietary or allergen restrictions."
    )


# ---------------------------------------------------------------------------
# Profile-based allergy warning & explicit acknowledgement (bound to DB state)
# ---------------------------------------------------------------------------

ALLERGY_ACK_TTL_MINUTES = 15
VALID_ALLERGY_ACK_PURPOSES: frozenset[str] = frozenset({"cart_add", "cart_update", "checkout"})

_ALLERGEN_DISPLAY_LABELS: dict[str, str] = {
    "dairy": "dairy",
    "egg": "eggs",
    "gluten": "gluten",
    "peanut": "peanuts",
    "shellfish": "shellfish",
    "soy": "soy",
    "tree_nut": "tree nuts",
}


def _utc_now():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc)


def _ensure_utc(dt):
    from datetime import timezone

    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def format_allergy_warning_message(
    matched_allergens: Sequence[str],
    item_name: str | None = None,
) -> str:
    """Format clear account-holder allergy warning naming dish, allergens, and non-safe disclaimer."""
    labels = [
        _ALLERGEN_DISPLAY_LABELS.get(str(a).strip().lower(), str(a).strip().lower())
        for a in sorted({str(x).strip().lower() for x in matched_allergens if str(x).strip()})
    ]
    if not labels:
        joined = "an excluded allergen"
    elif len(labels) == 1:
        joined = labels[0]
    elif len(labels) == 2:
        joined = f"{labels[0]} and {labels[1]}"
    else:
        joined = ", ".join(labels[:-1]) + f", and {labels[-1]}"
    cleaned_name = (item_name or "").strip()
    dish_ref = f"'{cleaned_name}'" if cleaned_name else "This dish"
    return (
        f"You have declared an allergy to {joined}. "
        f"{dish_ref} contains {joined}. "
        "Are you ordering this for someone else who is not allergic? "
        "This acknowledgement does not make the dish safe for you."
    )


def derive_cart_restaurant_id(restaurant_ids: Iterable[int]) -> int | None:
    """Return the restaurant ID if the cart holds items from exactly 1 restaurant, else None."""
    distinct = {int(rid) for rid in restaurant_ids}
    return next(iter(distinct)) if len(distinct) == 1 else None


def compute_cart_state_fingerprint(
    restaurant_id: int | None,
    items: Sequence[tuple[int, int, Decimal | float | int | str]],
) -> str:
    """Compute canonical SHA-256 fingerprint for (restaurant_id, sorted(menu_item_id, qty, unit_price))."""
    import hashlib
    import json

    normalized = sorted(
        [
            {
                "menu_item_id": int(mid),
                "quantity": int(qty),
                "unit_price": str(to_money_decimal(price)),
            }
            for mid, qty, price in items
        ],
        key=lambda row: row["menu_item_id"],
    )
    payload = {"restaurant_id": restaurant_id, "items": normalized}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _canonical_sorted_allergens(values: Sequence[str]) -> list[str]:
    return sorted({str(a).strip().lower() for a in values if str(a).strip()})


def has_valid_allergen_acknowledgement(
    db: Session,
    *,
    user_id: str,
    menu_item_id: int,
    quantity: int,
    matched_allergens: Sequence[str],
    cart_fingerprint: str,
    now=None,
) -> bool:
    """Return True iff an explicit, user-confirmed, unexpired ack matches exact live state."""
    from app.models.entities import AllergyAcknowledgement

    current_time = _ensure_utc(now or _utc_now())
    expected = _canonical_sorted_allergens(matched_allergens)
    rows = db.scalars(
        select(AllergyAcknowledgement)
        .where(
            AllergyAcknowledgement.user_id == user_id,
            AllergyAcknowledgement.menu_item_id == menu_item_id,
            AllergyAcknowledgement.quantity == quantity,
            AllergyAcknowledgement.cart_fingerprint == cart_fingerprint,
            AllergyAcknowledgement.acknowledged_at.is_not(None),
        )
        .execution_options(populate_existing=True)
    ).all()
    for ack in rows:
        if current_time > _ensure_utc(ack.expires_at):
            continue
        if _canonical_sorted_allergens(ack.matched_allergens or []) == expected:
            return True
    return False


def validate_confirmed_allergen_token(
    db: Session,
    *,
    token: str,
    user_id: str,
    menu_item_id: int,
    quantity: int,
    matched_allergens: Sequence[str],
    cart_fingerprint: str,
    expected_purpose: str,
    now=None,
):
    """Validate an explicit user-confirmed single-use token before applying a cart mutation."""
    from app.models.entities import AllergyAcknowledgement

    cleaned_token = token.strip()
    if not cleaned_token:
        raise ConflictError("Allergy acknowledgement token is required.")
    if expected_purpose not in VALID_ALLERGY_ACK_PURPOSES:
        raise ValidationDomainError(f"Unsupported allergy acknowledgement purpose '{expected_purpose}'.")

    current_time = _ensure_utc(now or _utc_now())
    stmt = (
        select(AllergyAcknowledgement)
        .where(AllergyAcknowledgement.token == cleaned_token)
        .execution_options(populate_existing=True)
    )
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        # Global lock order: User -> Cart -> CartItem -> AllergyAcknowledgement
        stmt = stmt.with_for_update()
    ack = db.scalar(stmt)
    if ack is None:
        raise ConflictError("Invalid allergy acknowledgement token. Please review the warning again.")
    if ack.user_id != user_id:
        raise ForbiddenError("This allergy acknowledgement belongs to a different user.")
    if ack.purpose != expected_purpose:
        raise ConflictError(
            "This allergy acknowledgement was issued for a different action and cannot be reused here. "
            "Please review and confirm the warning again."
        )
    if ack.acknowledged_at is None:
        raise ConflictError(
            "Explicit user acknowledgement is required before adding this dish. "
            "Confirm the allergy warning first."
        )
    if ack.used_at is not None:
        raise ConflictError(
            "This allergy acknowledgement has already been used. Please confirm the warning again."
        )
    if current_time > _ensure_utc(ack.expires_at):
        raise ConflictError(
            "This allergy acknowledgement has expired. Please review and confirm the warning again."
        )
    if (
        ack.menu_item_id != menu_item_id
        or ack.quantity != quantity
        or ack.cart_fingerprint != cart_fingerprint
        or _canonical_sorted_allergens(ack.matched_allergens or [])
        != _canonical_sorted_allergens(matched_allergens)
    ):
        raise ConflictError(
            "Allergy acknowledgement is no longer valid because the dish, quantity, cart state, "
            "or allergen details changed. Please review the warning again."
        )
    return ack


def raise_allergy_acknowledgement_required(
    db: Session,
    *,
    user_id: str,
    menu_item: "MenuItem",
    quantity: int,
    matched_allergens: Sequence[str],
    cart_fingerprint: str,
    purpose: str,
    cart_item_id: int | None = None,
    now=None,
) -> None:
    """Persist an unconfirmed aa_... warning challenge and raise HTTP 409 with structured payload."""
    from datetime import timedelta
    import secrets

    from app.models.entities import AllergyAcknowledgement

    if purpose not in VALID_ALLERGY_ACK_PURPOSES:
        raise ValidationDomainError(f"Unsupported allergy acknowledgement purpose '{purpose}'.")
    current_time = _ensure_utc(now or _utc_now())
    expires_at = current_time + timedelta(minutes=ALLERGY_ACK_TTL_MINUTES)
    sorted_allergens = _canonical_sorted_allergens(matched_allergens)
    token = f"aa_{secrets.token_urlsafe(24)}"
    warning_msg = format_allergy_warning_message(sorted_allergens, item_name=menu_item.name)

    db.add(
        AllergyAcknowledgement(
            token=token,
            user_id=user_id,
            menu_item_id=menu_item.id,
            quantity=quantity,
            matched_allergens=sorted_allergens,
            cart_fingerprint=cart_fingerprint,
            purpose=purpose,
            created_at=current_time,
            expires_at=expires_at,
            acknowledged_at=None,
            used_at=None,
        )
    )
    db.commit()

    payload = {
        "code": "allergy_acknowledgement_required",
        "requires_allergy_acknowledgement": True,
        "acknowledgement_token": token,
        "menu_item_id": menu_item.id,
        "item_name": menu_item.name,
        "quantity": quantity,
        "matched_allergens": sorted_allergens,
        "allergens_verified": True,
        "purpose": purpose,
        "expires_at": expires_at.isoformat(),
    }
    if cart_item_id is not None:
        payload["cart_item_id"] = cart_item_id
    raise ConflictError(warning_msg, payload=payload)


def find_latest_pending_allergy_acknowledgement(
    db: Session,
    *,
    user_id: str,
    menu_item_id: int,
    quantity: int,
    expected_purpose: str = "cart_add",
    matched_allergens: Sequence[str] | None = None,
    created_after=None,
    now=None,
) -> dict | None:
    """Look up the exact unconfirmed, unused, unexpired allergy challenge for an MCP operation.

    Requires exact (user_id, menu_item_id, quantity, purpose) match (and matched_allergens
    when provided) so unrelated pending challenges are never attached to another request.
    """
    from app.models.entities import AllergyAcknowledgement, MenuItem

    cleaned_user_id = (user_id or "").strip()
    if not cleaned_user_id or expected_purpose not in VALID_ALLERGY_ACK_PURPOSES:
        return None
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
        return None
    current_time = _ensure_utc(now or _utc_now())
    stmt = (
        select(AllergyAcknowledgement)
        .where(
            AllergyAcknowledgement.user_id == cleaned_user_id,
            AllergyAcknowledgement.menu_item_id == int(menu_item_id),
            AllergyAcknowledgement.quantity == int(quantity),
            AllergyAcknowledgement.purpose == expected_purpose,
            AllergyAcknowledgement.acknowledged_at.is_(None),
            AllergyAcknowledgement.used_at.is_(None),
        )
        .order_by(AllergyAcknowledgement.id.desc())
        .execution_options(populate_existing=True)
    )
    rows = db.scalars(stmt).all()
    after_dt = _ensure_utc(created_after) if created_after is not None else None
    expected_allergens = (
        _canonical_sorted_allergens(matched_allergens)
        if matched_allergens is not None
        else None
    )
    for ack in rows:
        created_dt = _ensure_utc(ack.created_at)
        if after_dt is not None and created_dt < after_dt:
            continue
        if current_time > _ensure_utc(ack.expires_at):
            continue
        matched = _canonical_sorted_allergens(ack.matched_allergens or [])
        if expected_allergens is not None and matched != expected_allergens:
            continue
        menu_item = db.get(MenuItem, ack.menu_item_id)
        item_name = menu_item.name if menu_item is not None else f"Item #{ack.menu_item_id}"
        return {
            "code": "allergy_acknowledgement_required",
            "requires_allergy_acknowledgement": True,
            "acknowledgement_token": ack.token,
            "menu_item_id": ack.menu_item_id,
            "item_name": item_name,
            "quantity": ack.quantity,
            "matched_allergens": matched,
            "allergens_verified": True,
            "purpose": ack.purpose,
            "message": format_allergy_warning_message(matched, item_name=item_name),
            "expires_at": _ensure_utc(ack.expires_at).isoformat(),
        }
    return None


def confirm_allergy_acknowledgement(
    db: Session,
    *,
    token: str,
    authenticated_user_id: str,
    now=None,
) -> dict:
    """Record explicit account-holder confirmation after revalidating live dish, profile & cart state."""
    from sqlalchemy.orm import selectinload

    from app.core.exceptions import NotFoundError
    from app.models.entities import AllergyAcknowledgement, Cart, CartItem, MenuItem

    cleaned_user_id = (authenticated_user_id or "").strip()
    cleaned_token = (token or "").strip()
    if not cleaned_user_id:
        raise UnauthorizedError("Authenticated user identity is required.")
    if not cleaned_token:
        raise ValidationDomainError("acknowledgement_token must not be empty.")

    trusted_context = load_trusted_safety_context(db, cleaned_user_id, for_update=True)
    current_time = _ensure_utc(now or _utc_now())

    # Global lock order: User -> Cart -> CartItem -> AllergyAcknowledgement
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        db.scalar(select(Cart.id).where(Cart.user_id == cleaned_user_id).with_for_update())

    stmt = (
        select(AllergyAcknowledgement)
        .where(AllergyAcknowledgement.token == cleaned_token)
        .execution_options(populate_existing=True)
    )
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    ack = db.scalar(stmt)
    if ack is None:
        raise NotFoundError("Allergy acknowledgement token was not found.")
    if ack.user_id != cleaned_user_id:
        raise ForbiddenError("This allergy acknowledgement belongs to a different user.")
    if ack.used_at is not None:
        raise ConflictError("This allergy acknowledgement has already been used.")
    if current_time > _ensure_utc(ack.expires_at):
        raise ConflictError("This allergy acknowledgement has expired. Please review the warning again.")

    menu_item = db.scalar(
        select(MenuItem)
        .options(selectinload(MenuItem.restaurant))
        .where(MenuItem.id == ack.menu_item_id)
    )
    if menu_item is None:
        raise NotFoundError("Menu item referenced by this acknowledgement was not found.")
    if not menu_item.restaurant.is_open or not menu_item.restaurant.is_available or not menu_item.is_available:
        raise ConflictError("This dish or restaurant is no longer available.")

    # Re-evaluate live safety: dietary, unsupported, or unverified metadata still FAIL CLOSED!
    decision = evaluate_menu_item_safety(trusted_context, menu_item)
    if decision.safe:
        raise ConflictError("This dish no longer triggers an allergen warning for your profile.")
    if decision.reason != SafetyRejectionReason.ALLERGEN_MATCH:
        raise ConflictError(decision.message or "This dish cannot be acknowledged due to safety restrictions.")

    current_overlap = _canonical_sorted_allergens(decision.matched_allergens)
    if current_overlap != _canonical_sorted_allergens(ack.matched_allergens or []):
        raise ConflictError(
            "Allergen details changed since this warning was shown. Please review the updated warning."
        )

    cart = db.scalar(
        select(Cart)
        .options(selectinload(Cart.items).selectinload(CartItem.menu_item))
        .where(Cart.user_id == cleaned_user_id)
        .execution_options(populate_existing=True)
    )
    live_items = list(cart.items) if cart else []
    live_fp = compute_cart_state_fingerprint(
        derive_cart_restaurant_id(ci.menu_item.restaurant_id for ci in live_items),
        [(ci.menu_item_id, ci.quantity, ci.menu_item.price) for ci in live_items],
    )
    if live_fp != ack.cart_fingerprint:
        raise ConflictError(
            "Your cart changed since this allergy warning was shown. Please review the warning again."
        )

    ack.acknowledged_at = current_time
    db.commit()
    db.refresh(ack)
    return {
        "acknowledgement_token": ack.token,
        "menu_item_id": ack.menu_item_id,
        "item_name": menu_item.name,
        "quantity": ack.quantity,
        "matched_allergens": current_overlap,
        "purpose": ack.purpose,
        "acknowledged": True,
        "expires_at": _ensure_utc(ack.expires_at).isoformat(),
    }
