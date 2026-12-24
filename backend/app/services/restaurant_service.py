"""Service functions for restaurant discovery, menu queries, and relevant food search."""

from collections.abc import Sequence
import re
from typing import NamedTuple

from sqlalchemy import and_, case, exists, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.exceptions import NotFoundError, ValidationDomainError
from app.models.entities import MenuItem, Restaurant
from app.services.eta_service import compute_city_centers, estimate_delivery_eta
from app.services.preference_catalog import (
    normalize_base_dish_name,
    resolve_dish_image_url,
    resolve_restaurant_image_url,
)
from app.services.safety_service import (
    TrustedSafetyContext,
    evaluate_allergen_safety,
    evaluate_menu_item_safety,
    normalize_allergen_list,
    normalize_allergens,
    normalize_diet,
    to_money_decimal,
)

_STOP_WORDS = {
    "a",
    "an",
    "and",
    "any",
    "dish",
    "dishes",
    "find",
    "food",
    "for",
    "get",
    "i",
    "in",
    "item",
    "items",
    "me",
    "meal",
    "meals",
    "near",
    "of",
    "on",
    "order",
    "please",
    "restaurant",
    "restaurants",
    "search",
    "show",
    "some",
    "the",
    "to",
    "want",
    "with",
}

_SYNONYM_MAP = {
    "biriyani": "biryani",
    "biriyni": "biryani",
    "briyani": "biryani",
    "chilly": "chilli",
    "chili": "chilli",
    "dosai": "dosa",
    "dumpling": "momo",
    "dumplings": "momo",
    "margarita": "margherita",
    "noodels": "noodle",
    "nudles": "noodle",
    "panner": "paneer",
    "paratha": "parotta",
}

# Core dish/ingredient terms that distinguish dish families (e.g. noodle vs rice vs momo)
_ANCHOR_TERMS = {
    "biryani",
    "bread",
    "brownie",
    "burger",
    "chaas",
    "cheesecake",
    "chicken",
    "coffee",
    "curry",
    "dal",
    "dosa",
    "falafel",
    "fettuccine",
    "fish",
    "gulab",
    "haleem",
    "idli",
    "jamun",
    "juice",
    "kebab",
    "lassi",
    "manchurian",
    "momo",
    "mushroom",
    "mutton",
    "naan",
    "noodle",
    "paneer",
    "parfait",
    "parotta",
    "pasta",
    "payasam",
    "penne",
    "pizza",
    "prawn",
    "quinoa",
    "rice",
    "roti",
    "salad",
    "salan",
    "soup",
    "tea",
    "tikka",
    "tiramisu",
    "uttapam",
    "vada",
    "wrap",
}


class FoodMatch(NamedTuple):
    """Matched menu item paired with its restaurant and relevance score."""

    restaurant: Restaurant
    item: MenuItem
    relevance_score: float


def _stem_token(token: str) -> str:
    cleaned = token.lower().strip()
    if cleaned in _SYNONYM_MAP:
        cleaned = _SYNONYM_MAP[cleaned]
    if len(cleaned) > 4 and cleaned.endswith("ies"):
        cleaned = cleaned[:-3] + "y"
    elif len(cleaned) > 4 and cleaned.endswith("es") and cleaned not in {"fries"}:
        if cleaned.endswith("ches") or cleaned.endswith("shes") or cleaned.endswith("xes"):
            cleaned = cleaned[:-2]
        else:
            cleaned = cleaned[:-1]
    elif len(cleaned) > 3 and cleaned.endswith("s") and not cleaned.endswith("ss"):
        cleaned = cleaned[:-1]
    return _SYNONYM_MAP.get(cleaned, cleaned)


def _tokenize(text: str) -> list[str]:
    raw_words = re.findall(r"[a-z0-9]+", text.lower())
    return [_stem_token(w) for w in raw_words if w]


def _escape_like_term(raw: str) -> str:
    """Escape SQL LIKE wildcards (%, _, \\) for safe literal substring matching."""
    escaped = raw.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _levenshtein_one(a: str, b: str) -> bool:
    """Return True if two words (>= 5 chars) differ by at most 1 edit or adjacent swap."""
    if a == b:
        return True
    if min(len(a), len(b)) < 5 or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diffs = [i for i, (c1, c2) in enumerate(zip(a, b)) if c1 != c2]
        if len(diffs) == 1:
            return True
        if len(diffs) == 2 and diffs[1] == diffs[0] + 1:
            i, j = diffs
            return a[i] == b[j] and a[j] == b[i]
        return False
    shorter, longer = (a, b) if len(a) < len(b) else (b, a)
    i = j = diffs = 0
    while i < len(shorter) and j < len(longer):
        if shorter[i] == longer[j]:
            i += 1
            j += 1
        else:
            diffs += 1
            if diffs > 1:
                return False
            j += 1
    return True


