"""Domain exceptions and HTTP status mapping for the commerce backend."""


class DomainError(Exception):
    """Base exception for business rule and resource errors."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        self.message = message
        self.status_code = status_code
        super().__init__(message)


class NotFoundError(DomainError):
    """Raised when a requested resource does not exist."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=404)


class ConflictError(DomainError):
    """Raised when an operation violates state rules (e.g., cross-restaurant cart)."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=409)


class ForbiddenError(DomainError):
    """Raised when a user/session attempts to access or modify another user's resource."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=403)


class ValidationDomainError(DomainError):
    """Raised when business-level input or state validation fails."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=400)
