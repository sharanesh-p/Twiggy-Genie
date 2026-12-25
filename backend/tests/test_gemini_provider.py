"""Regression tests for Gemini thought_signature preservation and OpenAI provider stability."""

import json
from types import SimpleNamespace
from typing import Any

from google.genai import types as genai_types
import pytest
from sqlalchemy.orm import Session

from app.services.llm_provider import (
    GeminiLLMProvider,
    OpenAICompatibleLLMProvider,
)
from tests.test_ai_chat import mint_auth_headers, open_wired_chat_client


@pytest.fixture()
def anyio_backend() -> str:
    return "asyncio"


def _make_gemini_response(content: genai_types.Content) -> SimpleNamespace:
    return SimpleNamespace(candidates=[SimpleNamespace(content=content)])


@pytest.mark.anyio
async def test_gemini_preserves_thought_signature_with_real_mcp_execution(
    test_db_engine,
    db_session: Session,
) -> None:
    """Single tool-call round trip preserves thought_signature and executes real MCP search."""
    recorded_requests: list[list[genai_types.Content]] = []
    sig_1 = b"gemini-thought-sig-iter-1"

    provider = GeminiLLMProvider(api_key="test-gemini-key", model="gemini-2.5-flash")

    async def fake_generate_content(*, model: str, contents: list[genai_types.Content], config: Any):
        recorded_requests.append(contents)
        if len(recorded_requests) == 1:
            model_content = genai_types.Content(
                role="model",
                parts=[
                    genai_types.Part(
                        thought=True,
                        text="I should search for South Indian restaurants.",
                        thought_signature=b"gemini-thought-part-sig",
                    ),
                    genai_types.Part(
                        function_call=genai_types.FunctionCall(
                            id="gem_call_1",
                            name="search_restaurants",
                            args={"cuisine": "South Indian"},
                        ),
                        thought_signature=sig_1,
                    ),
                ],
            )
            return _make_gemini_response(model_content)

        # Second call: verify first model turn retained exact thought_signature and tool result follows
        assert len(contents) == 3
        assert contents[0].role == "user"
        assert contents[1].role == "model"
        assert contents[1].parts[0].thought is True
        assert contents[1].parts[0].thought_signature == b"gemini-thought-part-sig"
        assert contents[1].parts[1].function_call.name == "search_restaurants"
        assert contents[1].parts[1].thought_signature == sig_1

        assert contents[2].role == "user"
        fr = contents[2].parts[0].function_response
        assert fr.name == "search_restaurants"
        assert fr.id == "gem_call_1"
        assert fr.response["count"] == 1
        assert fr.response["restaurants"][0]["name"] == "Dosa Darbar"

        return _make_gemini_response(
            genai_types.Content(
                role="model",
                parts=[genai_types.Part.from_text(text="Found Dosa Darbar in Jayanagar!")],
            )
        )

    provider._client = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(generate_content=fake_generate_content)
        )
    )

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: provider,
    ) as (api_client, _store):
        _uid, headers = await mint_auth_headers(api_client)
        resp = await api_client.post(
            "/api/chat",
            json={"message": "Find South Indian restaurants"},
            headers=headers,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["reply"] == "Found Dosa Darbar in Jayanagar!"
        assert data["tool_calls"][0]["tool_name"] == "search_restaurants"
        assert data["tool_calls"][0]["result"]["restaurants"][0]["name"] == "Dosa Darbar"
        assert len(recorded_requests) == 2


@pytest.mark.anyio
async def test_gemini_multiple_tool_calls_and_multiple_iterations_preserve_all_signatures(
    test_db_engine,
    db_session: Session,
) -> None:
    """Multiple parallel tool calls and multiple iterations preserve every thought_signature."""
    recorded_requests: list[list[genai_types.Content]] = []
    sig_multi_a = b"sig-multi-a"
    sig_multi_b = b"sig-multi-b"
    sig_iter_2 = b"sig-iter-2-add-cart"

    provider = GeminiLLMProvider(api_key="test-gemini-key", model="gemini-2.5-flash")

    async def fake_generate_content(*, model: str, contents: list[genai_types.Content], config: Any):
        recorded_requests.append(contents)
        turn = len(recorded_requests)

        if turn == 1:
            # Iteration 1: 2 parallel tool calls, each with its own thought_signature
            return _make_gemini_response(
                genai_types.Content(
                    role="model",
                    parts=[
                        genai_types.Part(
                            function_call=genai_types.FunctionCall(
                                id="call_a",
                                name="search_restaurants",
                                args={"cuisine": "South Indian"},
                            ),
                            thought_signature=sig_multi_a,
                        ),
                        genai_types.Part(
                            function_call=genai_types.FunctionCall(
                                id="call_b",
                                name="get_menu",
                                args={"restaurant_id": 2},
                            ),
                            thought_signature=sig_multi_b,
                        ),
                    ],
                )
            )

        if turn == 2:
            # Verify both parallel function calls + both grouped responses exist
            assert contents[1].role == "model"
            assert contents[1].parts[0].thought_signature == sig_multi_a
            assert contents[1].parts[1].thought_signature == sig_multi_b
            assert contents[2].role == "user"
            assert len(contents[2].parts) == 2
            assert contents[2].parts[0].function_response.name == "search_restaurants"
            assert contents[2].parts[0].function_response.id == "call_a"
            assert contents[2].parts[1].function_response.name == "get_menu"
            assert contents[2].parts[1].function_response.id == "call_b"

            menu_items = contents[2].parts[1].function_response.response["menu_items"]
            dosa = next(i for i in menu_items if i["name"] == "Mysore Masala Dosa")

            # Iteration 2: add_to_cart (testing user_id spoofing neutralization + sig_iter_2)
            return _make_gemini_response(
                genai_types.Content(
                    role="model",
                    parts=[
                        genai_types.Part(
                            function_call=genai_types.FunctionCall(
                                name="add_to_cart",  # omit id to test optional fc.id path too
                                args={
                                    "user_id": "attacker-user",
                                    "restaurant_id": 2,
                                    "menu_item_id": dosa["menu_item_id"],
                                    "quantity": 2,
                                },
                            ),
                            thought_signature=sig_iter_2,
                        )
                    ],
                )
            )

        # Iteration 3: verify ALL prior model turns kept their thought_signatures
        assert len(contents) == 5
        assert contents[1].parts[0].thought_signature == sig_multi_a
        assert contents[1].parts[1].thought_signature == sig_multi_b
        assert contents[3].role == "model"
        assert contents[3].parts[0].thought_signature == sig_iter_2
        assert contents[4].role == "user"
        assert contents[4].parts[0].function_response.name == "add_to_cart"
        # No fabricated id when Gemini omitted fc.id
        assert contents[4].parts[0].function_response.id is None
        assert contents[4].parts[0].function_response.response["cart"]["total_amount"] == 280.0

        return _make_gemini_response(
            genai_types.Content(
                role="model",
                parts=[genai_types.Part.from_text(text="Added 2 Mysore Masala Dosas (₹280).")],
            )
        )

    provider._client = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(generate_content=fake_generate_content)
        )
    )

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: provider,
    ) as (api_client, _store):
        user_id, headers = await mint_auth_headers(api_client)
        resp = await api_client.post(
            "/api/chat",
            json={
                "message": "Check South Indian food and add 2 Mysore Masala Dosas",
            },
            headers=headers,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert [t["tool_name"] for t in data["tool_calls"]] == [
            "search_restaurants",
            "get_menu",
            "add_to_cart",
        ]
        # Verify model-supplied user_id was stripped before MCP execution
        assert "user_id" not in data["tool_calls"][2]["arguments"]
        assert "280" in data["reply"]
        assert len(recorded_requests) == 3

        # Verify real DB cart updated for authenticated user
        cart = (await api_client.get("/api/cart/me", headers=headers)).json()
        assert cart["user_id"] == user_id
        assert cart["item_count"] == 2
        assert cart["total_amount"] == 280.0


@pytest.mark.anyio
async def test_gemini_order_confirmation_safeguard_and_confirmed_placement(
    test_db_engine,
    db_session: Session,
) -> None:
    """Gemini attempting place_order without confirmation is blocked; /confirm places real order."""
    provider = GeminiLLMProvider(api_key="test-gemini-key", model="gemini-2.5-flash")
    call_count = 0

    async def fake_generate_content(*, model: str, contents: list[genai_types.Content], config: Any):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return _make_gemini_response(
                genai_types.Content(
                    role="model",
                    parts=[
                        genai_types.Part(
                            function_call=genai_types.FunctionCall(
                                id="ord_try_1",
                                name="place_order",
                                args={
                                    "user_id": "gem-order-user",
                                    "delivery_address": "12 Indiranagar, Bengaluru",
                                },
                            ),
                            thought_signature=b"sig-order-gate",
                        )
                    ],
                )
            )
        assert contents[1].parts[0].thought_signature == b"sig-order-gate"
        gate_payload = contents[2].parts[0].function_response.response
        assert gate_payload["confirmation_required"] is True
        return _make_gemini_response(
            genai_types.Content(
                role="model",
                parts=[genai_types.Part.from_text(text="Please confirm your Dosa Darbar order.")],
            )
        )

    provider._client = SimpleNamespace(
        aio=SimpleNamespace(
            models=SimpleNamespace(generate_content=fake_generate_content)
        )
    )

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: provider,
    ) as (api_client, _store):
        _uid, headers = await mint_auth_headers(api_client)
        _other_id, other_headers = await mint_auth_headers(api_client)
        # Seed cart via authenticated REST
        menu = (await api_client.get("/api/restaurants/2/menu")).json()
        item = next(i for i in menu if i["is_available"])
        await api_client.post(
            "/api/cart/items",
            json={"menu_item_id": item["id"], "quantity": 1},
            headers=headers,
        )

        # Gemini tries place_order -> blocked by confirmation gate
        chat_resp = await api_client.post(
            "/api/chat",
            json={
                "message": "Order now to 12 Indiranagar, Bengaluru",
            },
            headers=headers,
        )
        assert chat_resp.status_code == 200
        chat_data = chat_resp.json()
        assert chat_data["requires_confirmation"] is True
        assert chat_data["order"] is None
        assert chat_data["tool_calls"][0]["blocked_for_confirmation"] is True

        # Confirm via /api/chat/confirm -> creates real order
        confirm_resp = await api_client.post(
            "/api/chat/confirm",
            json={
                "session_id": chat_data["session_id"],
                "confirm": True,
                "delivery_address": "12 Indiranagar, Bengaluru",
            },
            headers=headers,
        )
        assert confirm_resp.status_code == 200
        order = confirm_resp.json()["order"]
        assert order["order_status"] == "PLACED"

        # Cross-user order access remains forbidden
        forbidden = await api_client.get(
            f"/api/orders/{order['id']}",
            headers=other_headers,
        )
        assert forbidden.status_code == 403