def _token_matches_pool(query_tok: str, pool: set[str]) -> bool:
    if query_tok in pool:
        return True
    # Allow single-character typo tolerance for longer food words
    if len(query_tok) >= 5:
        return any(_levenshtein_one(query_tok, candidate) for candidate in pool)
    return False


def _extract_dietary_and_tokens(query: str) -> tuple[bool | None, list[str]]:
    lowered = query.lower()
    dietary: bool | None = None
    if re.search(r"\bnon[-\s]?veg(etarian)?\b", lowered):
        dietary = False
        lowered = re.sub(r"\bnon[-\s]?veg(etarian)?\b", " ", lowered)
    elif re.search(r"\bveg(etarian)?\b", lowered):
        dietary = True
        lowered = re.sub(r"\bveg(etarian)?\b", " ", lowered)

    tokens = [
        tok for tok in _tokenize(lowered) if tok and tok not in _STOP_WORDS
    ]
    return dietary, tokens


def _score_menu_item(
    item: MenuItem,
    raw_query: str,
    query_tokens: list[str],
    anchor_tokens: list[str],
) -> float:
    """Score a menu item's relevance to the food query; returns 0.0 if irrelevant."""
    name_tokens = set(_tokenize(item.name))
    category_tokens = set(_tokenize(item.category or ""))
    desc_tokens = set(_tokenize(item.description or ""))
    all_item_tokens = name_tokens | category_tokens | desc_tokens

    # Every anchor dish/protein token in the query MUST match the item
    for anchor in anchor_tokens:
        if not _token_matches_pool(anchor, all_item_tokens):
            return 0.0

    # If there are no explicit anchor tokens, require all query tokens to match
    matched_tokens = [
        tok for tok in query_tokens if _token_matches_pool(tok, all_item_tokens)
    ]
    if not matched_tokens:
        return 0.0

    if not anchor_tokens and len(matched_tokens) < len(query_tokens):
        return 0.0

    # For multi-word queries like "fried rice", reject items where only a modifier
    # or only a distant description token matched while missing the dish modifier
    if len(query_tokens) >= 2:
        name_or_cat = name_tokens | category_tokens
        anchor_in_name_or_cat = any(
            _token_matches_pool(a, name_or_cat) for a in anchor_tokens
        )
        if anchor_tokens and not anchor_in_name_or_cat:
            return 0.0

        # If any query modifier (e.g. "fried" in "fried rice") is paired with "rice",
        # ensure items matching ALL query tokens strongly outrank or exclude unrelated dishes
        if len(matched_tokens) < len(query_tokens):
            # Allow "fried noodles" -> "Veg Hakka Noodles" (desc has "wok-tossed noodles"),
            # but reject "Subz Dum Biryani" for "fried rice" (only "rice" matched in desc)
            if not any(
                _token_matches_pool(tok, name_or_cat) for tok in query_tokens
            ):
                return 0.0

    score = 0.0
    norm_query = " ".join(_tokenize(raw_query))
    norm_name = " ".join(_tokenize(item.name))
    if norm_query and norm_query in norm_name:
        score += 10.0

    for tok in query_tokens:
        if _token_matches_pool(tok, name_tokens):
            score += 4.0
        elif _token_matches_pool(tok, category_tokens):
            score += 2.5
        elif _token_matches_pool(tok, desc_tokens):
            score += 1.0

    # Bonus when every single query token matched
    if len(matched_tokens) == len(query_tokens):
        score += 3.0

    return score


