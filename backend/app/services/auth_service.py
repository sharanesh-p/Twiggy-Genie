"""Authentication, Argon2id password hashing, JWT utilities, and user profile service."""

from datetime import datetime, timedelta, timezone
from typing import Any
import uuid

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
import jwt
from jwt import ExpiredSignatureError, InvalidTokenError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.exceptions import ConflictError, ForbiddenError, UnauthorizedError
from app.models.entities import User
from app.schemas.auth import (
    EvalTokenRequest,
    LoginRequest,
    RegisterRequest,
    UpdateProfileRequest,
)
from app.services.preference_catalog import (
    validate_and_normalize_food_preferences,
    validate_city_address_consistency,
    validate_diet_allergen_compatibility,
)

_password_hasher = PasswordHasher()


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2id hash."""
    try:
        return _password_hasher.verify(password_hash, plain_password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def create_access_token(
    user_id: str,
    *,
    is_eval: bool = False,
    expires_delta: timedelta | None = None,
    settings: Settings | None = None,
) -> str:
    """Create a signed JWT access token with stable subject and expiration claims."""
    cfg = settings or get_settings()
    now = datetime.now(timezone.utc)
    expire = now + (
        expires_delta
        if expires_delta is not None
        else timedelta(minutes=cfg.jwt_access_token_expire_minutes)
    )
    payload: dict[str, Any] = {
        "sub": user_id,
        "iat": now,
        "exp": expire,
        "jti": uuid.uuid4().hex,
        "token_type": "access",
        "is_eval": is_eval,
    }
    return jwt.encode(
        payload,
        cfg.resolved_jwt_secret(),
        algorithm=cfg.jwt_algorithm,
    )


def decode_and_verify_token(
    token: str,
    *,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Verify a JWT access bearer token signature, expiration, subject, and token_type.

    Reusable by both FastAPI dependencies and future MCP bearer-token authentication.
    """
    cfg = settings or get_settings()
    cleaned = token.strip()
    if not cleaned:
        raise UnauthorizedError("Missing authentication token.")
    try:
        claims = jwt.decode(
            cleaned,
            cfg.resolved_jwt_secret(),
            algorithms=[cfg.jwt_algorithm],
            options={"require": ["sub", "exp", "token_type"]},
        )
    except ExpiredSignatureError as exc:
        raise UnauthorizedError("Authentication token has expired.") from exc
    except InvalidTokenError as exc:
        raise UnauthorizedError("Invalid authentication token.") from exc

    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub.strip():
        raise UnauthorizedError("Authentication token is missing a valid subject.")

    token_type = claims.get("token_type")
    if not isinstance(token_type, str) or token_type != "access":
        raise UnauthorizedError("Invalid authentication token type.")
    return claims


def register_user(db: Session, payload: RegisterRequest) -> tuple[User, str]:
    """Register a new user with unique email and Argon2id password hash."""
    validate_diet_allergen_compatibility(payload.diet, payload.allergens)
    validate_city_address_consistency(payload.city, payload.delivery_address)

    existing = db.scalar(select(User).where(User.email == payload.email))
    if existing is not None:
        raise ConflictError("An account with this email already exists.")

    normalized_prefs = (
        validate_and_normalize_food_preferences(db, payload.food_preferences)
        if payload.food_preferences
        else []
    )
    user = User(
        user_id=f"usr_{uuid.uuid4().hex[:16]}",
        email=payload.email,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name,
        delivery_address=payload.delivery_address,
        city=payload.city,
        diet=payload.diet,
        allergens=list(payload.allergens),
        food_preferences=normalized_prefs,
        default_budget=payload.default_budget,
        is_eval=False,
        onboarding_completed=False,
        onboarding_step=1,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("An account with this email already exists.") from exc
    db.refresh(user)
    token = create_access_token(user.user_id, is_eval=False)
    return user, token


def authenticate_user(db: Session, payload: LoginRequest) -> tuple[User, str]:
    """Verify email + Argon2id password and return user with a fresh JWT."""
    user = db.scalar(select(User).where(User.email == payload.email))
    if user is None or not user.password_hash:
        raise UnauthorizedError("Invalid email or password.")
    if not verify_password(payload.password, user.password_hash):
        raise UnauthorizedError("Invalid email or password.")

    token = create_access_token(user.user_id, is_eval=user.is_eval)
    return user, token


def create_eval_user_and_token(
    db: Session,
    payload: EvalTokenRequest,
) -> tuple[User, str]:
    """Create a brand-new evaluation user and return a verifiable bearer token."""
    user = User(
        user_id=f"eval_{uuid.uuid4().hex[:16]}",
        email=None,
        password_hash=None,
        delivery_address=payload.delivery_address,
        city=payload.city,
        diet=payload.diet,
        allergens=list(payload.allergens),
        default_budget=payload.budget,
        is_eval=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    token = create_access_token(user.user_id, is_eval=True)
    return user, token


def get_user_by_user_id(db: Session, user_id: str) -> User | None:
    """Lookup user record by stable external user_id."""
    return db.scalar(select(User).where(User.user_id == user_id))


def ensure_profile_owner(current_user: User, target_user_id: str) -> User:
    """Enforce that only the authenticated owner may access or modify a profile."""
    if current_user.user_id != target_user_id.strip():
        raise ForbiddenError("You do not have permission to access another user's profile.")
    return current_user


def update_user_profile(
    db: Session,
    user: User,
    payload: UpdateProfileRequest,
) -> User:
    """Update editable dining and delivery preferences on the authenticated user's profile."""
    fields_set = payload.model_fields_set

    # Compute merged effective diet & allergens before mutating anything
    effective_diet = payload.diet if ("diet" in fields_set and payload.diet is not None) else user.diet
    effective_allergens = (
        list(payload.allergens)
        if ("allergens" in fields_set and payload.allergens is not None)
        else list(user.allergens or [])
    )
    if not user.is_eval and ("diet" in fields_set or "allergens" in fields_set):
        validate_diet_allergen_compatibility(effective_diet, effective_allergens)

    effective_city = payload.city if ("city" in fields_set and payload.city is not None) else user.city
    effective_address = (
        payload.delivery_address
        if "delivery_address" in fields_set
        else user.delivery_address
    )
    if not user.is_eval and ("city" in fields_set or "delivery_address" in fields_set):
        validate_city_address_consistency(effective_city, effective_address)

    if "full_name" in fields_set:
        user.full_name = payload.full_name
    if "delivery_address" in fields_set:
        user.delivery_address = payload.delivery_address
    if "city" in fields_set and payload.city is not None:
        user.city = payload.city
    if "latitude" in fields_set or "longitude" in fields_set:
        user.latitude = payload.latitude
        user.longitude = payload.longitude
    if "diet" in fields_set and payload.diet is not None:
        user.diet = payload.diet
    if "allergens" in fields_set and payload.allergens is not None:
        user.allergens = list(payload.allergens)
    if "food_preferences" in fields_set and payload.food_preferences is not None:
        user.food_preferences = validate_and_normalize_food_preferences(
            db, payload.food_preferences
        )
    if "default_budget" in fields_set:
        user.default_budget = payload.default_budget
    if "onboarding_step" in fields_set and payload.onboarding_step is not None:
        user.onboarding_step = payload.onboarding_step
    if "onboarding_completed" in fields_set and payload.onboarding_completed is not None:
        user.onboarding_completed = payload.onboarding_completed
        if payload.onboarding_completed:
            user.onboarding_step = 4

    user.updated_at = datetime.now(timezone.utc)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user