@pytest.mark.anyio
async def test_openai_compatible_provider_unchanged(
    test_db_engine,
    db_session: Session,
) -> None:
    """OpenAICompatibleLLMProvider continues formatting tool_calls and tool messages cleanly."""
    recorded_payloads: list[list[dict[str, Any]]] = []
    provider = OpenAICompatibleLLMProvider(
        api_key="test-openai-key",
        model="gpt-4o-mini",
        base_url="https://api.openai.com/v1",
    )

    async def fake_create(*, model: str, messages: list[dict[str, Any]], temperature: float, tools: list[dict[str, Any]] | None = None):
        recorded_payloads.append(messages)
        if len(recorded_payloads) == 1:
            tc = SimpleNamespace(
                id="call_oai_1",
                function=SimpleNamespace(
                    name="search_restaurants",
                    arguments=json.dumps({"cuisine": "Italian"}),
                ),
            )
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=[tc]))]
            )

        # Verify OpenAI format preserved (0=system, 1=user, 2=assistant, 3=tool)
        assert messages[0]["role"] == "system"
        assert messages[1]["role"] == "user"
        assert messages[2]["role"] == "assistant"
        assert messages[2]["tool_calls"][0]["id"] == "call_oai_1"
        assert messages[3]["role"] == "tool"
        assert messages[3]["tool_call_id"] == "call_oai_1"

        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content="Found Bella Napoli Pizzeria!", tool_calls=[])
                )
            ]
        )

    provider._client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create))
    )

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: provider,
    ) as (api_client, _store):
        _uid, headers = await mint_auth_headers(api_client)
        resp = await api_client.post(
            "/api/chat",
            json={"message": "Find Italian restaurants"},
            headers=headers,
        )
        assert resp.status_code == 200
        assert resp.json()["reply"] == "Found Bella Napoli Pizzeria!"
        assert len(recorded_payloads) == 2


