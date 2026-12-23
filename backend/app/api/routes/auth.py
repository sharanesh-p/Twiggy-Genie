"""Authentication, user profile, and competition evaluation token endpoints."""

from fastapi import APIRouter, Depends, Path, status
from sqlalchemy.orm import Session

from app.api.dependencies.auth import get_current_user
from app.database.session import get_db
from app.models.entities import User
from app.schemas.auth import (
    AuthTokenResponse,
    EvalTokenRequest,
    LoginRequest,
    RegisterRequest,
    UpdateProfileRequest,
    UserProfileResponse,
)
from app.schemas.common import ErrorResponse
from app.services import auth_service

router = APIRouter(tags=["Authentication & Profiles"])


@router.post(
    "/auth/register",
    response_model=AuthTokenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user account",
    responses={409: {"model": ErrorResponse, "description": "Email already registered"}},
)
def register(
    payload: RegisterRequest,
    db: Session = Depends(get_db),
) -> AuthTokenResponse:
    user, token = auth_service.register_user(db, payload)
    return AuthTokenResponse(
        access_token=token,
        token_type="Bearer",
        user=UserProfileResponse.model_validate(user),
    )


@router.post(
    "/auth/login",
    response_model=AuthTokenResponse,
    summary="Log in with email and password",
    responses={401: {"model": ErrorResponse, "description": "Invalid credentials"}},
)
def login(
    payload: LoginRequest,
    db: Session = Depends(get_db),
) -> AuthTokenResponse:
    user, token = auth_service.authenticate_user(db, payload)
    return AuthTokenResponse(
        access_token=token,
        token_type="Bearer",
        user=UserProfileResponse.model_validate(user),
    )


@router.get(
    "/auth/me",
    response_model=UserProfileResponse,
    summary="Get authenticated user profile",
    responses={401: {"model": ErrorResponse, "description": "Unauthorized"}},
)
@router.get(
    "/users/me",
    response_model=UserProfileResponse,
    summary="Get authenticated user profile",
    responses={401: {"model": ErrorResponse, "description": "Unauthorized"}},
)
def get_my_profile(
    current_user: User = Depends(get_current_user),
) -> UserProfileResponse:
    return UserProfileResponse.model_validate(current_user)


@router.patch(
    "/users/me",
    response_model=UserProfileResponse,
    summary="Update authenticated user profile",
    responses={401: {"model": ErrorResponse, "description": "Unauthorized"}},
)
def update_my_profile(
    payload: UpdateProfileRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserProfileResponse:
    updated = auth_service.update_user_profile(db, current_user, payload)
    return UserProfileResponse.model_validate(updated)


@router.get(
    "/users/{user_id}",
    response_model=UserProfileResponse,
    summary="Get user profile by ID (owner only)",
    responses={
        401: {"model": ErrorResponse, "description": "Unauthorized"},
        403: {"model": ErrorResponse, "description": "Forbidden"},
    },
)
def get_user_profile_by_id(
    user_id: str = Path(..., min_length=1, max_length=100),
    current_user: User = Depends(get_current_user),
) -> UserProfileResponse:
    auth_service.ensure_profile_owner(current_user, user_id)
    return UserProfileResponse.model_validate(current_user)


@router.patch(
    "/users/{user_id}",
    response_model=UserProfileResponse,
    summary="Update user profile by ID (owner only)",
    responses={
        401: {"model": ErrorResponse, "description": "Unauthorized"},
        403: {"model": ErrorResponse, "description": "Forbidden"},
    },
)
def update_user_profile_by_id(
    payload: UpdateProfileRequest,
    user_id: str = Path(..., min_length=1, max_length=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserProfileResponse:
    auth_service.ensure_profile_owner(current_user, user_id)
    updated = auth_service.update_user_profile(db, current_user, payload)
    return UserProfileResponse.model_validate(updated)


@router.post(
    "/eval/token",
    response_model=AuthTokenResponse,
    summary="Issue a fresh evaluation user and Bearer token",
    description=(
        "Competition evaluation endpoint that creates a brand-new user with the supplied "
        "diet, allergen, city, and budget profile and returns a verifiable Bearer JWT."
    ),
)
def issue_eval_token(
    payload: EvalTokenRequest,
    db: Session = Depends(get_db),
) -> AuthTokenResponse:
    user, token = auth_service.create_eval_user_and_token(db, payload)
    return AuthTokenResponse(
        access_token=token,
        token_type="Bearer",
        user=UserProfileResponse.model_validate(user),
    )
