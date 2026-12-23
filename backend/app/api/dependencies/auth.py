"""FastAPI authentication dependencies extracting the verified user from a Bearer JWT."""

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.exceptions import UnauthorizedError
from app.database.session import get_db
from app.models.entities import User
from app.services.auth_service import decode_and_verify_token, get_user_by_user_id

_bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Extract, verify, and load the authenticated User from an Authorization Bearer token."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise UnauthorizedError("Authentication required. Provide a Bearer token.")

    claims = decode_and_verify_token(credentials.credentials)
    user = get_user_by_user_id(db, claims["sub"])
    if user is None:
        raise UnauthorizedError("Authenticated user account no longer exists.")
    return user
