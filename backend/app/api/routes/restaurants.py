"""Restaurant discovery and menu REST endpoints."""

from fastapi import APIRouter, Depends, Path, Query, Response
from sqlalchemy.orm import Session

from app.api.dependencies.auth import get_current_user, get_optional_current_user
from app.database.session import get_db
from app.models.entities import User
from app.schemas.common import ErrorResponse
from app.schemas.restaurant import (
    FoodSearchMatchResponse,
    FoodSearchResponse,
    MenuItemResponse,
    PersonalizedRecommendationsResponse,
    RestaurantDetailResponse,
    RestaurantResponse,
)
from app.services import restaurant_service, safety_service

router = APIRouter(prefix="/restaurants", tags=["Restaurants"])


@router.get(
    "",
    response_model=list[RestaurantResponse],
    summary="List and filter restaurants",
    description=(
        "Retrieve restaurants with optional cuisine, city/location, vegetarian/veg_type, "
        "price range, rating, approximate ETA, availability filters, and pagination. "
        "Total matching count is returned in the X-Total-Count response header."
    ),
)
def list_restaurants(
    response: Response,
    cuisine: str | None = Query(default=None, description="Filter by cuisine type (case-insensitive)"),
    location: str | None = Query(default=None, description="Filter by location/city"),
    city: str | None = Query(default=None, description="Filter by city (alias for location)"),
    is_available: bool | None = Query(default=None, description="Filter strictly by Restaurant.is_available"),
    is_open: bool | None = Query(default=None, description="Filter strictly by Restaurant.is_open"),
    search: str | None = Query(default=None, description="Search restaurant name, cuisine, or description"),
    is_vegetarian: bool | None = Query(default=None, description="Require at least one strict vegetarian dish"),
    veg_type: str | None = Query(default=None, description="Filter by dish veg_type: veg, egg/eggetarian, nonveg"),
    min_price: float | None = Query(default=None, ge=0, description="Minimum dish price (INR)"),
    max_price: float | None = Query(default=None, ge=0, description="Maximum dish price (INR)"),
    min_rating: float | None = Query(default=None, ge=0, le=5, description="Minimum restaurant rating"),
    max_eta: int | None = Query(default=None, gt=0, description="Maximum approximate delivery ETA in minutes"),
    origin_lat: float | None = Query(default=None, ge=-90, le=90, description="Optional customer latitude"),
    origin_lng: float | None = Query(default=None, ge=-180, le=180, description="Optional customer longitude"),
    limit: int | None = Query(default=None, ge=1, le=200, description="Optional pagination page size"),
    offset: int = Query(default=0, ge=0, description="Pagination offset"),
    current_user: User | None = Depends(get_optional_current_user),
    db: Session = Depends(get_db),
) -> list[RestaurantResponse]:
    safety_context = (
        safety_service.build_safety_context(current_user)
        if current_user is not None
        else None
    )
    rows, total_count = restaurant_service.list_restaurants_with_meta(
        db=db,
        cuisine=cuisine,
        location=location,
        city=city,
        is_available=is_available,
        is_open=is_open,
        search=search,
        is_vegetarian=is_vegetarian,
        veg_type=veg_type,
        min_price=min_price,
        max_price=max_price,
        min_rating=min_rating,
        max_eta=max_eta,
        origin_lat=origin_lat,
        origin_lng=origin_lng,
        limit=limit,
        offset=offset,
        safety_context=safety_context,
    )
    response.headers["X-Total-Count"] = str(total_count)
    return [RestaurantResponse(**row) for row in rows]


