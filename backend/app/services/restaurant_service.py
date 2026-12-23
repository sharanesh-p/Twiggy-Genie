"""Service functions for restaurant discovery, menu queries, and relevant food search."""

import re
from typing import NamedTuple

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.exceptions import NotFoundError
from app.models.entities import MenuItem, Restaurant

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


def _levenshtein_one(a: str, b: str) -> bool:
    """Return True if two words (>= 5 chars) differ by at most 1 edit."""
    if a == b:
        return True
    if min(len(a), len(b)) < 5 or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(c1 != c2 for c1, c2 in zip(a, b)) == 1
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


def list_restaurants(
    db: Session,
    cuisine: str | None = None,
    location: str | None = None,
    is_available: bool | None = None,
    search: str | None = None,
) -> list[Restaurant]:
    """Return restaurants filtered by optional params, sorting available restaurants first."""
    stmt = select(Restaurant)

    if cuisine:
        stmt = stmt.where(Restaurant.cuisine_type.ilike(f"%{cuisine.strip()}%"))
    if location:
        stmt = stmt.where(Restaurant.location.ilike(f"%{location.strip()}%"))
    if is_available is not None:
        stmt = stmt.where(Restaurant.is_available.is_(is_available))
    if search:
        term = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                Restaurant.name.ilike(term),
                Restaurant.description.ilike(term),
                Restaurant.cuisine_type.ilike(term),
            )
        )

    stmt = stmt.order_by(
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
    is_vegetarian: bool | None = None,
) -> list[FoodMatch]:
    """Search menu items relevant to a natural-language food query and sort by availability."""
    dietary_from_query, query_tokens = _extract_dietary_and_tokens(query)
    effective_veg = is_vegetarian if is_vegetarian is not None else dietary_from_query

    if not query_tokens and effective_veg is None:
        return []

    stmt = (
        select(MenuItem, Restaurant)
        .join(Restaurant, MenuItem.restaurant_id == Restaurant.id)
    )
    if cuisine:
        stmt = stmt.where(Restaurant.cuisine_type.ilike(f"%{cuisine.strip()}%"))
    if location:
        stmt = stmt.where(Restaurant.location.ilike(f"%{location.strip()}%"))
    if effective_veg is not None:
        stmt = stmt.where(MenuItem.is_vegetarian.is_(effective_veg))

    rows = db.execute(stmt).all()

    anchor_tokens = [tok for tok in query_tokens if tok in _ANCHOR_TERMS]
    # If query has multiple words and no known anchor word matched _ANCHOR_TERMS,
    # treat the final word as the dish noun anchor (e.g. "garlic bread" -> "bread")
    if not anchor_tokens and query_tokens:
        anchor_tokens = [query_tokens[-1]]

    matches: list[FoodMatch] = []
    for item, restaurant in rows:
        if not query_tokens:
            # Pure dietary query like "vegetarian"
            matches.append(FoodMatch(restaurant=restaurant, item=item, relevance_score=1.0))
            continue

        score = _score_menu_item(item, query, query_tokens, anchor_tokens)
        if score > 0:
            matches.append(FoodMatch(restaurant=restaurant, item=item, relevance_score=score))

    # If some items matched ALL query tokens (e.g. "fried rice" -> "Burnt Garlic Fried Rice"),
    # drop weaker partial matches (like "Subz Dum Biryani" that only matched "rice")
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

    # Sort: available restaurants first -> in-stock items first -> relevance -> rating -> item id
    matches.sort(
        key=lambda m: (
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


def get_restaurant_menu(
    db: Session,
    restaurant_id: int,
    category: str | None = None,
    is_vegetarian: bool | None = None,
    is_available: bool | None = None,
) -> list[MenuItem]:
    """Return menu items for a restaurant, validating that the restaurant exists."""
    restaurant_exists = db.scalar(select(Restaurant.id).where(Restaurant.id == restaurant_id))
    if restaurant_exists is None:
        raise NotFoundError(f"Restaurant with id {restaurant_id} was not found.")

    stmt = select(MenuItem).where(MenuItem.restaurant_id == restaurant_id)

    if category:
        stmt = stmt.where(MenuItem.category.ilike(f"%{category.strip()}%"))
    if is_vegetarian is not None:
        stmt = stmt.where(MenuItem.is_vegetarian.is_(is_vegetarian))
    if is_available is not None:
        stmt = stmt.where(MenuItem.is_available.is_(is_available))

    stmt = stmt.order_by(
        MenuItem.is_available.desc(),
        MenuItem.category.asc(),
        MenuItem.id.asc(),
    )
    return list(db.scalars(stmt).all())
