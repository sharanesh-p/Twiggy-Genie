"""Canonical dataset-based food preference catalog, dietary safety, and image manifest resolver."""

from functools import lru_cache
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import ValidationDomainError
from app.models.entities import MenuItem, Restaurant
from app.services.safety_service import (
    EGG_ALLERGY_CONFLICT_MESSAGE,
    evaluate_allergen_safety,
    evaluate_diet_safety,
    has_egg_diet_allergy_conflict,
    normalize_allergens as _normalize_allergens_frozen,
    normalize_diet,
    parse_optional_diet_filter,
    validate_diet_allergen_compatibility,
)

_VARIANT_SUFFIX_RE = re.compile(r"\s*\((Regular|Large|Combo|Special)\)\s*$", re.IGNORECASE)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_INVALID_IMAGE_URL_CHAR_RE = re.compile(r"[\x00-\x1f\s]")
OFFICIAL_CITIES: tuple[str, ...] = (
    "Bengaluru",
    "Chennai",
    "Delhi",
    "Hyderabad",
    "Mumbai",
    "Pune",
)


def find_official_city(city: str | None) -> str | None:
    """Return canonical official city name when city matches an official city (case/space-insensitive)."""
    cleaned = " ".join(str(city or "").strip().split()).lower()
    if not cleaned:
        return None
    for official in OFFICIAL_CITIES:
        if cleaned == official.lower():
            return official
    return None


def validate_city_address_consistency(
    city: str | None,
    delivery_address: str | None,
) -> None:
    """Reject official city selections whose delivery address explicitly names a different official city."""
    canonical_city = find_official_city(city)
    if canonical_city is None:
        return
    raw_addr = " ".join(str(delivery_address or "").strip().split())
    if not raw_addr:
        return

    for official in OFFICIAL_CITIES:
        if official == canonical_city:
            continue
        pattern = re.compile(rf"(?<![A-Za-z0-9]){re.escape(official)}(?![A-Za-z0-9])", re.IGNORECASE)
        if pattern.search(raw_addr):
            raise ValidationDomainError(
                f"The delivery address mentions {official}, but your selected city is {canonical_city}. "
                "Please correct one of these fields."
            )

REPO_ROOT = Path(__file__).resolve().parents[3]
DATASET_DIR = REPO_ROOT / "dataset"
OFFICIAL_RESTAURANTS_PATH = DATASET_DIR / "restaurants.json"
OFFICIAL_DISHES_PATH = DATASET_DIR / "dishes.json"
IMAGE_MANIFEST_PATH = DATASET_DIR / "image_manifest.json"


def normalize_base_dish_name(name: str) -> str:
    """Strip serving-variant suffixes while preserving canonical names like 'Veg Thali (Coastal)'."""
    cleaned = " ".join((name or "").strip().split())
    return _VARIANT_SUFFIX_RE.sub("", cleaned).strip()


def slugify_name(name: str) -> str:
    """Create a deterministic URL-safe slug from a canonical dish or cuisine name."""
    return _NON_ALNUM_RE.sub("-", (name or "").strip().lower()).strip("-")


def is_valid_image_url(url: str | None) -> bool:
    """Return True if url is a safe, well-formed local absolute path or http(s) URL."""
    if not url or not isinstance(url, str):
        return False
    cleaned = url.strip()
    if not cleaned or _INVALID_IMAGE_URL_CHAR_RE.search(cleaned):
        return False
    if cleaned.startswith("/"):
        # Reject protocol-relative URLs (//...) and backslash path tricks
        return not cleaned.startswith("//") and "\\" not in cleaned
    parsed = urlparse(cleaned)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


@lru_cache(maxsize=1)
def load_official_dataset_ids() -> tuple[frozenset[str], frozenset[str]]:
    """Return allowlists of official dataset IDs: (R001..R120, D0001..D3000)."""
    rest_ids: set[str] = set()
    dish_ids: set[str] = set()

    if OFFICIAL_RESTAURANTS_PATH.exists():
        try:
            rest_data = json.loads(OFFICIAL_RESTAURANTS_PATH.read_text(encoding="utf-8"))
            if isinstance(rest_data, list):
                rest_ids = {
                    str(r["id"]).strip()
                    for r in rest_data
                    if isinstance(r, dict) and r.get("id")
                }
        except (OSError, json.JSONDecodeError):
            pass

    if OFFICIAL_DISHES_PATH.exists():
        try:
            dish_data = json.loads(OFFICIAL_DISHES_PATH.read_text(encoding="utf-8"))
            if isinstance(dish_data, list):
                dish_ids = {
                    str(d["id"]).strip()
                    for d in dish_data
                    if isinstance(d, dict) and d.get("id")
                }
        except (OSError, json.JSONDecodeError):
            pass

    return frozenset(rest_ids), frozenset(dish_ids)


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
    load_official_dataset_ids.cache_clear()


