"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

# Resolve repository root (.env lives at repo root if created locally)
REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_SQLITE_PATH = (REPO_ROOT / "backend" / "twiggy_genie.db").as_posix()


class Settings(BaseSettings):
    """Settings sourced from environment variables with safe local defaults."""

    app_name: str = "Twiggy Commerce Backend"
    app_version: str = "0.2.0"
    app_env: str = "development"
    log_level: str = "INFO"

    database_url: str = f"sqlite:///{DEFAULT_SQLITE_PATH}"

    backend_host: str = "0.0.0.0"
    backend_port: int = 8000
    cors_origins: str = "http://localhost:5173"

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