def _gemini_ok_json(text: str = "TWIGGY_GEMINI_TEST_OK") -> dict[str, Any]:
    return {
        "candidates": [
            {
                "content": {
                    "role": "model",
                    "parts": [{"text": text}],
                }
            }
        ]
    }


def _gemini_error_json(status_code: int, message: str, status: str) -> dict[str, Any]:
    return {
        "error": {
            "code": status_code,
            "message": message,
            "status": status,
        }
    }


def test_gemini_default_retry_configuration_is_bounded() -> None:
    """Default GeminiLLMProvider configures bounded native SDK HttpRetryOptions."""
    provider = GeminiLLMProvider(api_key="sk-secret-do-not-log-123", model="gemini-2.5-flash", timeout=120.0)
    opts = provider.retry_options
    assert opts.attempts == 7
    assert opts.initial_delay == 1.0
    assert opts.max_delay == 20.0
    assert opts.exp_base == 2.0
    assert opts.jitter == 1.0
    assert set(opts.http_status_codes or []) == {408, 429, 500, 502, 503, 504}
    assert 400 not in (opts.http_status_codes or [])
    assert 401 not in (opts.http_status_codes or [])
    assert 403 not in (opts.http_status_codes or [])
    assert provider._client._api_client._async_retry.stop.max_attempt_number == 7


