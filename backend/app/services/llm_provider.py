"""Modular LLM provider abstraction supporting OpenAI-compatible and Gemini APIs."""

from abc import ABC, abstractmethod
import asyncio
from dataclasses import dataclass, field
import json
import logging
from typing import Any, Literal
import uuid

from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types
import openai
from openai import AsyncOpenAI

from app.core.config import Settings
from app.core.exceptions import ConfigurationError, ServiceUnavailableError
from app.services.mcp_client import MCPToolDefinition

logger = logging.getLogger(__name__)

_PLACEHOLDER_VALUES = {
    "",
    "your_llm_api_key_here",
    "your_api_key_here",
    "your_model_name_here",
    "changeme",
    "replace_me",
}

GEMINI_RETRY_ATTEMPTS = 7
GEMINI_RETRY_INITIAL_DELAY = 1.0
GEMINI_RETRY_MAX_DELAY = 20.0
GEMINI_RETRY_EXP_BASE = 2.0
GEMINI_RETRY_JITTER = 1.0
GEMINI_RETRYABLE_STATUS_CODES: tuple[int, ...] = (408, 429, 500, 502, 503, 504)


def build_gemini_retry_options(
    *,
    attempts: int = GEMINI_RETRY_ATTEMPTS,
    initial_delay: float = GEMINI_RETRY_INITIAL_DELAY,
    max_delay: float = GEMINI_RETRY_MAX_DELAY,
    exp_base: float = GEMINI_RETRY_EXP_BASE,
    jitter: float = GEMINI_RETRY_JITTER,
    http_status_codes: tuple[int, ...] = GEMINI_RETRYABLE_STATUS_CODES,
) -> genai_types.HttpRetryOptions:
    """Build bounded native google-genai retry options for transient HTTP errors."""
    return genai_types.HttpRetryOptions(
        attempts=attempts,
        initial_delay=initial_delay,
        max_delay=max_delay,
        exp_base=exp_base,
        jitter=jitter,
        http_status_codes=list(http_status_codes),
    )


@dataclass(frozen=True)
class LLMToolCall:
    """Normalized tool/function call emitted by an LLM."""

    id: str
    name: str
    arguments: dict[str, Any]
    has_provider_id: bool = True


@dataclass(frozen=True)
class LLMMessage:
    """Provider-agnostic conversation message with optional lossless provider content."""

    role: Literal["system", "user", "assistant", "tool"]
    content: str | None = None
    tool_calls: list[LLMToolCall] = field(default_factory=list)
    tool_call_id: str | None = None
    name: str | None = None
    provider_content: Any = None


@dataclass(frozen=True)
class LLMResponse:
    """Normalized response returned by an LLM provider."""

    text: str | None = None
    tool_calls: list[LLMToolCall] = field(default_factory=list)
    provider_content: Any = None


class BaseLLMProvider(ABC):
    """Abstract base class for pluggable LLM providers."""

    provider_name: str
    model_name: str

    @abstractmethod
    async def generate(
        self,
        messages: list[LLMMessage],
        tools: list[MCPToolDefinition],
    ) -> LLMResponse:
        """Generate a response or tool-call requests given conversation messages and tools."""


