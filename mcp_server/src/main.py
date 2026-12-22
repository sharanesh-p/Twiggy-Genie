"""Entry point to run the Twiggy MCP Server over Streamable HTTP."""

import logging

from src.config import get_mcp_settings
from src.server import create_mcp_server


def main() -> None:
    """Configure logging and launch the Twiggy MCP server over Streamable HTTP."""
    settings = get_mcp_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    logger = logging.getLogger(__name__)
    logger.info(
        "Starting %s on http://%s:%s%s (backend: %s)",
        settings.mcp_server_name,
        settings.mcp_host,
        settings.mcp_port,
        settings.mcp_path,
        settings.backend_base_url,
    )

    server = create_mcp_server()
    server.run(
        transport="streamable-http",
        host=settings.mcp_host,
        port=settings.mcp_port,
        streamable_http_path=settings.mcp_path,
    )


if __name__ == "__main__":
    main()