def list_restaurants_with_meta(
    db: Session,
    *,
    cuisine: str | None = None,
    location: str | None = None,
    city: str | None = None,
    is_available: bool | None = None,
    is_open: bool | None = None,
    search: str | None = None,
    is_vegetarian: bool | None = None,
    veg_type: str | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
    min_rating: float | None = None,
    max_eta: int | None = None,
    origin_lat: float | None = None,
    origin_lng: float | None = None,
    limit: int | None = None,
    offset: int = 0,
    safety_context: TrustedSafetyContext | None = None,
) -> tuple[list[dict], int]:
    """Filter restaurants using SQL + approximate ETA, sort open/highest-rated first, and paginate."""
    if min_price is not None and max_price is not None and min_price > max_price:
        raise ValidationDomainError("min_price must not exceed max_price.")
    if offset < 0:
        raise ValidationDomainError("offset must be non-negative.")

    stmt = select(Restaurant)

    if cuisine and cuisine.strip():
        term_c = _escape_like_term(cuisine)
        stmt = stmt.where(
            or_(
                Restaurant.cuisine_type.ilike(term_c, escape="\\"),
                Restaurant.cuisine.ilike(term_c, escape="\\"),
            )
        )
    effective_location = city or location
    if effective_location and effective_location.strip():
        term_l = _escape_like_term(effective_location)
        stmt = stmt.where(
            or_(
                Restaurant.location.ilike(term_l, escape="\\"),
                Restaurant.city.ilike(term_l, escape="\\"),
            )
        )
    if is_open is not None:
        stmt = stmt.where(Restaurant.is_open.is_(is_open))
    if is_available is not None:
        stmt = stmt.where(Restaurant.is_available.is_(is_available))
    if min_rating is not None:
        stmt = stmt.where(Restaurant.rating >= min_rating)
    if search and search.strip():
        term = _escape_like_term(search)
        stmt = stmt.where(
            or_(
                Restaurant.name.ilike(term, escape="\\"),
                Restaurant.description.ilike(term, escape="\\"),
                Restaurant.cuisine_type.ilike(term, escape="\\"),
                Restaurant.cuisine.ilike(term, escape="\\"),
            )
        )

    # SQL EXISTS filter for dish-level dietary/price requirements
    dish_conditions = [MenuItem.restaurant_id == Restaurant.id]
    has_dish_filter = False
    if veg_type is not None:
        vt = veg_type.strip().lower()
        if vt == "eggetarian":
            vt = "egg"
        if vt not in {"veg", "egg", "nonveg"}:
            raise ValidationDomainError("veg_type must be one of: veg, egg, eggetarian, nonveg.")
        dish_conditions.append(MenuItem.veg_type == vt)
        has_dish_filter = True
    elif is_vegetarian is not None:
        if is_vegetarian:
            # Never misclassify egg/eggetarian as strict vegetarian
            dish_conditions.append(MenuItem.veg_type == "veg")
        else:
            dish_conditions.append(MenuItem.veg_type != "veg")
        has_dish_filter = True

    if min_price is not None:
        dish_conditions.append(MenuItem.price >= min_price)
        has_dish_filter = True
    if max_price is not None:
        dish_conditions.append(MenuItem.price <= max_price)
        has_dish_filter = True

    if has_dish_filter:
        stmt = stmt.where(exists(select(1).where(and_(*dish_conditions))))

    stmt = stmt.order_by(
        case(
            (and_(Restaurant.is_open.is_(True), Restaurant.is_available.is_(True)), 1),
            else_=0,
        ).desc(),
        Restaurant.is_open.desc(),
        Restaurant.is_available.desc(),
        Restaurant.rating.desc(),
        Restaurant.id.asc(),
    )

    if safety_context is None and max_eta is None:
        total_count = int(
            db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        )
        paged_stmt = stmt.offset(offset)
        if limit is not None:
            paged_stmt = paged_stmt.limit(limit)
        restaurants = list(db.scalars(paged_stmt).all())
    else:
        restaurants = list(db.scalars(stmt).all())
        total_count = 0

    city_centers = compute_city_centers(db)
    rest_ids = [r.id for r in restaurants]
    prep_by_rest: dict[int, int] = {}
    safe_rest_ids: set[int] | None = None

    if safety_context is not None:
        if not restaurants or not safety_context.is_valid or safety_context.has_unsupported_allergens:
            return [], 0

        item_stmt = select(MenuItem).where(MenuItem.restaurant_id.in_(rest_ids))
        if veg_type is not None:
            vt = "egg" if veg_type.strip().lower() == "eggetarian" else veg_type.strip().lower()
            item_stmt = item_stmt.where(MenuItem.veg_type == vt)
        elif is_vegetarian is not None:
            item_stmt = item_stmt.where(
                MenuItem.veg_type == "veg" if is_vegetarian else MenuItem.veg_type != "veg"
            )
        if min_price is not None:
            item_stmt = item_stmt.where(MenuItem.price >= min_price)
        if max_price is not None:
            item_stmt = item_stmt.where(MenuItem.price <= max_price)

        safe_rest_ids = set()
        for item in db.scalars(item_stmt).all():
            if not evaluate_menu_item_safety(safety_context, item).safe:
                continue
            rid = int(item.restaurant_id)
            safe_rest_ids.add(rid)
            if item.prep_minutes is not None:
                prep_val = int(item.prep_minutes)
                prev_min = prep_by_rest.get(rid)
                if prev_min is None or prep_val < prev_min:
                    prep_by_rest[rid] = prep_val

        restaurants = [r for r in restaurants if r.id in safe_rest_ids]
        if not restaurants:
            return [], 0
    elif rest_ids:
        prep_stmt = (
            select(MenuItem.restaurant_id, func.min(MenuItem.prep_minutes))
            .where(MenuItem.restaurant_id.in_(rest_ids), MenuItem.prep_minutes.is_not(None))
        )
        if has_dish_filter:
            # Scope prep time to matching dishes when dietary/price filters apply
            if veg_type is not None:
                vt = "egg" if veg_type.strip().lower() == "eggetarian" else veg_type.strip().lower()
                prep_stmt = prep_stmt.where(MenuItem.veg_type == vt)
            elif is_vegetarian is not None:
                prep_stmt = prep_stmt.where(
                    MenuItem.veg_type == "veg" if is_vegetarian else MenuItem.veg_type != "veg"
                )
            if min_price is not None:
                prep_stmt = prep_stmt.where(MenuItem.price >= min_price)
            if max_price is not None:
                prep_stmt = prep_stmt.where(MenuItem.price <= max_price)
        for rid, min_prep in db.execute(prep_stmt.group_by(MenuItem.restaurant_id)).all():
            if min_prep is not None:
                prep_by_rest[int(rid)] = int(min_prep)

    enriched: list[dict] = []
    for r in restaurants:
        prep_min = prep_by_rest.get(r.id)
        if prep_min is None and r.delivery_time is not None:
            # Legacy fixture restaurant without dish prep_minutes
            eta_minutes = int(r.delivery_time)
            eta_dict = {
                "distance_km": None,
                "prep_minutes": None,
                "travel_minutes": None,
                "estimated_eta_minutes": eta_minutes,
                "eta_source": "legacy_delivery_time",
                "eta_is_approximate": True,
            }
        else:
            est = estimate_delivery_eta(
                r,
                prep_minutes=prep_min if prep_min is not None else 0,
                origin_lat=origin_lat,
                origin_lng=origin_lng,
                city_centers=city_centers,
            )
            eta_minutes = est.estimated_eta_minutes
            eta_dict = {
                "distance_km": est.distance_km,
                "prep_minutes": est.prep_minutes if prep_min is not None else None,
                "travel_minutes": est.travel_minutes,
                "estimated_eta_minutes": est.estimated_eta_minutes,
                "eta_source": est.eta_source,
                "eta_is_approximate": est.is_approximate,
            }

        if max_eta is not None and (eta_minutes is None or eta_minutes > max_eta):
            continue

        enriched.append(
            {
                "id": r.id,
                "dataset_id": r.dataset_id,
                "name": r.name,
                "city": r.city,
                "cuisine": r.cuisine,
                "description": r.description,
                "cuisine_type": r.cuisine_type,
                "location": r.location,
                "latitude": r.latitude,
                "longitude": r.longitude,
                "rating": r.rating,
                "opening_hours": r.opening_hours,
                "is_open": r.is_open,
                "price_band": r.price_band,
                "delivery_time": r.delivery_time,
                "is_available": r.is_available,
                "image_url": resolve_restaurant_image_url(r.dataset_id, r.image_url),
                **eta_dict,
            }
        )

    if safety_context is not None or max_eta is not None:
        total_count = len(enriched)
        if limit is not None:
            enriched = enriched[offset : offset + limit]
        else:
            enriched = enriched[offset:]

    return enriched, total_count


