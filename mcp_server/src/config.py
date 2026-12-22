"""Environment configuration for the Twiggy MCP Server."""

from functools import lru_cache
import os
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class MCPSettings(BaseSettings):
    """Configuration sourced from environment variables with safe local defaults."""

    mcp_server_name: str = "Twiggy Genie MCP Server"
    mcp_server_version: str = "1.0.0"
    mcp_host: str = "0.0.0.0"
    mcp_port: int = Field(default_factory=lambda: int(os.getenv("PORT", "8001")))
    mcp_path: str = "/mcp"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    backend_base_url: str = "http://localhost:8000"
    mcp_request_timeout: float = 10.0

    model_config = SettingsConfigDict(
        env_file=(str(REPO_ROOT / ".env"), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_mcp_settings() -> MCPSettings:
    """Return cached MCP server configuration."""
    return MCPSettings()
