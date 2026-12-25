"""Official Python MCP SDK client for Streamable HTTP communication."""

from collections.abc import Callable
from dataclasses import dataclass
import json
import logging
import re
from typing import Any

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError

from app.core.exceptions import ServiceUnavailableError

logger = logging.getLogger(__name__)

_BEARER_HEADER_RE = re.compile(r"(?i)\b(authorization\s*[:=]\s*bearer\s+)[^\s,;\"']+")
_BEARER_TOKEN_RE = re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._\-+/=]+")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\b")
_SECRET_KV_RE = re.compile(
    r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|token|password|secret)\s*([:=])\s*['\"]?[^\s,;\"'}]+"
)


def _redact_sensitive_text(text: str) -> str:
    """Scrub Bearer tokens, Authorization headers, JWTs, and secret assignments from log text."""
    redacted = _BEARER_HEADER_RE.sub(r"\1[REDACTED]", text)
    redacted = _BEARER_TOKEN_RE.sub(r"\1[REDACTED]", redacted)
    redacted = _JWT_RE.sub("[REDACTED_JWT]", redacted)
    redacted = _SECRET_KV_RE.sub(r"\1\2[REDACTED]", redacted)
    return redacted


def _contains_exception_type(
    exc: BaseException,
    target_type: type[BaseException],
    *,
    max_depth: int = 8,
) -> bool:
    """Return True when exc or any nested leaf inside a BaseExceptionGroup matches target_type."""
    if isinstance(exc, target_type):
        return True
    if isinstance(exc, BaseExceptionGroup) and max_depth > 0:
        return any(
            _contains_exception_type(sub, target_type, max_depth=max_depth - 1)
            for sub in exc.exceptions
        )
    return False


def _format_exception_summary(
    exc: BaseException,
    *,
    max_leaves: int = 8,
    max_depth: int = 8,
) -> str:
    """Unwrap nested BaseExceptionGroup instances into safe, readable leaf error summaries."""
    leaves: list[str] = []

    def _walk(err: BaseException, depth: int) -> None:
        if len(leaves) >= max_leaves:
            return
        if isinstance(err, BaseExceptionGroup) and depth < max_depth and err.exceptions:
            for sub in err.exceptions:
                _walk(sub, depth + 1)
                if len(leaves) >= max_leaves:
                    return
            return
        msg = _redact_sensitive_text(str(err).strip())
        if len(msg) > 400:
            msg = msg[:400] + "..."
        label = type(err).__name__
        leaves.append(f"{label}: {msg}" if msg else label)

    _walk(exc, 0)
    return " | ".join(leaves) if leaves else type(exc).__name__


@dataclass(frozen=True)
class MCPToolDefinition:
    """Normalized MCP tool metadata discovered from the MCP server."""

    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass(frozen=True)
class MCPToolCallResult:
    """Result returned by invoking an MCP tool."""

    tool_name: str
    is_error: bool
    content_text: str
    data: dict[str, Any]


