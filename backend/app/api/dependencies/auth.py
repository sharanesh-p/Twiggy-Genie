"""FastAPI authentication dependencies extracting the verified user from a Bearer JWT."""

from fastapi import Depends, Header
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.exceptions import UnauthorizedError
from app.database.session import get_db
from app.models.entities import User
from app.services.auth_service import decode_and_verify_token, get_user_by_user_id

_bearer_scheme = HTTPBearer(auto_error=False)


def _load_authenticated_user(db: Session, token: str) -> User:
    claims = decode_and_verify_token(token)
    user = get_user_by_user_id(db, claims["sub"])
    if user is None:
        raise UnauthorizedError("Authenticated user account no longer exists.")
    return user


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Extract, verify, and load the authenticated User from an Authorization Bearer token."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthorizedError("Authentication required. Provide a Bearer token.")

    return _load_authenticated_user(db, credentials.credentials)


def get_optional_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    raw_authorization: str | None = Header(
        default=None,
        alias="Authorization",
        include_in_schema=False,
    ),
    db: Session = Depends(get_db),
) -> User | None:
    """Return verified DB User when Authorization Bearer header is supplied, else None.

    If an Authorization header is present but malformed, non-Bearer, invalid, or expired,
    raises UnauthorizedError (HTTP 401) rather than silently downgrading to anonymous access.
    """
    if raw_authorization is None and credentials is None:
        return None
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials.strip():
        raise UnauthorizedError("Invalid Authorization header. Provide a valid Bearer token.")
    return _load_authenticated_user(db, credentials.credentials)