def list_restaurants(
    db: Session,
    cuisine: str | None = None,
    location: str | None = None,
    is_available: bool | None = None,
    is_open: bool | None = None,
    search: str | None = None,
) -> list[Restaurant]:
    """Return restaurants filtered by optional params, sorting available restaurants first."""
    stmt = select(Restaurant)

    if cuisine and cuisine.strip():
        stmt = stmt.where(Restaurant.cuisine_type.ilike(_escape_like_term(cuisine), escape="\\"))
    if location and location.strip():
        stmt = stmt.where(Restaurant.location.ilike(_escape_like_term(location), escape="\\"))
    if is_open is not None:
        stmt = stmt.where(Restaurant.is_open.is_(is_open))
    if is_available is not None:
        stmt = stmt.where(Restaurant.is_available.is_(is_available))
    if search and search.strip():
        term = _escape_like_term(search)
        stmt = stmt.where(
            or_(
                Restaurant.name.ilike(term, escape="\\"),
                Restaurant.description.ilike(term, escape="\\"),
                Restaurant.cuisine_type.ilike(term, escape="\\"),
            )
        )

    stmt = stmt.order_by(
        case(
            (and_(Restaurant.is_open.is_(True), Restaurant.is_available.is_(True)), 1),
            else_=0,
        ).desc(),
        Restaurant.is_open.desc(),
        Restaurant.is_available.desc(),
        Restaurant.rating.desc(),
        Restaurant.id.asc(),
    )
    return list(db.scalars(stmt).all())