class MCPClient:
    """Async MCP client using Streamable HTTP transport."""

    def __init__(
        self,
        server_url: str,
        timeout: float = 15.0,
        http_client_factory: Callable[[], httpx2.AsyncClient] | None = None,
    ) -> None:
        self.server_url = server_url
        self.timeout = timeout
        self._http_client_factory = http_client_factory

    def _create_http_client(self, auth_token: str | None = None) -> httpx2.AsyncClient:
        headers: dict[str, str] = {}
        if auth_token:
            cleaned = auth_token.strip()
            if cleaned:
                headers["Authorization"] = f"Bearer {cleaned}"
        if self._http_client_factory is not None:
            client = self._http_client_factory()
            if headers:
                client.headers.update(headers)
            return client
        return httpx2.AsyncClient(
            timeout=httpx2.Timeout(self.timeout),
            headers=headers,
        )

    async def list_tools(self, *, auth_token: str | None = None) -> list[MCPToolDefinition]:
        """Connect to the MCP server over Streamable HTTP and discover available tools."""
        try:
            async with self._create_http_client(auth_token=auth_token) as http_client:
                async with streamable_http_client(
                    self.server_url,
                    http_client=http_client,
                ) as (read_stream, write_stream):
                    async with ClientSession(read_stream, write_stream) as session:
                        await session.initialize()
                        result = await session.list_tools()
                        return [
                            MCPToolDefinition(
                                name=tool.name,
                                description=tool.description or "",
                                input_schema=dict(tool.input_schema or {"type": "object", "properties": {}}),
                            )
                            for tool in result.tools
                        ]
        except httpx2.TimeoutException as exc:
            logger.warning(
                "Timed out discovering MCP tools from %s: %s",
                self.server_url,
                _format_exception_summary(exc),
            )
            raise ServiceUnavailableError(
                "Timed out connecting to Twiggy MCP Server. Please verify the MCP server is running."
            ) from exc
        except (httpx2.HTTPError, MCPError, OSError, ExceptionGroup) as exc:
            if _contains_exception_type(exc, httpx2.TimeoutException):
                logger.warning(
                    "Timed out discovering MCP tools from %s: %s",
                    self.server_url,
                    _format_exception_summary(exc),
                )
                raise ServiceUnavailableError(
                    "Timed out connecting to Twiggy MCP Server. Please verify the MCP server is running."
                ) from exc
            logger.error(
                "Failed to discover MCP tools from %s: %s",
                self.server_url,
                _format_exception_summary(exc),
            )
            raise ServiceUnavailableError(
                "Twiggy MCP Server is unavailable or unreachable."
            ) from exc

    async def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        auth_token: str | None = None,
    ) -> MCPToolCallResult:
        """Invoke a discovered MCP tool over Streamable HTTP and return structured results.

        If auth_token is supplied, it is attached strictly to the request-scoped HTTP
        client's Authorization header and is never logged or persisted globally.
        """
        try:
            async with self._create_http_client(auth_token=auth_token) as http_client:
                async with streamable_http_client(
                    self.server_url,
                    http_client=http_client,
                ) as (read_stream, write_stream):
                    async with ClientSession(read_stream, write_stream) as session:
                        await session.initialize()
                        result = await session.call_tool(tool_name, arguments)
        except httpx2.TimeoutException as exc:
            logger.warning(
                "MCP tool '%s' timed out: %s",
                tool_name,
                _format_exception_summary(exc),
            )
            raise ServiceUnavailableError(
                f"Timed out waiting for MCP tool '{tool_name}'."
            ) from exc
        except (httpx2.HTTPError, MCPError, OSError, ExceptionGroup) as exc:
            if _contains_exception_type(exc, httpx2.TimeoutException):
                logger.warning(
                    "MCP tool '%s' timed out: %s",
                    tool_name,
                    _format_exception_summary(exc),
                )
                raise ServiceUnavailableError(
                    f"Timed out waiting for MCP tool '{tool_name}'."
                ) from exc
            logger.error(
                "MCP communication error calling '%s': %s",
                tool_name,
                _format_exception_summary(exc),
            )
            raise ServiceUnavailableError(
                "Twiggy MCP Server is unavailable or encountered a communication error."
            ) from exc

        text_parts = [
            getattr(block, "text", str(block))
            for block in (result.content or [])
            if getattr(block, "text", None) is not None
        ]
        content_text = "\n".join(text_parts).strip()

        if result.structured_content is not None:
            data = dict(result.structured_content)
        elif content_text:
            try:
                parsed = json.loads(content_text)
                data = parsed if isinstance(parsed, dict) else {"result": parsed}
            except ValueError:
                sdk_prefix = f"Error executing tool {tool_name}:"
                parsed_err_dict = None
                if result.is_error and content_text.startswith(sdk_prefix):
                    candidate = content_text[len(sdk_prefix) :].strip()
                    if candidate.startswith("{"):
                        try:
                            parsed = json.loads(candidate)
                            if isinstance(parsed, dict):
                                parsed_err_dict = parsed
                        except ValueError:
                            parsed_err_dict = None
                data = parsed_err_dict if parsed_err_dict is not None else {"message": content_text}
        else:
            data = {}

        if result.is_error and "error" not in data:
            data["error"] = content_text or f"Tool '{tool_name}' failed."

        return MCPToolCallResult(
            tool_name=tool_name,
            is_error=bool(result.is_error),
            content_text=content_text or json.dumps(data),
            data=data,
        )

    async def check_health(self) -> dict[str, Any]:
        """Verify live MCP connectivity and return discovered tool names."""
        try:
            tools = await self.list_tools()
            return {
                "connected": True,
                "server_url": self.server_url,
                "tool_count": len(tools),
                "tools": [tool.name for tool in tools],
                "error": None,
            }
        except ServiceUnavailableError as exc:
            return {
                "connected": False,
                "server_url": self.server_url,
                "tool_count": 0,
                "tools": [],
                "error": exc.message,
            }
