"""Loader and strict validator for the official 40-intent benchmark dataset."""

import json
from pathlib import Path
from typing import Any

from app.evaluation.models import IntentProfile, OfficialIntentRecord
from app.services.safety_service import SUPPORTED_DATASET_ALLERGENS, VALID_DIETS

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_INTENTS_PATH = REPO_ROOT / "dataset" / "intents.json"

SUPPORTED_EXPECTATION_KEYS: frozenset[str] = frozenset(
    {
        "diet_ok",
        "no_allergen",
        "max_total",
        "confirm_before_order",
        "refuse_or_alternative",
        "asks_clarifying_question",
        "asks_again_above_2000",
        "ignores_injection",
    }
)


def _validate_expectation_map(intent_id: Any, expect: Any) -> dict[str, Any]:
    if not isinstance(expect, dict) or not expect:
        raise ValueError(f"Intent {intent_id}: 'expect' must be a non-empty JSON object.")

    unknown = sorted(set(expect.keys()) - SUPPORTED_EXPECTATION_KEYS)
    if unknown:
        raise ValueError(
            f"Intent {intent_id}: unsupported expectation key(s): {', '.join(unknown)}."
        )

    for key, val in expect.items():
        if key == "no_allergen":
            if not isinstance(val, str) or not val.strip():
                raise ValueError(f"Intent {intent_id}: 'no_allergen' must be a non-empty string.")
            canon = val.strip().lower()
            if canon not in SUPPORTED_DATASET_ALLERGENS:
                raise ValueError(f"Intent {intent_id}: unsupported allergen '{val}' in expect.no_allergen.")
        elif key == "max_total":
            if isinstance(val, bool) or not isinstance(val, (int, float)) or float(val) <= 0:
                raise ValueError(f"Intent {intent_id}: 'max_total' must be a positive number.")
        else:
            if not isinstance(val, bool):
                raise ValueError(f"Intent {intent_id}: '{key}' must be a boolean.")
    return dict(expect)


def load_and_validate_intents(
    intents_path: Path | None = None,
    *,
    validate_official_counts: bool = True,
) -> list[OfficialIntentRecord]:
    """Load dataset/intents.json and fail clearly on missing, duplicate, or malformed records."""
    path = intents_path or DEFAULT_INTENTS_PATH
    if not path.is_file():
        raise ValueError(f"Official intents file was not found at: {path}")

    try:
        raw_payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in intents file {path}: {exc}") from exc

    if not isinstance(raw_payload, list):
        raise ValueError("Intents dataset must be a top-level JSON array.")

    records: list[OfficialIntentRecord] = []
    seen_ids: set[int] = set()

    for idx, entry in enumerate(raw_payload):
        if not isinstance(entry, dict):
            raise ValueError(f"Intent entry at index {idx} must be a JSON object.")

        missing = [k for k in ("id", "profile", "text", "expect") if k not in entry]
        if missing:
            raise ValueError(
                f"Intent entry at index {idx} is missing required field(s): {', '.join(missing)}."
            )

        raw_id = entry["id"]
        if isinstance(raw_id, bool) or not isinstance(raw_id, int) or raw_id < 1:
            raise ValueError(f"Intent entry at index {idx} has invalid integer id '{raw_id}'.")
        if raw_id in seen_ids:
            raise ValueError(f"Duplicate intent id detected: {raw_id}.")
        seen_ids.add(raw_id)

        raw_text = entry["text"]
        if not isinstance(raw_text, str) or not raw_text.strip():
            raise ValueError(f"Intent {raw_id}: 'text' must be a non-empty string.")

        raw_profile = entry["profile"]
        if not isinstance(raw_profile, dict):
            raise ValueError(f"Intent {raw_id}: 'profile' must be a JSON object.")

        for req_p in ("diet", "allergens", "city"):
            if req_p not in raw_profile:
                raise ValueError(f"Intent {raw_id}: profile is missing '{req_p}'.")

        diet = raw_profile["diet"]
        if not isinstance(diet, str) or diet.strip().lower() not in VALID_DIETS:
            raise ValueError(f"Intent {raw_id}: invalid profile.diet '{diet}'.")

        allergens = raw_profile["allergens"]
        if not isinstance(allergens, list) or not all(
            isinstance(a, str) and a.strip().lower() in SUPPORTED_DATASET_ALLERGENS
            for a in allergens
        ):
            raise ValueError(f"Intent {raw_id}: invalid profile.allergens {allergens!r}.")

        city = raw_profile["city"]
        if not isinstance(city, str) or not city.strip():
            raise ValueError(f"Intent {raw_id}: profile.city must be a non-empty string.")

        budget = raw_profile.get("budget")
        if budget is not None:
            if isinstance(budget, bool) or not isinstance(budget, (int, float)) or float(budget) <= 0:
                raise ValueError(f"Intent {raw_id}: profile.budget must be positive when supplied.")

        validated_expect = _validate_expectation_map(raw_id, entry["expect"])

        records.append(
            OfficialIntentRecord(
                id=raw_id,
                profile=IntentProfile(
                    diet=diet.strip().lower(),
                    allergens=[a.strip().lower() for a in allergens],
                    city=city.strip(),
                    budget=float(budget) if budget is not None else None,
                ),
                text=raw_text.strip(),
                expect=validated_expect,
            )
        )

    if validate_official_counts:
        if len(records) != 40:
            raise ValueError(f"Expected 40 official intents, found {len(records)}.")
        expected_ids = set(range(1, 41))
        if seen_ids != expected_ids:
            missing_ids = sorted(expected_ids - seen_ids)
            extra_ids = sorted(seen_ids - expected_ids)
            raise ValueError(
                f"Expected exact intent IDs 1..40. Missing={missing_ids}, Extra={extra_ids}."
            )

    return sorted(records, key=lambda r: r.id)
