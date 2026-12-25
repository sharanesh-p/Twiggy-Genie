"""Pydantic schemas for restaurants and menu items."""

from pydantic import BaseModel, ConfigDict


class MenuItemResponse(BaseModel):
    """Serialized menu item representation."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    dataset_id: str | None = None
    restaurant_id: int
    name: str
    description: str | None = None
    category: str | None = None
    veg_type: str = "veg"
    jain_friendly: bool = False
    spice_level: int | None = None
    allergens: list[str] = []
    allergens_verified: bool = False
    price: float
    prep_minutes: int | None = None
    rating: float | None = None
    is_vegetarian: bool
    is_available: bool
    image_url: str | None = None


class RestaurantResponse(BaseModel):
    """Serialized restaurant summary representation."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    dataset_id: str | None = None
    name: str
    city: str = ""
    cuisine: str = ""
    description: str
    cuisine_type: str
    location: str
    latitude: float | None = None
    longitude: float | None = None
    rating: float
    opening_hours: str | None = None
    is_open: bool = True
    price_band: int | None = None
    delivery_time: int | None = None
    is_available: bool
    image_url: str | None = None
    distance_km: float | None = None
    prep_minutes: int | None = None
    travel_minutes: int | None = None
    estimated_eta_minutes: int | None = None
    eta_source: str | None = None
    eta_is_approximate: bool = True


class RestaurantDetailResponse(RestaurantResponse):
    """Restaurant details including its menu items."""

    menu_items: list[MenuItemResponse] = []


class FoodSearchMatchResponse(BaseModel):
    """Single menu item search hit paired with its parent restaurant metadata."""

    restaurant: RestaurantResponse
    item: MenuItemResponse
    relevance_score: float


class FoodSearchResponse(BaseModel):
    """Structured response for food-item relevance search."""

    query: str
    count: int
    results: list[FoodSearchMatchResponse]


class PreferenceCatalogItemResponse(BaseModel):
    """Canonical dataset-backed food preference item derived from dataset/dishes.json."""

    name: str
    slug: str
    image_url: str | None = None
    sample_dataset_id: str | None = None
    variant_count: int
    matching_dish_count: int
    restaurant_count: int
    veg_types: list[str]
    cuisines: list[str]
    jain_friendly: bool
    allergens: list[str]
    min_price: float
    max_price: float


class PreferenceCatalogResponse(BaseModel):
    """Catalog of official dish types selectable during onboarding/profile editing."""

    total_canonical_dishes: int
    count: int
    items: list[PreferenceCatalogItemResponse]


class RecommendedDishResponse(BaseModel):
    """Personalized dish match respecting hard dietary & allergen safety constraints."""

    restaurant: RestaurantResponse
    item: MenuItemResponse
    matches_preference: bool
    matches_city: bool
    within_budget: bool


class RecommendedRestaurantResponse(BaseModel):
    """Personalized restaurant match containing at least one safe recommended dish."""

    restaurant: RestaurantResponse
    safe_dish_count: int
    preference_match_count: int
    matches_city: bool


class PersonalizedRecommendationsResponse(BaseModel):
    """Personalized discovery payload scoped to the authenticated user's profile."""

    diet: str
    excluded_allergens: list[str]
    city: str
    has_coordinates: bool
    food_preferences: list[str]
    recommended_restaurants: list[RecommendedRestaurantResponse]
    recommended_dishes: list[RecommendedDishResponse]