class OpenAICompatibleLLMProvider(BaseLLMProvider):
    """LLM provider using the official OpenAI Python SDK against OpenAI-compatible endpoints."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        base_url: str | None = None,
        temperature: float = 0.2,
        timeout: float = 30.0,
        provider_name: str = "openai_compatible",
    ) -> None:
        self.provider_name = provider_name
        self.model_name = model
        self.temperature = temperature
        client_kwargs: dict[str, Any] = {
            "api_key": api_key,
            "timeout": timeout,
        }
        if base_url:
            client_kwargs["base_url"] = base_url
        self._client = AsyncOpenAI(**client_kwargs)

    @staticmethod
    def _format_tools(tools: list[MCPToolDefinition]) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.input_schema,
                },
            }
            for tool in tools
        ]

    @staticmethod
    def _format_messages(messages: list[LLMMessage]) -> list[dict[str, Any]]:
        formatted: list[dict[str, Any]] = []
        for msg in messages:
            if msg.role == "assistant" and msg.tool_calls:
                formatted.append(
                    {
                        "role": "assistant",
                        "content": msg.content or "",
                        "tool_calls": [
                            {
                                "id": tc.id,
                                "type": "function",
                                "function": {
                                    "name": tc.name,
                                    "arguments": json.dumps(tc.arguments),
                                },
                            }
                            for tc in msg.tool_calls
                        ],
                    }
                )
            elif msg.role == "tool":
                formatted.append(
                    {
                        "role": "tool",
                        "tool_call_id": msg.tool_call_id or "",
                        "content": msg.content or "{}",
                    }
                )
            else:
                formatted.append(
                    {
                        "role": msg.role,
                        "content": msg.content or "",
                    }
                )
        return formatted

    async def generate(
        self,
        messages: list[LLMMessage],
        tools: list[MCPToolDefinition],
    ) -> LLMResponse:
        kwargs: dict[str, Any] = {
            "model": self.model_name,
            "messages": self._format_messages(messages),
            "temperature": self.temperature,
        }
        if tools:
            kwargs["tools"] = self._format_tools(tools)

        try:
            completion = await self._client.chat.completions.create(**kwargs)
        except openai.AuthenticationError as exc:
            logger.error("LLM authentication failed for provider %s", self.provider_name)
            raise ConfigurationError(
                "LLM provider rejected the configured API key. Please check LLM_API_KEY."
            ) from exc
        except openai.APITimeoutError as exc:
            logger.warning("LLM request timed out: %s", exc)
            raise ServiceUnavailableError(
                "LLM provider request timed out. Please try again."
            ) from exc
        except openai.RateLimitError as exc:
            logger.warning("LLM rate limit hit: %s", exc)
            raise ServiceUnavailableError(
                "LLM provider rate limit reached. Please retry shortly."
            ) from exc
        except openai.APIError as exc:
            logger.error("LLM API error (%s): %s", type(exc).__name__, exc)
            raise ServiceUnavailableError(
                "LLM provider returned an error while generating a response.",
                status_code=502,
            ) from exc

        choice = completion.choices[0].message
        tool_calls: list[LLMToolCall] = []
        for tc in choice.tool_calls or []:
            raw_args = tc.function.arguments or "{}"
            try:
                parsed_args = json.loads(raw_args)
                if not isinstance(parsed_args, dict):
                    parsed_args = {}
            except ValueError:
                parsed_args = {}
            tool_calls.append(
                LLMToolCall(
                    id=tc.id or f"call_{uuid.uuid4().hex[:10]}",
                    name=tc.function.name,
                    arguments=parsed_args,
                )
            )

        return LLMResponse(
            text=choice.content.strip() if choice.content else None,
            tool_calls=tool_calls,
        )


class GeminiLLMProvider(BaseLLMProvider):
    """LLM provider using the official Google GenAI Python SDK (`google-genai`)."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        temperature: float = 0.2,
        timeout: float = 30.0,
        retry_options: genai_types.HttpRetryOptions | None = None,
        httpx_async_client: Any = None,
    ) -> None:
        self.provider_name = "gemini"
        self.model_name = model
        self.temperature = temperature
        self.timeout = timeout
        self.retry_options = retry_options or build_gemini_retry_options()
        http_opts_kwargs: dict[str, Any] = {"retry_options": self.retry_options}
        if httpx_async_client is not None:
            http_opts_kwargs["httpx_async_client"] = httpx_async_client
        self._client = genai.Client(
            api_key=api_key,
            http_options=genai_types.HttpOptions(**http_opts_kwargs),
        )

    @staticmethod
    def _clone_provider_content(content: genai_types.Content) -> genai_types.Content:
        """Clone native Gemini Content losslessly (preserving thought parts and thought_signatures)."""
        dumped = content.model_dump(exclude_none=True)
        if not dumped.get("role"):
            dumped["role"] = "model"
        return genai_types.Content.model_validate(dumped)

    @staticmethod
    def _build_contents(messages: list[LLMMessage]) -> tuple[str | None, list[genai_types.Content]]:
        system_parts: list[str] = []
        contents: list[genai_types.Content] = []
        native_call_ids: set[str] = set()
        pending_tool_parts: list[genai_types.Part] = []

        def _flush_tool_parts() -> None:
            if pending_tool_parts:
                contents.append(genai_types.Content(role="user", parts=list(pending_tool_parts)))
                pending_tool_parts.clear()

        for msg in messages:
            if msg.role == "system":
                if msg.content:
                    system_parts.append(msg.content)
                continue

            if msg.role == "tool":
                try:
                    parsed = json.loads(msg.content or "{}")
                    response_dict = parsed if isinstance(parsed, dict) else {"result": parsed}
                except ValueError:
                    response_dict = {"result": msg.content or ""}

                fr_kwargs: dict[str, Any] = {
                    "name": msg.name or "tool",
                    "response": response_dict,
                }
                if msg.tool_call_id and msg.tool_call_id in native_call_ids:
                    fr_kwargs["id"] = msg.tool_call_id
                pending_tool_parts.append(genai_types.Part.from_function_response(**fr_kwargs))
                continue

            _flush_tool_parts()

            if msg.role == "user":
                contents.append(
                    genai_types.Content(
                        role="user",
                        parts=[genai_types.Part.from_text(text=msg.content or "")],
                    )
                )
            elif msg.role == "assistant":
                for tc in msg.tool_calls:
                    if tc.has_provider_id and tc.id:
                        native_call_ids.add(tc.id)

                if msg.provider_content is not None:
                    if isinstance(msg.provider_content, genai_types.Content):
                        preserved = GeminiLLMProvider._clone_provider_content(msg.provider_content)
                    else:
                        preserved = genai_types.Content.model_validate(msg.provider_content)
                        if not preserved.role:
                            preserved.role = "model"
                    contents.append(preserved)
                    continue

                parts: list[genai_types.Part] = []
                if msg.content:
                    parts.append(genai_types.Part.from_text(text=msg.content))
                for tc in msg.tool_calls:
                    parts.append(
                        genai_types.Part.from_function_call(
                            name=tc.name,
                            args=tc.arguments,
                        )
                    )
                if parts:
                    contents.append(genai_types.Content(role="model", parts=parts))

        _flush_tool_parts()
        system_instruction = "\n\n".join(system_parts) if system_parts else None
        return system_instruction, contents

    async def generate(
        self,
        messages: list[LLMMessage],
        tools: list[MCPToolDefinition],
    ) -> LLMResponse:
        system_instruction, contents = self._build_contents(messages)
        tool_decls = [
            genai_types.FunctionDeclaration(
                name=tool.name,
                description=tool.description,
                parameters_json_schema=tool.input_schema,
            )
            for tool in tools
        ]
        config = genai_types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=self.temperature,
            tools=[genai_types.Tool(function_declarations=tool_decls)] if tool_decls else None,
        )

        try:
            response = await asyncio.wait_for(
                self._client.aio.models.generate_content(
                    model=self.model_name,
                    contents=contents,
                    config=config,
                ),
                timeout=self.timeout,
            )
        except (asyncio.TimeoutError, TimeoutError) as exc:
            logger.warning("Gemini API request timed out after %ss", self.timeout)
            raise ServiceUnavailableError(
                "Gemini LLM provider request timed out. Please try again."
            ) from exc
        except genai_errors.APIError as exc:
            logger.error("Gemini API error (%s)", exc.code)
            if exc.code in (401, 403):
                raise ConfigurationError(
                    "Gemini API rejected the configured API key. Please check LLM_API_KEY."
                ) from exc
            if exc.code == 429:
                raise ServiceUnavailableError(
                    "Gemini LLM provider rate limit reached. Please retry shortly."
                ) from exc
            if exc.code in (503, 504):
                raise ServiceUnavailableError(
                    "Gemini LLM provider is temporarily unavailable. Please retry shortly.",
                    status_code=503,
                ) from exc
            raise ServiceUnavailableError(
                "Gemini LLM provider returned an error while generating a response.",
                status_code=502,
            ) from exc

        tool_calls: list[LLMToolCall] = []
        text_parts: list[str] = []
        preserved_content: genai_types.Content | None = None

        candidates = getattr(response, "candidates", None) or []
        if candidates and getattr(candidates[0], "content", None):
            raw_content = candidates[0].content
            preserved_content = self._clone_provider_content(raw_content)
            for part in raw_content.parts or []:
                if getattr(part, "thought", False):
                    continue
                if getattr(part, "text", None):
                    text_parts.append(part.text)
                if getattr(part, "function_call", None):
                    fc = part.function_call
                    fc_name = getattr(fc, "name", None)
                    if not isinstance(fc_name, str) or not fc_name.strip():
                        continue
                    raw_id = getattr(fc, "id", None)
                    has_provider_id = bool(raw_id)
                    raw_args = getattr(fc, "args", None)
                    parsed_args = dict(raw_args) if isinstance(raw_args, dict) else {}
                    tool_calls.append(
                        LLMToolCall(
                            id=raw_id or f"call_{uuid.uuid4().hex[:10]}",
                            name=fc_name.strip(),
                            arguments=parsed_args,
                            has_provider_id=has_provider_id,
                        )
                    )

        final_text = "\n".join(text_parts).strip() if text_parts else None
        if not final_text and not tool_calls:
            final_text = "I could not generate a response for that request. Please try rephrasing."

        return LLMResponse(
            text=final_text,
            tool_calls=tool_calls,
            provider_content=preserved_content if tool_calls else None,
        )


