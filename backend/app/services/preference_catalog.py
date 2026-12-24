"""Canonical dataset-based food preference catalog, dietary safety, and image manifest resolver."""

from functools import lru_cache
import json
from pathlib import Path
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import ValidationDomainError
from app.models.entities import MenuItem, Restaurant

_VARIANT_SUFFIX_RE = re.compile(r"\s*\((Regular|Large|Combo|Special)\)\s*$", re.IGNORECASE)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

REPO_ROOT = Path(__file__).resolve().parents[3]
IMAGE_MANIFEST_PATH = REPO_ROOT / "dataset" / "image_manifest.json"


def normalize_base_dish_name(name: str) -> str:
    """Strip serving-variant suffixes while preserving canonical names like 'Veg Thali (Coastal)'."""
    cleaned = " ".join((name or "").strip().split())
    return _VARIANT_SUFFIX_RE.sub("", cleaned).strip()


def slugify_name(name: str) -> str:
    """Create a deterministic URL-safe slug from a canonical dish or cuisine name."""
    return _NON_ALNUM_RE.sub("-", (name or "").strip().lower()).strip("-")


@lru_cache(maxsize=1)
def load_image_manifest() -> dict[str, Any]:
    """Load the verified dataset image manifest mapping R001-R120 and D0001-D3000 to image URLs."""
    if not IMAGE_MANIFEST_PATH.exists():
        return {"restaurants": {}, "dishes": {}, "canonical_dishes": {}}
    try:
        data = json.loads(IMAGE_MANIFEST_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"restaurants": {}, "dishes": {}, "canonical_dishes": {}}
    except (OSError, json.JSONDecodeError):
        return {"restaurants": {}, "dishes": {}, "canonical_dishes": {}}


def clear_image_manifest_cache() -> None:
    load_image_manifest.cache_clear()


def resolve_restaurant_image_url(
    dataset_id: str | None,
    stored_image_url: str | None = None,
) -> str | None:
    """Return explicit DB image_url or verified manifest URL keyed by official restaurant dataset_id."""
    if stored_image_url:
        return stored_image_url
    if not dataset_id:
        return None
    manifest = load_image_manifest()
    return manifest.get("restaurants", {}).get(dataset_id)


def resolve_dish_image_url(
    dataset_id: str | None,
    name: str | None = None,
    stored_image_url: str | None = None,
) -> str | None:
    """Return explicit DB image_url or verified manifest URL keyed by official dish dataset_id."""
    if stored_image_url:
        return stored_image_url
    manifest = load_image_manifest()
    if dataset_id:
        url = manifest.get("dishes", {}).get(dataset_id)
        if url:
            return url
    if name:
        base = normalize_base_dish_name(name)
        return manifest.get("canonical_dishes", {}).get(base)
    return None


def normalize_diet(diet: str | None) -> str | None:
    if diet is None:
        return None
    cleaned = diet.strip().lower()
    if cleaned == "egg":
        cleaned = "eggetarian"
    return cleaned if cleaned in {"veg", "nonveg", "jain", "eggetarian"} else None


def normalize_allergens(values: list[str] | None) -> set[str]:
    if not values:
        return set()
    return {str(v).strip().lower() for v in values if str(v).strip()}


def dish_satisfies_diet(veg_type: str, jain_friendly: bool, diet: str | None) -> bool:
    """Hard dietary safety check — never overridden by preference ranking."""
    eff_diet = normalize_diet(diet)
    if eff_diet is None or eff_diet == "nonveg":
        return True
    vt = (veg_type or "").strip().lower()
    if eff_diet == "veg":
        return vt == "veg"
    if eff_diet == "jain":
        return vt == "veg" and bool(jain_friendly)
    if eff_diet == "eggetarian":
        return vt in {"veg", "egg"}
    return True


def dish_avoids_allergens(dish_allergens: list[str] | None, excluded_allergens: set[str]) -> bool:
    """Hard allergen exclusion check when dataset allergen data is present."""
    if not excluded_allergens:
        return True
    present = normalize_allergens(dish_allergens)
    return present.isdisjoint(excluded_allergens)