@pytest.mark.anyio
async def test_gemini_retry_503_then_200_succeeds_and_redacts_secrets(caplog) -> None:
    """Single 503 followed by 200 succeeds via native SDK retry without leaking API key."""
    import httpx2
    import logging
    from app.services.llm_provider import LLMMessage, build_gemini_retry_options

    secret_key = "AIza-SUPER-SECRET-TEST-KEY-987654"
    attempts = 0

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx2.Response(
                503,
                json=_gemini_error_json(503, "This model is currently experiencing high demand.", "UNAVAILABLE"),
            )
        return httpx2.Response(200, json=_gemini_ok_json("Recovered after 503"))

    mock_client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    provider = GeminiLLMProvider(
        api_key=secret_key,
        model="gemini-2.5-flash",
        timeout=30.0,
        retry_options=build_gemini_retry_options(initial_delay=0.0, max_delay=0.0, jitter=0.0),
        httpx_async_client=mock_client,
    )
    with caplog.at_level(logging.DEBUG):
        res = await provider.generate([LLMMessage(role="user", content="hi")], [])

    assert res.text == "Recovered after 503"
    assert attempts == 2
    assert secret_key not in caplog.text


@pytest.mark.anyio
async def test_gemini_retry_multiple_503_then_200_succeeds() -> None:
    """Multiple consecutive 503 responses followed by 200 within attempt budget succeed."""
    import httpx2
    from app.services.llm_provider import LLMMessage, build_gemini_retry_options

    attempts = 0

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal attempts
        attempts += 1
        if attempts <= 4:
            return httpx2.Response(
                503,
                json=_gemini_error_json(503, "High demand", "UNAVAILABLE"),
            )
        return httpx2.Response(200, json=_gemini_ok_json("Recovered on attempt 5"))

    mock_client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    provider = GeminiLLMProvider(
        api_key="test-key",
        model="gemini-2.5-flash",
        timeout=30.0,
        retry_options=build_gemini_retry_options(initial_delay=0.0, max_delay=0.0, jitter=0.0),
        httpx_async_client=mock_client,
    )
    res = await provider.generate([LLMMessage(role="user", content="hi")], [])
    assert res.text == "Recovered on attempt 5"
    assert attempts == 5