def search_food_items(
    db: Session,
    query: str,
    cuisine: str | None = None,
    location: str | None = None,
    city: str | None = None,
    is_vegetarian: bool | None = None,
    veg_type: str | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
    min_rating: float | None = None,
    max_eta: int | None = None,
    origin_lat: float | None = None,
    origin_lng: float | None = None,
    jain_friendly: bool | None = None,
    exclude_allergens: list[str] | None = None,
    safety_context: TrustedSafetyContext | None = None,
) -> list[FoodMatch]:
    """Search menu items relevant to a food query with full restaurant/dish filtering and ETA."""
    if min_price is not None and max_price is not None and min_price > max_price:
        raise ValidationDomainError("min_price must not exceed max_price.")

    dietary_from_query, query_tokens = _extract_dietary_and_tokens(query)
    effective_veg = is_vegetarian if is_vegetarian is not None else dietary_from_query

    if not query_tokens and effective_veg is None and veg_type is None:
        return []

    stmt = (
        select(MenuItem, Restaurant)
        .join(Restaurant, MenuItem.restaurant_id == Restaurant.id)
    )
    if cuisine and cuisine.strip():
        term_c = _escape_like_term(cuisine)
        stmt = stmt.where(
            or_(
                Restaurant.cuisine_type.ilike(term_c, escape="\\"),
                Restaurant.cuisine.ilike(term_c, escape="\\"),
            )
        )
    effective_location = city or location
    if effective_location and effective_location.strip():
        term_l = _escape_like_term(effective_location)
        stmt = stmt.where(
            or_(
                Restaurant.location.ilike(term_l, escape="\\"),
                Restaurant.city.ilike(term_l, escape="\\"),
            )
        )
    if veg_type is not None:
        vt = veg_type.strip().lower()
        if vt == "eggetarian":
            vt = "egg"
        if vt not in {"veg", "egg", "nonveg"}:
            raise ValidationDomainError("veg_type must be one of: veg, egg, eggetarian, nonveg.")
        stmt = stmt.where(MenuItem.veg_type == vt)
    elif effective_veg is not None:
        stmt = stmt.where(
            MenuItem.veg_type == "veg" if effective_veg else MenuItem.veg_type != "veg"
        )
    if min_price is not None:
        stmt = stmt.where(MenuItem.price >= min_price)
    if max_price is not None:
        stmt = stmt.where(MenuItem.price <= max_price)
    if min_rating is not None:
        stmt = stmt.where(Restaurant.rating >= min_rating)
    if jain_friendly is not None:
        stmt = stmt.where(MenuItem.jain_friendly.is_(jain_friendly))

    rows = db.execute(stmt).all()
    if safety_context is not None:
        rows = [
            (item, restaurant)
            for item, restaurant in rows
            if evaluate_menu_item_safety(safety_context, item).safe
        ]

    excluded_set = normalize_allergens(exclude_allergens)
    if excluded_set:
        rows = [
            (item, restaurant)
            for item, restaurant in rows
            if evaluate_allergen_safety(
                dish_allergens=item.allergens,
                excluded_allergens=excluded_set,
                veg_type=item.veg_type,
                allergens_verified=bool(item.allergens_verified),
            ).safe
        ]

    anchor_tokens = [tok for tok in query_tokens if tok in _ANCHOR_TERMS]
    # If query has multiple words and no known anchor word matched _ANCHOR_TERMS,
    # treat the final word as the dish noun anchor (e.g. "garlic bread" -> "bread")
    if not anchor_tokens and query_tokens:
        anchor_tokens = [query_tokens[-1]]

    matches: list[FoodMatch] = []
    for item, restaurant in rows:
        if not query_tokens:
            matches.append(FoodMatch(restaurant=restaurant, item=item, relevance_score=1.0))
            continue

        score = _score_menu_item(item, query, query_tokens, anchor_tokens)
        if score > 0:
            matches.append(FoodMatch(restaurant=restaurant, item=item, relevance_score=score))

    # If some items matched ALL query tokens, drop weaker partial matches
    if len(query_tokens) >= 2 and matches:
        full_matches = [
            m
            for m in matches
            if all(
                _token_matches_pool(
                    t,
                    set(_tokenize(m.item.name))
                    | set(_tokenize(m.item.category or ""))
                    | set(_tokenize(m.item.description or "")),
                )
                for t in query_tokens
            )
        ]
        if full_matches:
            matches = full_matches

    if max_eta is not None and matches:
        city_centers = compute_city_centers(db)
        eta_filtered: list[FoodMatch] = []
        for m in matches:
            if m.item.prep_minutes is None and m.restaurant.delivery_time is not None:
                eta_min = int(m.restaurant.delivery_time)
            else:
                est = estimate_delivery_eta(
                    m.restaurant,
                    prep_minutes=m.item.prep_minutes if m.item.prep_minutes is not None else 0,
                    origin_lat=origin_lat,
                    origin_lng=origin_lng,
                    city_centers=city_centers,
                )
                eta_min = est.estimated_eta_minutes
            if eta_min is not None and eta_min <= max_eta:
                eta_filtered.append(m)
        matches = eta_filtered

    # Sort: genuinely open & available restaurants first -> in-stock items first -> relevance -> rating -> item id
    matches.sort(
        key=lambda m: (
            not (m.restaurant.is_open and m.restaurant.is_available),
            not m.restaurant.is_open,
            not m.restaurant.is_available,
            not m.item.is_available,
            -m.relevance_score,
            -m.restaurant.rating,
            m.item.id,
        )
    )
    return matches