def get_canonical_dish_map(db: Session) -> dict[str, dict[str, Any]]:
    """Aggregate all official menu items in the DB into canonical dish entries."""
    rows = db.execute(
        select(
            MenuItem.dataset_id,
            MenuItem.restaurant_id,
            MenuItem.name,
            MenuItem.veg_type,
            MenuItem.jain_friendly,
            MenuItem.allergens,
            MenuItem.price,
            MenuItem.image_url,
            Restaurant.cuisine_type,
        ).join(Restaurant, MenuItem.restaurant_id == Restaurant.id)
    ).all()

    manifest = load_image_manifest()
    grouped: dict[str, dict[str, Any]] = {}
    for dataset_id, rest_id, name, veg_type, jain_friendly, allergens, price, img_url, cuisine in rows:
        base_name = normalize_base_dish_name(name)
        entry = grouped.get(base_name)
        if entry is None:
            resolved_img = (
                img_url
                or (manifest.get("dishes", {}).get(dataset_id) if dataset_id else None)
                or manifest.get("canonical_dishes", {}).get(base_name)
            )
            entry = {
                "name": base_name,
                "slug": slugify_name(base_name),
                "image_url": resolved_img,
                "sample_dataset_id": dataset_id,
                "variant_names": set(),
                "matching_dish_count": 0,
                "restaurant_ids": set(),
                "veg_types": set(),
                "cuisines": set(),
                "jain_friendly": False,
                "allergens": set(),
                "min_price": float(price),
                "max_price": float(price),
            }
            grouped[base_name] = entry

        entry["variant_names"].add(name)
        entry["matching_dish_count"] += 1
        entry["restaurant_ids"].add(rest_id)
        entry["veg_types"].add((veg_type or "veg").lower())
        if cuisine:
            entry["cuisines"].add(cuisine)
        if jain_friendly:
            entry["jain_friendly"] = True
        entry["allergens"].update(normalize_allergens(allergens))
        p = float(price)
        if p < entry["min_price"]:
            entry["min_price"] = p
        if p > entry["max_price"]:
            entry["max_price"] = p
        if not entry["image_url"] and img_url:
            entry["image_url"] = img_url

    return grouped


def validate_and_normalize_food_preferences(
    db: Session,
    preferences: list[str],
) -> list[str]:
    """Normalize serving variants and reject any dish not present in the official dataset."""
    canonical_map = get_canonical_dish_map(db)
    lookup_lower = {name.lower(): name for name in canonical_map}

    seen: set[str] = set()
    normalized: list[str] = []
    invalid: list[str] = []

    for raw in preferences:
        cleaned = normalize_base_dish_name(str(raw))
        if not cleaned:
            continue
        canonical = lookup_lower.get(cleaned.lower())
        if canonical is None:
            invalid.append(str(raw).strip())
            continue
        if canonical not in seen:
            seen.add(canonical)
            normalized.append(canonical)

    if invalid:
        raise ValidationDomainError(
            "Unsupported food preference(s) not present in the official dataset: "
            + ", ".join(invalid)
        )
    return normalized


def build_preference_catalog(
    db: Session,
    *,
    search: str | None = None,
    diet: str | None = None,
    exclude_allergens: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Return sorted dataset-backed preference catalog, optionally respecting diet & allergens."""
    canonical_map = get_canonical_dish_map(db)
    eff_diet = normalize_diet(diet)
    excluded = normalize_allergens(exclude_allergens)
    term = (search or "").strip().lower()

    results: list[dict[str, Any]] = []
    for base_name in sorted(canonical_map.keys()):
        entry = canonical_map[base_name]
        if term and term not in base_name.lower() and not any(
            term in c.lower() for c in entry["cuisines"]
        ):
            continue

        # Check hard safety compatibility if user supplied diet/allergens
        if eff_diet is not None:
            compatible_by_diet = any(
                dish_satisfies_diet(vt, entry["jain_friendly"], eff_diet)
                for vt in entry["veg_types"]
            )
            if not compatible_by_diet:
                continue

        if excluded:
            # Exclude dishes where allergens present on the canonical dish overlap excluded set
            # (Conservative: if allergen data exists on any variant of the dish, flag/exclude)
            if not entry["allergens"].isdisjoint(excluded):
                continue

        results.append(
            {
                "name": entry["name"],
                "slug": entry["slug"],
                "image_url": entry["image_url"],
                "sample_dataset_id": entry["sample_dataset_id"],
                "variant_count": len(entry["variant_names"]),
                "matching_dish_count": entry["matching_dish_count"],
                "restaurant_count": len(entry["restaurant_ids"]),
                "veg_types": sorted(entry["veg_types"]),
                "cuisines": sorted(entry["cuisines"]),
                "jain_friendly": entry["jain_friendly"],
                "allergens": sorted(entry["allergens"]),
                "min_price": round(entry["min_price"], 2),
                "max_price": round(entry["max_price"], 2),
            }
        )
    return results
