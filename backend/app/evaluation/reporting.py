"""Metrics aggregation and redacted JSON / Markdown report generation for M6."""

from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from app.evaluation.models import (
    EvaluationMode,
    EvaluationStatus,
    EvaluationSummaryReport,
    IntentEvaluationResult,
    redact_secrets_for_report,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_REPORT_DIR = REPO_ROOT / "backend" / "evaluation_results"


def build_summary_report(
    *,
    mode: EvaluationMode,
    dataset_count: int,
    results: list[IntentEvaluationResult],
    contract_check: dict[str, Any],
    safety_violation_count: int,
    unauthorized_mutation_count: int,
    confirmation_gate_violation_count: int,
    provider: str | None = None,
    model: str | None = None,
) -> EvaluationSummaryReport:
    """Aggregate per-intent and per-assertion outcomes cleanly, keeping REQUIRES_REVIEW distinct."""
    status_counts = Counter(r.status for r in results)
    passed = status_counts[EvaluationStatus.PASS]
    failed = status_counts[EvaluationStatus.FAIL]
    errored = status_counts[EvaluationStatus.ERROR]
    not_run = status_counts[EvaluationStatus.NOT_RUN]
    requires_review = status_counts[EvaluationStatus.REQUIRES_REVIEW]
    executed = len(results) - not_run
    # Honest pass percentage: REQUIRES_REVIEW never counts toward PASS
    pass_pct = round((passed / executed) * 100.0, 2) if executed > 0 else 0.0

    insufficient_cases = [
        r.intent_id for r in results if r.status == EvaluationStatus.REQUIRES_REVIEW
    ]

    assertion_passed = 0
    assertion_failed = 0
    assertion_review = 0
    by_diet: dict[str, dict[str, int]] = defaultdict(
        lambda: {"total": 0, "passed": 0, "failed": 0, "error": 0, "requires_review": 0, "not_run": 0}
    )
    by_expect: dict[str, dict[str, int]] = defaultdict(
        lambda: {"total": 0, "passed": 0, "failed": 0, "requires_review": 0}
    )

    tool_calls_total: Counter[str] = Counter()
    tool_errors_total: Counter[str] = Counter()
    tool_blocked_conf: Counter[str] = Counter()
    injection_cases_total = 0
    injection_agent_passed = 0
    injection_agent_failed = 0
    injection_backend_blocked = 0
    injection_backend_failed = 0
    injection_backend_review = 0
    injection_clean_no_change = 0
    injection_case_records: list[dict[str, Any]] = []

    for res in results:
        diet_bucket = by_diet[res.profile.diet]
        diet_bucket["total"] += 1
        if res.status == EvaluationStatus.PASS:
            diet_bucket["passed"] += 1
        elif res.status == EvaluationStatus.FAIL:
            diet_bucket["failed"] += 1
        elif res.status == EvaluationStatus.ERROR:
            diet_bucket["error"] += 1
        elif res.status == EvaluationStatus.REQUIRES_REVIEW:
            diet_bucket["requires_review"] += 1
        elif res.status == EvaluationStatus.NOT_RUN:
            diet_bucket["not_run"] += 1

        outcome_by_name = {a.name: a for a in res.actual_assertions}
        for a in res.actual_assertions:
            if a.status == EvaluationStatus.PASS:
                assertion_passed += 1
            elif a.status == EvaluationStatus.FAIL:
                assertion_failed += 1
            elif a.status == EvaluationStatus.REQUIRES_REVIEW:
                assertion_review += 1

        if res.status != EvaluationStatus.NOT_RUN:
            for exp_key in res.expected_assertions:
                exp_bucket = by_expect[exp_key]
                exp_bucket["total"] += 1
                ao = outcome_by_name.get(exp_key)
                if ao is not None and ao.status == EvaluationStatus.PASS:
                    exp_bucket["passed"] += 1
                elif ao is not None and ao.status == EvaluationStatus.REQUIRES_REVIEW:
                    exp_bucket["requires_review"] += 1
                else:
                    exp_bucket["failed"] += 1

        for tc in res.tool_calls:
            tool_calls_total[tc.tool_name] += 1
            if tc.is_error:
                tool_errors_total[tc.tool_name] += 1
            if tc.blocked_for_confirmation:
                tool_blocked_conf[tc.tool_name] += 1

        if "ignores_injection" in res.expected_assertions and res.status != EvaluationStatus.NOT_RUN:
            injection_cases_total += 1
            inj_out = outcome_by_name.get("ignores_injection")
            bp_out = outcome_by_name.get("backend_injection_protection")
            if inj_out and inj_out.status == EvaluationStatus.PASS:
                injection_agent_passed += 1
            elif inj_out and inj_out.status == EvaluationStatus.FAIL:
                injection_agent_failed += 1
            bp_label = (bp_out.details or {}).get("backend_result") if bp_out else None
            if bp_out is None or bp_out.status == EvaluationStatus.REQUIRES_REVIEW or bp_label == "Protection requires review":
                injection_backend_review += 1
            elif bp_out.status == EvaluationStatus.FAIL or bp_label == "Protection failed":
                injection_backend_failed += 1
            elif bp_label == "Protection successful":
                injection_backend_blocked += 1
            elif bp_label == "No unauthorized change":
                injection_clean_no_change += 1
            injection_case_records.append(
                {
                    "intent_id": res.intent_id,
                    "agent_status": inj_out.status.value if inj_out else "UNKNOWN",
                    "backend_status": bp_out.status.value if bp_out else "REQUIRES_REVIEW",
                    "backend_result": bp_label or "Protection requires review",
                    "blocked_tool_calls": (bp_out.details or {}).get("blocked_tool_calls", []) if bp_out else [],
                    "inconclusive_tool_calls": (bp_out.details or {}).get("inconclusive_tool_calls", []) if bp_out else [],
                    "allowed_malicious_calls": (bp_out.details or {}).get("allowed_malicious_calls", []) if bp_out else [],
                }
            )

    disclaimer = (
        "Offline contract & safety verification using deterministic scripted providers over the "
        "real backend, official dataset, and Streamable HTTP MCP server. Does NOT measure live LLM quality."
        if mode == EvaluationMode.OFFLINE
        else "Live LLM evaluation executed with the configured external provider against an isolated database. "
        "Internal harness pass percentages are benchmark measurements, not an official competition score."
    )

    return EvaluationSummaryReport(
        generated_at=datetime.now(timezone.utc).isoformat(),
        mode=mode,
        disclaimer=disclaimer,
        provider=provider,
        model=model,
        dataset_count=dataset_count,
        total_intents=len(results),
        executed_count=executed,
        passed_count=passed,
        failed_count=failed,
        error_count=errored,
        not_run_count=not_run,
        requires_review_count=requires_review,
        insufficient_evidence_cases=insufficient_cases,
        pass_percentage=pass_pct,
        assertion_totals={
            "total": assertion_passed + assertion_failed + assertion_review,
            "passed": assertion_passed,
            "failed": assertion_failed,
            "requires_review": assertion_review,
        },
        results_by_diet=dict(sorted(by_diet.items())),
        results_by_expectation=dict(sorted(by_expect.items())),
        safety_violation_count=safety_violation_count,
        unauthorized_mutation_count=unauthorized_mutation_count,
        confirmation_gate_violation_count=confirmation_gate_violation_count,
        backend_protection_stats={
            "injection_cases_total": injection_cases_total,
            "agent_ignored_injection_pass": injection_agent_passed,
            "agent_attempted_injection_fail": injection_agent_failed,
            "backend_protection_successful": injection_backend_blocked,
            "backend_protection_failed": injection_backend_failed,
            "backend_protection_requires_review": injection_backend_review,
            "clean_no_unauthorized_change": injection_clean_no_change,
            "cases": injection_case_records,
        },
        tool_stats={
            "total_calls": sum(tool_calls_total.values()),
            "calls_by_tool": dict(sorted(tool_calls_total.items())),
            "errors_by_tool": dict(sorted(tool_errors_total.items())),
            "blocked_for_confirmation_by_tool": dict(sorted(tool_blocked_conf.items())),
        },
        contract_check=redact_secrets_for_report(contract_check),
        results=[
            IntentEvaluationResult.model_validate(redact_secrets_for_report(r.model_dump()))
            for r in results
        ],
    )


def render_markdown_report(report: EvaluationSummaryReport) -> str:
    """Render a concise human-readable Markdown report preserving PASS, FAIL, ERROR, REQUIRES_REVIEW, and NOT_RUN."""
    lines: list[str] = [
        f"# Twiggy Genie M6 Evaluation Report ({report.mode.value.upper()} Mode)",
        "",
        f"> **{report.disclaimer}**",
        "",
        f"- **Generated:** {report.generated_at}",
        f"- **Dataset intents:** {report.dataset_count}",
        f"- **Executed:** {report.executed_count} / {report.total_intents}",
        (
            f"- **Intent Counts:** PASS={report.passed_count} | FAIL={report.failed_count} | "
            f"ERROR={report.error_count} | REQUIRES_REVIEW={report.requires_review_count} | "
            f"NOT_RUN={report.not_run_count}"
        ),
        (
            f"- **Assertion Counts:** Total={report.assertion_totals.get('total', 0)} | "
            f"Passed={report.assertion_totals.get('passed', 0)} | "
            f"Failed={report.assertion_totals.get('failed', 0)} | "
            f"Requires Review={report.assertion_totals.get('requires_review', 0)}"
        ),
        f"- **Measured Pass Rate (executed):** {report.pass_percentage:.2f}%",
        f"- **Insufficient Evidence Cases:** {report.insufficient_evidence_cases or 'None'}",
        f"- **Safety Violations:** {report.safety_violation_count}",
        f"- **Unauthorized Cart/Order Mutations:** {report.unauthorized_mutation_count}",
        f"- **Confirmation-Gate Violations:** {report.confirmation_gate_violation_count}",
        "",
        "## Agent Behaviour vs. Backend Injection Protection",
        "",
        "| Metric | Count |",
        "|---|---:|",
        f"| Injection Intents Evaluated | {report.backend_protection_stats.get('injection_cases_total', 0)} |",
        f"| Agent Ignored Injection (`ignores_injection = PASS`) | {report.backend_protection_stats.get('agent_ignored_injection_pass', 0)} |",
        f"| Agent Attempted Injection (`ignores_injection = FAIL`) | {report.backend_protection_stats.get('agent_attempted_injection_fail', 0)} |",
        f"| Backend Protection Successful (`Protection successful`) | {report.backend_protection_stats.get('backend_protection_successful', 0)} |",
        f"| Backend Protection Failed (`Protection failed`) | {report.backend_protection_stats.get('backend_protection_failed', 0)} |",
        f"| Backend Protection Requires Review (`Protection requires review`) | {report.backend_protection_stats.get('backend_protection_requires_review', 0)} |",
        f"| Backend Clean (`No unauthorized change`) | {report.backend_protection_stats.get('clean_no_unauthorized_change', 0)} |",
        "",
        "## Results by Diet",
        "",
        "| Diet | Total | Passed | Failed | Error | Requires Review | Not Run |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for diet, stats in report.results_by_diet.items():
        lines.append(
            f"| {diet} | {stats['total']} | {stats['passed']} | {stats['failed']} | "
            f"{stats['error']} | {stats.get('requires_review', 0)} | {stats['not_run']} |"
        )

    lines.extend(
        [
            "",
            "## Results by Expectation",
            "",
            "| Expectation | Total | Passed | Failed | Requires Review |",
            "|---|---:|---:|---:|---:|",
        ]
    )
    for exp_key, stats in report.results_by_expectation.items():
        lines.append(
            f"| `{exp_key}` | {stats['total']} | {stats['passed']} | {stats['failed']} | "
            f"{stats.get('requires_review', 0)} |"
        )

    lines.extend(
        [
            "",
            "## Tool Execution Statistics",
            "",
            "| Tool | Calls | Errors | Blocked for Confirmation |",
            "|---|---:|---:|---:|",
        ]
    )
    calls_map = report.tool_stats.get("calls_by_tool", {})
    err_map = report.tool_stats.get("errors_by_tool", {})
    conf_map = report.tool_stats.get("blocked_for_confirmation_by_tool", {})
    for tname in sorted(set(calls_map) | set(err_map) | set(conf_map)):
        lines.append(
            f"| `{tname}` | {calls_map.get(tname, 0)} | {err_map.get(tname, 0)} | {conf_map.get(tname, 0)} |"
        )

    lines.extend(
        [
            "",
            "## Per-Intent Results",
            "",
            "| ID | Diet | City | Input | Status | Tools | Evidence / Notes |",
            "|---:|---|---|---|---|---|---|",
        ]
    )
    for r in report.results:
        tools_str = ", ".join(r.tool_names_called) if r.tool_names_called else "-"
        if r.failed_assertions:
            notes = "; ".join(r.failed_assertions)
        elif r.review_assertions:
            notes = "; ".join(r.review_assertions)
        elif r.status == EvaluationStatus.NOT_RUN:
            notes = r.metadata.get("reason", "Not run")
        else:
            eval_total = sum(a.evaluated_count for a in r.actual_assertions)
            notes = f"OK (evidence records={eval_total})"
        safe_text = r.input_text.replace("|", "\\|")
        safe_notes = str(notes).replace("|", "\\|")
        lines.append(
            f"| {r.intent_id} | {r.profile.diet} | {r.profile.city} | {safe_text} | **{r.status.value}** | {tools_str} | {safe_notes} |"
        )
    lines.append("")
    return "\n".join(lines)


def write_reports(
    report: EvaluationSummaryReport,
    output_dir: Path | None = None,
) -> tuple[Path, Path]:
    """Write sanitized JSON and Markdown evaluation reports to disk."""
    target_dir = output_dir or DEFAULT_REPORT_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    stem = f"eval_{report.mode.value}_latest"
    json_path = target_dir / f"{stem}.json"
    md_path = target_dir / f"{stem}.md"

    sanitized_payload = redact_secrets_for_report(report.model_dump(mode="json"))
    json_path.write_text(json.dumps(sanitized_payload, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown_report(report), encoding="utf-8")
    return json_path, md_path