@router.get(
    "/recommendations",
    response_model=PersonalizedRecommendationsResponse,
    summary="Get personalized restaurant and dish recommendations",
    description=(
        "Returns restaurants and dishes tailored to the authenticated user's saved "
        "location, budget, and food preferences while strictly enforcing dietary and "
        "allergen exclusions as hard constraints."
    ),
    responses={401: {"model": ErrorResponse, "description": "Unauthorized"}},
)
def get_recommendations(
    limit_dishes: int = Query(default=24, ge=1, le=100),
    limit_restaurants: int = Query(default=12, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PersonalizedRecommendationsResponse:
    safety_context = safety_service.build_safety_context(current_user)
    data = restaurant_service.get_personalized_recommendations(
        db=db,
        diet=current_user.diet,
        allergens=current_user.allergens,
        food_preferences=current_user.food_preferences,
        city=current_user.city,
        latitude=current_user.latitude,
        longitude=current_user.longitude,
        default_budget=current_user.default_budget,
        limit_dishes=limit_dishes,
        limit_restaurants=limit_restaurants,
        safety_context=safety_context,
    )
    return PersonalizedRecommendationsResponse(**data)


@router.get(
    "/food-search",
    response_model=FoodSearchResponse,
    summary="Search menu items by food query",
    description=(
        "Search menu items across all restaurants by dish name, ingredients, or dietary "
        "preference. Results are sorted with available restaurants and in-stock items first."
    ),
)
def search_food_items(
    query: str = Query(..., min_length=1, max_length=150, description="Dish or food item search query"),
    cuisine: str | None = Query(default=None, description="Optional cuisine filter"),
    location: str | None = Query(default=None, description="Optional location/city filter"),
    city: str | None = Query(default=None, description="Optional city filter (alias for location)"),
    is_vegetarian: bool | None = Query(default=None, description="Strict vegetarian filter (excludes egg/nonveg)"),
    veg_type: str | None = Query(default=None, description="Dietary type: veg, egg/eggetarian, nonveg"),
    min_price: float | None = Query(default=None, ge=0, description="Minimum dish price (INR)"),
    max_price: float | None = Query(default=None, ge=0, description="Maximum dish price (INR)"),
    min_rating: float | None = Query(default=None, ge=0, le=5, description="Minimum restaurant rating"),
    max_eta: int | None = Query(default=None, gt=0, description="Maximum approximate ETA in minutes"),
    origin_lat: float | None = Query(default=None, ge=-90, le=90, description="Optional customer latitude"),
    origin_lng: float | None = Query(default=None, ge=-180, le=180, description="Optional customer longitude"),
    jain_friendly: bool | None = Query(default=None, description="Optional Jain-friendly filter"),
    exclude_allergens: str | None = Query(default=None, max_length=250, description="Optional comma-separated allergens to exclude"),
    current_user: User | None = Depends(get_optional_current_user),
    db: Session = Depends(get_db),
) -> FoodSearchResponse:
    safety_context = (
        safety_service.build_safety_context(current_user)
        if current_user is not None
        else None
    )
    excluded_list = (
        [a.strip() for a in exclude_allergens.split(",") if a.strip()]
        if exclude_allergens
        else None
    )
    matches = restaurant_service.search_food_items(
        db=db,
        query=query,
        cuisine=cuisine,
        location=location,
        city=city,
        is_vegetarian=is_vegetarian,
        veg_type=veg_type,
        min_price=min_price,
        max_price=max_price,
        min_rating=min_rating,
        max_eta=max_eta,
        origin_lat=origin_lat,
        origin_lng=origin_lng,
        jain_friendly=jain_friendly,
        exclude_allergens=excluded_list,
        safety_context=safety_context,
    )
    results = [
        FoodSearchMatchResponse(
            restaurant=RestaurantResponse(**restaurant_service.serialize_restaurant_dict(m.restaurant)),
            item=MenuItemResponse(**restaurant_service.serialize_menu_item_dict(m.item)),
            relevance_score=m.relevance_score,
        )
        for m in matches
    ]
    return FoodSearchResponse(
        query=query.strip(),
        count=len(results),
        results=results,
    )


@router.get(
    "/{restaurant_id}",
    response_model=RestaurantDetailResponse,
    summary="Get restaurant details",
    description="Retrieve full restaurant details including its menu items by restaurant ID.",
    responses={404: {"model": ErrorResponse, "description": "Restaurant not found"}},
)
def get_restaurant(
    restaurant_id: int = Path(..., gt=0, description="Unique restaurant ID"),
    current_user: User | None = Depends(get_optional_current_user),
    db: Session = Depends(get_db),
) -> RestaurantDetailResponse:
    safety_context = (
        safety_service.build_safety_context(current_user)
        if current_user is not None
        else None
    )
    restaurant = restaurant_service.get_restaurant(db=db, restaurant_id=restaurant_id)
    safe_items = restaurant_service.filter_menu_items_by_safety(
        restaurant.menu_items,
        safety_context,
    )
    rest_dict = restaurant_service.serialize_restaurant_dict(restaurant)
    rest_dict["menu_items"] = [
        MenuItemResponse(**restaurant_service.serialize_menu_item_dict(item))
        for item in safe_items
    ]
    return RestaurantDetailResponse(**rest_dict)


@router.get(
    "/{restaurant_id}/menu",
    response_model=list[MenuItemResponse],
    summary="Get restaurant menu",
    description=(
        "Retrieve menu items for a restaurant with optional category, dietary type, "
        "jain-friendly, price range, availability, and spice level filters."
    ),
    responses={404: {"model": ErrorResponse, "description": "Restaurant not found"}},
)
def get_restaurant_menu(
    restaurant_id: int = Path(..., gt=0, description="Unique restaurant ID"),
    category: str | None = Query(default=None, description="Filter by menu category"),
    is_vegetarian: bool | None = Query(default=None, description="Filter strict vegetarian items (excludes egg/nonveg)"),
    veg_type: str | None = Query(default=None, description="Filter by veg_type: veg, egg/eggetarian, nonveg"),
    jain_friendly: bool | None = Query(default=None, description="Filter Jain-friendly items"),
    min_price: float | None = Query(default=None, ge=0, description="Minimum dish price (INR)"),
    max_price: float | None = Query(default=None, ge=0, description="Maximum dish price (INR)"),
    is_available: bool | None = Query(default=None, description="Filter by item availability"),
    spice_level: int | None = Query(default=None, ge=0, le=5, description="Exact spice level (0-5)"),
    max_spice_level: int | None = Query(default=None, ge=0, le=5, description="Maximum spice level (0-5)"),
    current_user: User | None = Depends(get_optional_current_user),
    db: Session = Depends(get_db),
) -> list[MenuItemResponse]:
    safety_context = (
        safety_service.build_safety_context(current_user)
        if current_user is not None
        else None
    )
    items = restaurant_service.get_restaurant_menu(
        db=db,
        restaurant_id=restaurant_id,
        category=category,
        is_vegetarian=is_vegetarian,
        veg_type=veg_type,
        jain_friendly=jain_friendly,
        min_price=min_price,
        max_price=max_price,
        is_available=is_available,
        spice_level=spice_level,
        max_spice_level=max_spice_level,
        safety_context=safety_context,
    )
    return [
        MenuItemResponse(**restaurant_service.serialize_menu_item_dict(item))
        for item in items
    ]
