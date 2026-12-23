"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
import secrets
from pydantic_settings import BaseSettings, SettingsConfigDict

# Resolve repository root (.env lives at repo root if created locally)
REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_SQLITE_PATH = (REPO_ROOT / "backend" / "twiggy_genie.db").as_posix()
_EPHEMERAL_DEV_JWT_SECRET = secrets.token_urlsafe(32)


class Settings(BaseSettings):
    """Settings sourced from environment variables with safe local defaults."""

    app_name: str = "Twiggy Commerce Backend"
    app_version: str = "1.0.0"
    app_env: str = "development"
    app_debug: bool = False
    log_level: str = "INFO"

    database_url: str = f"sqlite:///{DEFAULT_SQLITE_PATH}"

    backend_host: str = "0.0.0.0"
    backend_port: int = 8000
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # MCP Client settings
    mcp_server_url: str = "http://localhost:8001/mcp"
    mcp_client_timeout: float = 15.0

    # Configurable LLM Integration (Server-side only)
    llm_provider: str = "openai_compatible"
    llm_api_key: str = ""
    llm_model: str = ""
    llm_base_url: str = ""
    llm_temperature: float = 0.2
    llm_timeout: float = 30.0
    chat_history_limit: int = 20

    # JWT Authentication (Server-side only)
    jwt_secret_key: str = ""
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = 60

    # M2 Commerce, ETA & Order Lifecycle
    default_delivery_speed_kmh: float = 25.0
    order_confirmation_expire_minutes: int = 10
    order_status_interval_seconds: int = 60

    def resolved_jwt_secret(self) -> str:
        """Return configured JWT signing secret, or an ephemeral secret outside production."""
        cleaned = self.jwt_secret_key.strip()
        if cleaned and cleaned != "change_me_to_a_long_random_secret":
            return cleaned
        if self.app_env.strip().lower() == "production":
            raise ValueError("JWT_SECRET_KEY must be configured in production.")
        return _EPHEMERAL_DEV_JWT_SECRET

    model_config = SettingsConfigDict(
        env_file=(str(REPO_ROOT / ".env"), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def cors_origin_list(self) -> list[str]:
        """Parse comma-separated CORS origins into a list."""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
