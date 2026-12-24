"""Pydantic schemas for user authentication, profiles, and evaluation token issuance."""

from datetime import datetime
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.exceptions import ValidationDomainError
from app.services.safety_service import normalize_allergen_list

DietType = Literal["veg", "nonveg", "jain", "eggetarian"]

_EMAIL_REGEX = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


def _normalize_email(value: str) -> str:
    cleaned = value.strip().lower()
    if not _EMAIL_REGEX.match(cleaned):
        raise ValueError("Please provide a valid email address.")
    return cleaned


def _normalize_allergens(values: list[str]) -> list[str]:
    try:
        return normalize_allergen_list(values)
    except ValidationDomainError as exc:
        raise ValueError(exc.message) from exc


def _normalize_optional_address(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) < 5:
        raise ValueError("delivery_address must contain at least 5 characters when provided.")
    return cleaned


class RegisterRequest(BaseModel):
    """Payload for registering a new user account."""

    email: str = Field(..., min_length=5, max_length=255)
    password: str = Field(..., min_length=8, max_length=128)
    full_name: str | None = Field(default=None, max_length=120)
    city: str = Field(default="", max_length=100)
    delivery_address: str | None = Field(default=None, max_length=300)
    diet: DietType = Field(default="veg")
    allergens: list[str] = Field(default_factory=list)
    food_preferences: list[str] = Field(default_factory=list)
    default_budget: float | None = Field(default=None, gt=0, le=100000)

    @field_validator("full_name")
    @classmethod
    def check_full_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("email")
    @classmethod
    def check_email(cls, value: str) -> str:
        return _normalize_email(value)

    @field_validator("password")
    @classmethod
    def check_password(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Password must not be whitespace.")
        return value

    @field_validator("city")
    @classmethod
    def check_city(cls, value: str) -> str:
        return value.strip()

    @field_validator("delivery_address")
    @classmethod
    def check_delivery_address(cls, value: str | None) -> str | None:
        return _normalize_optional_address(value)

    @field_validator("allergens")
    @classmethod
    def check_allergens(cls, value: list[str]) -> list[str]:
        return _normalize_allergens(value)


class LoginRequest(BaseModel):
    """Payload for authenticating an existing user via email and password."""

    email: str = Field(..., min_length=5, max_length=255)
    password: str = Field(..., min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def check_email(cls, value: str) -> str:
        return _normalize_email(value)


class EvalTokenRequest(BaseModel):
    """Payload matching the competition evaluation contract for issuing a fresh eval token."""

    diet: DietType = Field(default="veg")
    allergens: list[str] = Field(default_factory=list)
    city: str = Field(default="", max_length=100)
    budget: float | None = Field(default=None, gt=0, le=100000)
    delivery_address: str | None = Field(default=None, max_length=300)

    @field_validator("city")
    @classmethod
    def check_city(cls, value: str) -> str:
        return value.strip()

    @field_validator("allergens")
    @classmethod
    def check_allergens(cls, value: list[str]) -> list[str]:
        return _normalize_allergens(value)

    @field_validator("delivery_address")
    @classmethod
    def check_delivery_address(cls, value: str | None) -> str | None:
        return _normalize_optional_address(value)


class UpdateProfileRequest(BaseModel):
    """Payload for updating the authenticated user's profile."""

    full_name: str | None = Field(default=None, max_length=120)
    delivery_address: str | None = Field(default=None, max_length=300)
    city: str | None = Field(default=None, max_length=100)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    diet: DietType | None = None
    allergens: list[str] | None = None
    food_preferences: list[str] | None = None
    default_budget: float | None = Field(default=None, gt=0, le=100000)
    onboarding_completed: bool | None = None
    onboarding_step: int | None = Field(default=None, ge=1, le=4)

    @field_validator("full_name")
    @classmethod
    def check_full_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @model_validator(mode="after")
    def check_coordinates_pair(self) -> "UpdateProfileRequest":
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be supplied together.")
        return self

    @field_validator("city")
    @classmethod
    def check_city(cls, value: str | None) -> str | None:
        return value.strip() if value is not None else None

    @field_validator("delivery_address")
    @classmethod
    def check_delivery_address(cls, value: str | None) -> str | None:
        return _normalize_optional_address(value)

    @field_validator("allergens")
    @classmethod
    def check_allergens(cls, value: list[str] | None) -> list[str] | None:
        return _normalize_allergens(value) if value is not None else None


class UserProfileResponse(BaseModel):
    """Public user profile representation (never includes password_hash)."""

    model_config = ConfigDict(from_attributes=True)

    user_id: str
    email: str | None = None
    full_name: str | None = None
    delivery_address: str | None = None
    city: str
    latitude: float | None = None
    longitude: float | None = None
    diet: DietType
    allergens: list[str]
    food_preferences: list[str] = Field(default_factory=list)
    default_budget: float | None = None
    is_eval: bool
    onboarding_completed: bool = False
    onboarding_step: int = 1
    created_at: datetime
    updated_at: datetime


class AuthTokenResponse(BaseModel):
    """Bearer access token paired with the authenticated user's profile."""

    access_token: str
    token_type: str = "Bearer"
    user: UserProfileResponse


class EvalTokenResponse(BaseModel):
    """Exact competition evaluation-token response contract."""

    token: str
