"""Domain exceptions and HTTP status mapping for the commerce backend."""

from typing import Any


class DomainError(Exception):
    """Base exception for business rule and resource errors."""

    def __init__(
        self,
        message: str,
        status_code: int = 400,
        payload: dict[str, Any] | None = None,
    ) -> None:
        self.message = message
        self.status_code = status_code
        self.payload = payload
        super().__init__(message)


class NotFoundError(DomainError):
    """Raised when a requested resource does not exist."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=404)


class ConflictError(DomainError):
    """Raised when an operation violates state rules (e.g., cross-restaurant cart)."""

    def __init__(
        self,
        message: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, status_code=409, payload=payload)


class ForbiddenError(DomainError):
    """Raised when a user/session attempts to access or modify another user's resource."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=403)


class UnauthorizedError(DomainError):
    """Raised when authentication credentials or bearer tokens are missing, invalid, or expired."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=401)


class ValidationDomainError(DomainError):
    """Raised when business-level input or state validation fails."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=400)


class ConfigurationError(DomainError):
    """Raised when required server configuration (e.g. LLM API key/model) is missing or invalid."""

    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=503)


class ServiceUnavailableError(DomainError):
    """Raised when an external dependency (MCP server or LLM provider) fails or times out."""

    def __init__(self, message: str, status_code: int = 503) -> None:
        super().__init__(message, status_code=status_code)