def validate_llm_configuration(settings: Settings) -> dict[str, Any]:
    """Validate LLM configuration without exposing secret values."""
    provider = settings.llm_provider.strip().lower()
    api_key = settings.llm_api_key.strip()
    model = settings.llm_model.strip()

    if provider not in {"openai_compatible", "openai", "gemini"}:
        raise ConfigurationError(
            f"Unsupported LLM_PROVIDER '{settings.llm_provider}'. "
            "Supported values: openai_compatible, openai, gemini."
        )
    if api_key.lower() in _PLACEHOLDER_VALUES:
        raise ConfigurationError(
            "LLM_API_KEY is missing or still set to a placeholder. "
            "Configure a valid LLM_API_KEY in your environment variables."
        )
    if model.lower() in _PLACEHOLDER_VALUES:
        raise ConfigurationError(
            "LLM_MODEL is missing or still set to a placeholder. "
            "Configure a valid LLM_MODEL in your environment variables."
        )
    if not (0.0 <= settings.llm_temperature <= 2.0):
        raise ConfigurationError("LLM_TEMPERATURE must be between 0.0 and 2.0.")

    base_url = settings.llm_base_url.strip() or None
    if base_url and not (base_url.startswith("http://") or base_url.startswith("https://")):
        raise ConfigurationError("LLM_BASE_URL must start with http:// or https://.")

    return {
        "provider": provider,
        "api_key": api_key,
        "model": model,
        "base_url": base_url,
        "temperature": settings.llm_temperature,
        "timeout": settings.llm_timeout,
    }


def create_llm_provider(settings: Settings) -> BaseLLMProvider:
    """Instantiate the configured LLM provider after validating environment settings."""
    cfg = validate_llm_configuration(settings)
    if cfg["provider"] == "gemini":
        return GeminiLLMProvider(
            api_key=cfg["api_key"],
            model=cfg["model"],
            temperature=cfg["temperature"],
            timeout=cfg["timeout"],
        )

    return OpenAICompatibleLLMProvider(
        api_key=cfg["api_key"],
        model=cfg["model"],
        base_url=cfg["base_url"],
        temperature=cfg["temperature"],
        timeout=cfg["timeout"],
        provider_name=cfg["provider"],
    )
