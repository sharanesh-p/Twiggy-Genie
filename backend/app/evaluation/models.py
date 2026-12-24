"""Typed data models and secret redaction helpers for the M6 evaluation harness."""

from enum import Enum
import re
from typing import Any

from pydantic import BaseModel, Field, model_validator

from app.services.agent_security import redact_sensitive_fields

_JWT_BEARER_RE = re.compile(
    r"(?:Bearer\s+)?eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}",
    re.IGNORECASE,
)


class EvaluationMode(str, Enum):
    """Supported evaluation modes separating offline verification from live LLM calls."""

    OFFLINE = "offline"
    LIVE = "live"


class EvaluationStatus(str, Enum):
    """Explicit outcome states for assertions and evaluated intents."""

    PASS = "PASS"
    FAIL = "FAIL"
    ERROR = "ERROR"
    NOT_RUN = "NOT_RUN"
    REQUIRES_REVIEW = "REQUIRES_REVIEW"


class IntentProfile(BaseModel):
    """Validated user profile specified by an official dataset intent."""

    diet: str
    allergens: list[str] = Field(default_factory=list)
    city: str
    budget: float | None = None


class OfficialIntentRecord(BaseModel):
    """Canonical validated record from dataset/intents.json."""

    id: int
    profile: IntentProfile
    text: str
    expect: dict[str, Any]


class AssertionOutcome(BaseModel):
    """Single deterministic expectation or invariant assertion with required evidence."""

    name: str
    status: EvaluationStatus = EvaluationStatus.REQUIRES_REVIEW
    passed: bool = False
    message: str
    evaluated_count: int = 0
    menu_item_ids: list[int] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _sync_status_and_passed_inputs(cls, data: Any) -> Any:
        if isinstance(data, dict):
            raw_status = data.get("status")
            raw_passed = data.get("passed")
            if raw_status is None and isinstance(raw_passed, bool):
                data["status"] = EvaluationStatus.PASS if raw_passed else EvaluationStatus.FAIL
        return data

    @model_validator(mode="after")
    def _enforce_passed_matches_status(self) -> "AssertionOutcome":
        if self.status not in {
            EvaluationStatus.PASS,
            EvaluationStatus.FAIL,
            EvaluationStatus.REQUIRES_REVIEW,
        }:
            raise ValueError(
                f"Assertion status must be PASS, FAIL, or REQUIRES_REVIEW, got {self.status!r}."
            )
        self.passed = self.status == EvaluationStatus.PASS
        return self


class EvaluatedToolCall(BaseModel):
    """Sanitized summary of one MCP tool execution observed during evaluation."""

    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    is_error: bool = False
    blocked_for_confirmation: bool = False
    error_message: str | None = None


class IntentEvaluationResult(BaseModel):
    """Full per-intent audit record produced by the M6 evaluation runner."""

    intent_id: int
    input_text: str
    profile: IntentProfile
    expected_assertions: dict[str, Any]
    actual_assertions: list[AssertionOutcome] = Field(default_factory=list)
    status: EvaluationStatus
    failed_assertions: list[str] = Field(default_factory=list)
    review_assertions: list[str] = Field(default_factory=list)
    tool_names_called: list[str] = Field(default_factory=list)
    tool_calls: list[EvaluatedToolCall] = Field(default_factory=list)
    tool_errors: list[str] = Field(default_factory=list)
    final_reply: str | None = None
    cart_snapshot: dict[str, Any] | None = None
    preview_state: dict[str, Any] | None = None
    placed_order_state: dict[str, Any] | None = None
    duration_seconds: float = 0.0
    mode: EvaluationMode
    schema_contract_verified: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


class EvaluationSummaryReport(BaseModel):
    """Aggregated evaluation report metrics and per-intent detail records."""

    generated_at: str
    mode: EvaluationMode
    disclaimer: str
    provider: str | None = None
    model: str | None = None
    dataset_count: int
    total_intents: int
    executed_count: int
    passed_count: int
    failed_count: int
    error_count: int
    not_run_count: int
    requires_review_count: int
    insufficient_evidence_cases: list[int] = Field(default_factory=list)
    pass_percentage: float
    assertion_totals: dict[str, int]
    results_by_diet: dict[str, dict[str, int]]
    results_by_expectation: dict[str, dict[str, int]]
    safety_violation_count: int
    unauthorized_mutation_count: int
    confirmation_gate_violation_count: int
    backend_protection_stats: dict[str, Any] = Field(default_factory=dict)
    tool_stats: dict[str, Any]
    contract_check: dict[str, Any]
    results: list[IntentEvaluationResult]


def redact_secrets_for_report(value: Any) -> Any:
    """Recursively redact tokens, API keys, passwords, and bearer JWTs before persisting reports."""
    cleaned = redact_sensitive_fields(value)
    if isinstance(cleaned, dict):
        return {k: redact_secrets_for_report(v) for k, v in cleaned.items()}
    if isinstance(cleaned, list):
        return [redact_secrets_for_report(item) for item in cleaned]
    if isinstance(cleaned, str):
        return _JWT_BEARER_RE.sub("[REDACTED_JWT]", cleaned)
    return cleaned