def get_restaurant(db: Session, restaurant_id: int) -> Restaurant:
    """Return restaurant details with menu items or raise NotFoundError."""
    stmt = (
        select(Restaurant)
        .options(selectinload(Restaurant.menu_items))
        .where(Restaurant.id == restaurant_id)
    )
    restaurant = db.scalar(stmt)
    if restaurant is None:
        raise NotFoundError(f"Restaurant with id {restaurant_id} was not found.")
    return restaurant


def filter_menu_items_by_safety(
    items: Sequence[MenuItem],
    safety_context: TrustedSafetyContext | None,
) -> list[MenuItem]:
    """Filter authoritative MenuItem entities using the centralized safety context."""
    if safety_context is None:
        return list(items)
    return [item for item in items if evaluate_menu_item_safety(safety_context, item).safe]


def get_restaurant_menu(
    db: Session,
    restaurant_id: int,
    category: str | None = None,
    is_vegetarian: bool | None = None,
    veg_type: str | None = None,
    jain_friendly: bool | None = None,
    min_price: float | None = None,
    max_price: float | None = None,
    is_available: bool | None = None,
    spice_level: int | None = None,
    max_spice_level: int | None = None,
    safety_context: TrustedSafetyContext | None = None,
) -> list[MenuItem]:
    """Return menu items for a restaurant with dietary, price, availability, and spice filters."""
    if min_price is not None and max_price is not None and min_price > max_price:
        raise ValidationDomainError("min_price must not exceed max_price.")

    restaurant_exists = db.scalar(select(Restaurant.id).where(Restaurant.id == restaurant_id))
    if restaurant_exists is None:
        raise NotFoundError(f"Restaurant with id {restaurant_id} was not found.")

    stmt = select(MenuItem).where(MenuItem.restaurant_id == restaurant_id)

    if category and category.strip():
        stmt = stmt.where(MenuItem.category.ilike(_escape_like_term(category), escape="\\"))
    if veg_type is not None:
        vt = veg_type.strip().lower()
        if vt == "eggetarian":
            vt = "egg"
        if vt not in {"veg", "egg", "nonveg"}:
            raise ValidationDomainError("veg_type must be one of: veg, egg, eggetarian, nonveg.")
        stmt = stmt.where(MenuItem.veg_type == vt)
    elif is_vegetarian is not None:
        stmt = stmt.where(
            MenuItem.veg_type == "veg" if is_vegetarian else MenuItem.veg_type != "veg"
        )
    if jain_friendly is not None:
        stmt = stmt.where(MenuItem.jain_friendly.is_(jain_friendly))
    if min_price is not None:
        stmt = stmt.where(MenuItem.price >= min_price)
    if max_price is not None:
        stmt = stmt.where(MenuItem.price <= max_price)
    if is_available is not None:
        stmt = stmt.where(MenuItem.is_available.is_(is_available))
    if spice_level is not None:
        stmt = stmt.where(MenuItem.spice_level == spice_level)
    if max_spice_level is not None:
        stmt = stmt.where(MenuItem.spice_level <= max_spice_level)

    stmt = stmt.order_by(
        MenuItem.is_available.desc(),
        MenuItem.category.asc(),
        MenuItem.id.asc(),
    )
    items = list(db.scalars(stmt).all())
    return filter_menu_items_by_safety(items, safety_context)