@pytest.mark.anyio
async def test_gemini_retry_exhaustion_503_stops_at_7_and_raises_503(caplog) -> None:
    """Continuous 503 terminates at exactly 7 attempts and raises ServiceUnavailableError(503)."""
    import httpx2
    import logging
    from app.core.exceptions import ServiceUnavailableError
    from app.services.llm_provider import LLMMessage, build_gemini_retry_options

    secret_key = "AIza-EXHAUST-SECRET-KEY-5555"
    attempts = 0

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal attempts
        attempts += 1
        return httpx2.Response(
            503,
            json=_gemini_error_json(503, "This model is currently experiencing high demand.", "UNAVAILABLE"),
        )

    mock_client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    provider = GeminiLLMProvider(
        api_key=secret_key,
        model="gemini-2.5-flash",
        timeout=30.0,
        retry_options=build_gemini_retry_options(initial_delay=0.0, max_delay=0.0, jitter=0.0),
        httpx_async_client=mock_client,
    )
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(ServiceUnavailableError) as exc_info:
            await provider.generate([LLMMessage(role="user", content="hi")], [])

    assert attempts == 7
    assert exc_info.value.status_code == 503
    assert "temporarily unavailable" in exc_info.value.message.lower()
    assert secret_key not in exc_info.value.message
    assert secret_key not in caplog.text


@pytest.mark.anyio
@pytest.mark.parametrize("status_code", [400, 401, 403])
async def test_gemini_permanent_client_errors_are_not_retried(status_code: int) -> None:
    """HTTP 400, 401, and 403 are permanent errors and must execute exactly 1 attempt."""
    import httpx2
    from app.core.exceptions import ConfigurationError, ServiceUnavailableError
    from app.services.llm_provider import LLMMessage, build_gemini_retry_options

    attempts = 0

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal attempts
        attempts += 1
        return httpx2.Response(
            status_code,
            json=_gemini_error_json(status_code, "Permanent client error", "INVALID_ARGUMENT"),
        )

    mock_client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    provider = GeminiLLMProvider(
        api_key="test-key",
        model="gemini-2.5-flash",
        timeout=30.0,
        retry_options=build_gemini_retry_options(initial_delay=0.0, max_delay=0.0, jitter=0.0),
        httpx_async_client=mock_client,
    )
    expected_exc = ConfigurationError if status_code in (401, 403) else ServiceUnavailableError
    with pytest.raises(expected_exc):
        await provider.generate([LLMMessage(role="user", content="hi")], [])
    assert attempts == 1


@pytest.mark.anyio
async def test_gemini_retry_429_retries_within_bounded_policy() -> None:
    """HTTP 429 follows the configured transient retry policy and recovers cleanly."""
    import httpx2
    from app.services.llm_provider import LLMMessage, build_gemini_retry_options

    attempts = 0

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal attempts
        attempts += 1
        if attempts <= 2:
            return httpx2.Response(
                429,
                json=_gemini_error_json(429, "Quota temporarily exceeded", "RESOURCE_EXHAUSTED"),
            )
        return httpx2.Response(200, json=_gemini_ok_json("Recovered after 429"))

    mock_client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    provider = GeminiLLMProvider(
        api_key="test-key",
        model="gemini-2.5-flash",
        timeout=30.0,
        retry_options=build_gemini_retry_options(initial_delay=0.0, max_delay=0.0, jitter=0.0),
        httpx_async_client=mock_client,
    )
    res = await provider.generate([LLMMessage(role="user", content="hi")], [])
    assert res.text == "Recovered after 429"
    assert attempts == 3


