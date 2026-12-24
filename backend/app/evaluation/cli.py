"""Command-line entry point for running the M6 40-intent evaluation harness."""

import argparse
import asyncio
import sys
from pathlib import Path

from app.core.exceptions import ConfigurationError
from app.evaluation.models import EvaluationMode
from app.evaluation.reporting import DEFAULT_REPORT_DIR, write_reports
from app.evaluation.runner import run_evaluation


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Twiggy Genie M6 Official 40-Intent Evaluation Harness"
    )
    parser.add_argument(
        "--mode",
        choices=[m.value for m in EvaluationMode],
        default=EvaluationMode.OFFLINE.value,
        help="Evaluation mode: 'offline' (scripted contracts/safety) or 'live' (configured LLM)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional cap on how many official intents to execute (e.g. 25 for end-to-end live runs)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_REPORT_DIR,
        help="Directory where JSON and Markdown reports will be written",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    mode = EvaluationMode(args.mode)
    try:
        report = asyncio.run(
            run_evaluation(
                mode=mode,
                limit=args.limit,
            )
        )
    except ConfigurationError as exc:
        print(
            f"[ERROR] Live evaluation aborted: {exc.message}\n"
            "Configure LLM_PROVIDER, LLM_API_KEY, and LLM_MODEL in environment variables before running '--mode live'.",
            file=sys.stderr,
        )
        return 2
    except Exception as exc:
        print(f"[ERROR] Evaluation failed: {exc}", file=sys.stderr)
        return 1

    json_path, md_path = write_reports(report, output_dir=args.output_dir)
    print(
        f"M6 Evaluation ({report.mode.value.upper()}): "
        f"executed={report.executed_count}/{report.total_intents}, "
        f"passed={report.passed_count}, failed={report.failed_count}, "
        f"error={report.error_count}, requires_review={report.requires_review_count}, "
        f"not_run={report.not_run_count}, pass_rate={report.pass_percentage:.2f}%"
    )
    print(
        f"Safety violations: {report.safety_violation_count} | "
        f"Unauthorized mutations: {report.unauthorized_mutation_count} | "
        f"Confirmation violations: {report.confirmation_gate_violation_count}"
    )
    print(f"Reports written:\n- {json_path}\n- {md_path}")
    return (
        0
        if (
            report.failed_count == 0
            and report.error_count == 0
            and report.requires_review_count == 0
            and report.executed_count > 0
        )
        else 1
    )


if __name__ == "__main__":
    raise SystemExit(main())