_LEGACY_CUISINE_RESTAURANT_IMAGES: dict[str, str] = {
    "north indian": "/images/restaurants/north-indian-1.webp",
    "south indian": "/images/restaurants/south-indian-1.webp",
    "chinese": "/images/restaurants/chinese-1.webp",
    "pan-asian": "/images/restaurants/chinese-1.webp",
    "pan asian": "/images/restaurants/chinese-1.webp",
    "biryani": "/images/restaurants/biryani-1.webp",
    "hyderabadi": "/images/restaurants/biryani-1.webp",
    "healthy": "/images/restaurants/healthy-1.webp",
    "healthy & salads": "/images/restaurants/healthy-1.webp",
    "street food": "/images/restaurants/street-food-1.webp",
    "chaat": "/images/restaurants/street-food-1.webp",
    "seafood": "/images/restaurants/seafood-1.webp",
    "coastal": "/images/restaurants/seafood-1.webp",
    "desserts": "/images/restaurants/desserts-1.webp",
    "bakery": "/images/restaurants/desserts-1.webp",
}


def resolve_restaurant_image_url(
    dataset_id: str | None,
    stored_image_url: str | None = None,
    cuisine: str | None = None,
) -> str | None:
    """Resolve restaurant image URL, preferring authoritative manifest mapping over stale DB URLs."""
    manifest = load_image_manifest()
    if dataset_id:
        manifest_url = manifest.get("restaurants", {}).get(dataset_id)
        if is_valid_image_url(manifest_url):
            return str(manifest_url).strip()
    if is_valid_image_url(stored_image_url):
        return str(stored_image_url).strip()
    if cuisine:
        key = " ".join(str(cuisine).strip().lower().split())
        fallback = _LEGACY_CUISINE_RESTAURANT_IMAGES.get(key)
        if is_valid_image_url(fallback):
            return fallback
    return None


def resolve_dish_image_url(
    dataset_id: str | None,
    name: str | None = None,
    stored_image_url: str | None = None,
) -> str | None:
    """Resolve dish image URL, preferring authoritative manifest mappings over stale DB URLs."""
    manifest = load_image_manifest()
    if dataset_id:
        manifest_url = manifest.get("dishes", {}).get(dataset_id)
        if is_valid_image_url(manifest_url):
            return str(manifest_url).strip()
    if name:
        base = normalize_base_dish_name(name)
        canon_url = manifest.get("canonical_dishes", {}).get(base)
        if is_valid_image_url(canon_url):
            return str(canon_url).strip()
    if is_valid_image_url(stored_image_url):
        return str(stored_image_url).strip()
    return None


def normalize_allergens(values: list[str] | None) -> set[str]:
    return set(_normalize_allergens_frozen(values))


def dish_satisfies_diet(veg_type: str, jain_friendly: bool, diet: str | None) -> bool:
    """Hard dietary safety check delegating to the centralized safety service."""
    eff_diet = parse_optional_diet_filter(diet)
    if eff_diet is None:
        return True
    return evaluate_diet_safety(
        veg_type=veg_type,
        jain_friendly=jain_friendly,
        diet=eff_diet,
    ).safe


def dish_avoids_allergens(
    dish_allergens: list[str] | None,
    excluded_allergens: set[str],
    *,
    veg_type: str | None = None,
    allergens_verified: bool | None = None,
) -> bool:
    """Hard allergen exclusion check delegating to the centralized safety service."""
    verified = (dish_allergens is not None) if allergens_verified is None else allergens_verified
    return evaluate_allergen_safety(
        dish_allergens=dish_allergens,
        excluded_allergens=excluded_allergens,
        veg_type=veg_type,
        allergens_verified=verified,
    ).safe


def get_canonical_dish_map(db: Session) -> dict[str, dict[str, Any]]:
    """Aggregate ONLY official dataset menu items (D0001-D3000) into canonical dish entries.

    Legacy database rows (dataset_id IS NULL or outside the official allowlist) are
    intentionally excluded so the catalog always reflects the exact 46 canonical
    official dish types without deleting historical database records.
    """
    official_rest_ids, official_dish_ids = load_official_dataset_ids()
    if not official_dish_ids:
        return {}

    stmt = (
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
        )
        .join(Restaurant, MenuItem.restaurant_id == Restaurant.id)
        .where(MenuItem.dataset_id.in_(official_dish_ids))
    )
    if official_rest_ids:
        stmt = stmt.where(Restaurant.dataset_id.in_(official_rest_ids))

    rows = db.execute(stmt).all()

    grouped: dict[str, dict[str, Any]] = {}
    for dataset_id, rest_id, name, veg_type, jain_friendly, allergens, price, img_url, cuisine in rows:
        base_name = normalize_base_dish_name(name)
        entry = grouped.get(base_name)
        if entry is None:
            resolved_img = resolve_dish_image_url(
                dataset_id=dataset_id,
                name=name,
                stored_image_url=img_url,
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
        if not entry["image_url"]:
            entry["image_url"] = resolve_dish_image_url(
                dataset_id=dataset_id,
                name=name,
                stored_image_url=img_url,
            )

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
    """Return sorted dataset-backed preference catalog, optionally respecting diet & allergens.

    An omitted or blank `diet` applies no dietary filter; any non-empty invalid diet raises
    ValidationDomainError rather than silently returning unrestricted results.
    """
    canonical_map = get_canonical_dish_map(db)
    eff_diet = parse_optional_diet_filter(diet)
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
            veg_hint = "egg" if "egg" in entry["veg_types"] else "veg"
            if not dish_avoids_allergens(
                sorted(entry["allergens"]),
                excluded,
                veg_type=veg_hint,
                allergens_verified=True,
            ):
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
