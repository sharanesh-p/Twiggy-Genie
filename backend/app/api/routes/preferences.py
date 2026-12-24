"""Dataset-backed food preference catalog endpoints."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.schemas.common import ErrorResponse
from app.schemas.restaurant import (
    PreferenceCatalogItemResponse,
    PreferenceCatalogResponse,
)
from app.services import preference_catalog

router = APIRouter(prefix="/preferences", tags=["Food Preferences"])


@router.get(
    "/catalog",
    response_model=PreferenceCatalogResponse,
    summary="List canonical dataset-based food preferences",
    description=(
        "Returns the canonical dish types actually present in the official dataset "
        "(serving variants normalized while preserving original dataset IDs), "
        "optionally filtered by search term, diet, and allergen exclusions. "
        "Omitted or blank diet returns all diets; non-empty invalid diet values return HTTP 400."
    ),
    responses={400: {"model": ErrorResponse, "description": "Invalid diet or allergen filter"}},
)
def get_preference_catalog(
    search: str | None = Query(default=None, max_length=100, description="Search dish or cuisine name"),
    diet: str | None = Query(default=None, description="Optional dietary filter: veg, nonveg, jain, eggetarian"),
    exclude_allergens: str | None = Query(
        default=None,
        max_length=250,
        description="Optional comma-separated allergens to exclude",
    ),
    db: Session = Depends(get_db),
) -> PreferenceCatalogResponse:
    total_canonical = len(preference_catalog.get_canonical_dish_map(db))
    excluded_list = (
        [a.strip() for a in exclude_allergens.split(",") if a.strip()]
        if exclude_allergens
        else None
    )
    items = preference_catalog.build_preference_catalog(
        db,
        search=search,
        diet=diet,
        exclude_allergens=excluded_list,
    )
    return PreferenceCatalogResponse(
        total_canonical_dishes=total_canonical,
        count=len(items),
        items=[PreferenceCatalogItemResponse(**item) for item in items],
    )