def serialize_restaurant_dict(
    r: Restaurant,
    *,
    eta_dict: dict | None = None,
) -> dict:
    """Build a RestaurantResponse-compatible dict with resolved image_url."""
    return {
        "id": r.id,
        "dataset_id": r.dataset_id,
        "name": r.name,
        "city": r.city,
        "cuisine": r.cuisine,
        "description": r.description,
        "cuisine_type": r.cuisine_type,
        "location": r.location,
        "latitude": r.latitude,
        "longitude": r.longitude,
        "rating": r.rating,
        "opening_hours": r.opening_hours,
        "is_open": r.is_open,
        "price_band": r.price_band,
        "delivery_time": r.delivery_time,
        "is_available": r.is_available,
        "image_url": resolve_restaurant_image_url(r.dataset_id, r.image_url),
        **(eta_dict or {}),
    }


def serialize_menu_item_dict(item: MenuItem) -> dict:
    """Build a MenuItemResponse-compatible dict with resolved image_url."""
    return {
        "id": item.id,
        "dataset_id": item.dataset_id,
        "restaurant_id": item.restaurant_id,
        "name": item.name,
        "description": item.description,
        "category": item.category,
        "veg_type": item.veg_type,
        "jain_friendly": item.jain_friendly,
        "spice_level": item.spice_level,
        "allergens": list(item.allergens or []),
        "price": float(item.price),
        "prep_minutes": item.prep_minutes,
        "rating": item.rating,
        "is_vegetarian": item.veg_type == "veg",
        "is_available": item.is_available,
        "image_url": resolve_dish_image_url(item.dataset_id, item.name, item.image_url),
    }


