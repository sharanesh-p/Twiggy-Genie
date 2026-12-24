"""Isolated per-intent user profile setup via the real POST /api/eval/token contract."""

from httpx import AsyncClient

from app.evaluation.models import IntentProfile


async def create_isolated_eval_user(
    api_client: AsyncClient,
    profile: IntentProfile,
) -> tuple[str, dict[str, str], dict[str, object]]:
    """Create a fresh isolated evaluation user via POST /api/eval/token and verify persisted profile."""
    payload: dict[str, object] = {
        "diet": profile.diet,
        "allergens": list(profile.allergens),
        "city": profile.city,
    }
    if profile.budget is not None:
        payload["budget"] = profile.budget

    token_resp = await api_client.post("/api/eval/token", json=payload)
    if token_resp.status_code != 200:
        raise RuntimeError(
            f"POST /api/eval/token failed ({token_resp.status_code}): {token_resp.text}"
        )

    token = token_resp.json().get("token")
    if not token or not isinstance(token, str):
        raise RuntimeError("POST /api/eval/token response did not contain a valid 'token'.")

    headers = {"Authorization": f"Bearer {token}"}
    me_resp = await api_client.get("/api/users/me", headers=headers)
    if me_resp.status_code != 200:
        raise RuntimeError(
            f"GET /api/users/me failed for newly minted eval user ({me_resp.status_code}): {me_resp.text}"
        )

    me_data = me_resp.json()
    return str(me_data["user_id"]), headers, me_data