@pytest.mark.anyio
async def test_gemini_tool_call_not_replayed_when_followup_generation_fails_503(
    test_db_engine,
    db_session: Session,
) -> None:
    """When turn-2 Gemini generation fails after exhausting 503 retries, MCP mutation executes exactly once."""
    import httpx2
    from sqlalchemy import select
    from app.models.entities import CartItem
    from app.services.llm_provider import build_gemini_retry_options

    turn_1_attempts = 0
    turn_2_attempts = 0
    turn_3_attempts = 0

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal turn_1_attempts, turn_2_attempts, turn_3_attempts
        body = json.loads(request.content.decode("utf-8"))
        fr_count = sum(
            1
            for c in (body.get("contents") or [])
            for part in (c.get("parts") or [])
            if "functionResponse" in part
        )
        if fr_count == 0:
            turn_1_attempts += 1
            if turn_1_attempts == 1:
                return httpx2.Response(
                    503,
                    json=_gemini_error_json(503, "High demand", "UNAVAILABLE"),
                )
            return httpx2.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "role": "model",
                                "parts": [
                                    {
                                        "functionCall": {
                                            "id": "fc_menu_once",
                                            "name": "get_menu",
                                            "args": {"restaurant_id": 2},
                                        }
                                    }
                                ],
                            }
                        }
                    ]
                },
            )
        if fr_count == 1:
            turn_2_attempts += 1
            return httpx2.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "role": "model",
                                "parts": [
                                    {
                                        "functionCall": {
                                            "id": "fc_add_once",
                                            "name": "add_to_cart",
                                            "args": {"menu_item_id": target_item_id, "quantity": 1},
                                        }
                                    }
                                ],
                            }
                        }
                    ]
                },
            )
        turn_3_attempts += 1
        return httpx2.Response(
            503,
            json=_gemini_error_json(503, "High demand on followup", "UNAVAILABLE"),
        )

    mock_client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    provider = GeminiLLMProvider(
        api_key="test-key",
        model="gemini-2.5-flash",
        timeout=30.0,
        retry_options=build_gemini_retry_options(initial_delay=0.0, max_delay=0.0, jitter=0.0),
        httpx_async_client=mock_client,
    )

    async with open_wired_chat_client(
        test_db_engine,
        db_session,
        llm_factory=lambda _s: provider,
    ) as (api_client, _store):
        uid, headers = await mint_auth_headers(api_client)
        menu = (await api_client.get("/api/restaurants/2/menu", headers=headers)).json()
        dosa = next(i for i in menu if i["name"] == "Mysore Masala Dosa")
        target_item_id = dosa["id"]

        resp = await api_client.post(
            "/api/chat",
            json={"message": "Show Dosa Darbar menu and add 1 Mysore Masala Dosa to my cart"},
            headers=headers,
        )
        assert resp.status_code == 503
        # Turn 1 recovered from 503->200 (get_menu once); turn 2 emitted add_to_cart once; turn 3 exhausted 7 attempts
        assert turn_1_attempts == 2
        assert turn_2_attempts == 1
        assert turn_3_attempts == 7

        # Real DB cart proves add_to_cart executed strictly ONCE (quantity == 1, not replayed!)
        with Session(test_db_engine) as verify_s:
            items = list(verify_s.scalars(select(CartItem)).all())
            assert len(items) == 1
            assert items[0].menu_item_id == target_item_id
            assert items[0].quantity == 1