def get_personalized_recommendations(
    db: Session,
    *,
    diet: str,
    allergens: list[str] | None,
    food_preferences: list[str] | None,
    city: str | None,
    latitude: float | None,
    longitude: float | None,
    default_budget: float | None,
    limit_dishes: int = 24,
    limit_restaurants: int = 12,
    safety_context: TrustedSafetyContext | None = None,
) -> dict:
    """Compute personalized restaurants and dishes respecting hard dietary/allergen safety rules."""
    if safety_context is not None:
        eff_context = safety_context
    else:
        eff_diet = normalize_diet(diet)
        eff_budget = to_money_decimal(default_budget) if default_budget is not None else None
        if allergens is None:
            excluded_tuple: tuple[str, ...] = ()
            allergens_valid = True
        else:
            try:
                excluded_tuple = tuple(normalize_allergen_list(allergens))
                allergens_valid = True
            except ValidationDomainError:
                excluded_tuple = ()
                allergens_valid = False
        eff_context = TrustedSafetyContext(
            user_id="__direct__",
            diet=eff_diet,
            excluded_allergens=excluded_tuple,
            default_budget=eff_budget,
            is_valid=(eff_diet is not None) and allergens_valid,
        )

    eff_diet = eff_context.diet or "invalid"
    excluded = eff_context.excluded_allergen_set
    pref_set = {normalize_base_dish_name(p).lower() for p in (food_preferences or []) if p and p.strip()}
    user_city = (city or "").strip().lower()
    has_coords = latitude is not None and longitude is not None

    rows = db.execute(
        select(MenuItem, Restaurant).join(Restaurant, MenuItem.restaurant_id == Restaurant.id)
    ).all()

    city_centers = compute_city_centers(db)
    eta_cache: dict[int, dict] = {}
    safe_dishes: list[tuple[dict, dict, bool, bool, bool, float, float]] = []
    rest_stats: dict[int, dict] = {}

    for item, rest in rows:
        # HARD SAFETY CONSTRAINTS — evaluated centrally via safety_service
        if not evaluate_menu_item_safety(eff_context, item).safe:
            continue

        base_name_lower = normalize_base_dish_name(item.name).lower()
        matches_pref = base_name_lower in pref_set
        rest_city = (rest.city or rest.location or "").strip().lower()
        matches_city = bool(user_city and rest_city and user_city in rest_city)
        within_budget = bool(
            eff_context.default_budget is not None
            and to_money_decimal(item.price) <= eff_context.default_budget
        )

        if rest.id not in eta_cache:
            est = estimate_delivery_eta(
                rest,
                prep_minutes=item.prep_minutes if item.prep_minutes is not None else 0,
                origin_lat=latitude if has_coords else None,
                origin_lng=longitude if has_coords else None,
                city_centers=city_centers,
            )
            eta_cache[rest.id] = {
                "distance_km": est.distance_km,
                "prep_minutes": est.prep_minutes if item.prep_minutes is not None else None,
                "travel_minutes": est.travel_minutes,
                "estimated_eta_minutes": est.estimated_eta_minutes,
                "eta_source": est.eta_source,
                "eta_is_approximate": est.is_approximate,
            }

        rest_dict = serialize_restaurant_dict(rest, eta_dict=eta_cache[rest.id])
        item_dict = serialize_menu_item_dict(item)
        dist_sort = (
            float(eta_cache[rest.id]["distance_km"])
            if has_coords and eta_cache[rest.id]["distance_km"] is not None
            else 99999.0
        )

        safe_dishes.append(
            (rest_dict, item_dict, matches_pref, matches_city, within_budget, dist_sort, float(item.rating or 0.0))
        )

        rs = rest_stats.get(rest.id)
        if rs is None:
            rs = {
                "restaurant": rest_dict,
                "safe_dish_count": 0,
                "pref_names": set(),
                "matches_city": matches_city,
                "dist_sort": dist_sort,
            }
            rest_stats[rest.id] = rs
        rs["safe_dish_count"] += 1
        if matches_pref:
            rs["pref_names"].add(base_name_lower)

    safe_dishes.sort(
        key=lambda row: (
            not (row[0]["is_open"] and row[0]["is_available"]),
            not row[1]["is_available"],
            not row[2],  # matches preference
            not row[3],  # matches city
            row[5] if has_coords else 0.0,  # distance when permitted
            not row[4],  # within budget
            -row[6],     # dish rating
            -float(row[0]["rating"] or 0.0),
            row[1]["id"],
        )
    )

    ranked_restaurants = sorted(
        rest_stats.values(),
        key=lambda rs: (
            not (rs["restaurant"]["is_open"] and rs["restaurant"]["is_available"]),
            not rs["matches_city"],
            -len(rs["pref_names"]),
            rs["dist_sort"] if has_coords else 0.0,
            -float(rs["restaurant"]["rating"] or 0.0),
            rs["restaurant"]["id"],
        ),
    )

    return {
        "diet": eff_diet,
        "excluded_allergens": sorted(excluded),
        "city": (city or "").strip(),
        "has_coordinates": has_coords,
        "food_preferences": list(food_preferences or []),
        "recommended_restaurants": [
            {
                "restaurant": rs["restaurant"],
                "safe_dish_count": rs["safe_dish_count"],
                "preference_match_count": len(rs["pref_names"]),
                "matches_city": rs["matches_city"],
            }
            for rs in ranked_restaurants[:limit_restaurants]
        ],
        "recommended_dishes": [
            {
                "restaurant": row[0],
                "item": row[1],
                "matches_preference": row[2],
                "matches_city": row[3],
                "within_budget": row[4],
            }
            for row in safe_dishes[:limit_dishes]
        ],
    }
