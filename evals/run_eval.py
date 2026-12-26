"""Run the Text-to-SQL evaluation set."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from collections import Counter
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]


# Allow direct script execution without requiring an editable package install.
sys.path.insert(0, str(ROOT / "src"))

from text2sql.config import (
    DB_URI,
    GEMINI_MODEL,
    GROQ_MODEL,
    LLM_PROVIDER,
    MAX_CORRECTIONS,
    OPENAI_MODEL,
    USE_RETRIEVAL,
)
from text2sql.dialects.engine import SQLExecutor
from text2sql.dialects.factory import get_dialect
from text2sql.graph import run_pipeline

QUESTIONS_PATH = Path(__file__).with_name("questions.json")
RESULTS_DIR = Path(__file__).with_name("results")
MODEL_NAME = {
    "openai": OPENAI_MODEL,
    "gemini": GEMINI_MODEL,
}.get(LLM_PROVIDER, GROQ_MODEL)


def _normalize(value: Any) -> Any:
    """Normalize database values for result-set comparison."""


    # PostgreSQL and pipeline JSON can represent the same value differently.
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, tuple):
        return [_normalize(item) for item in value]
    if isinstance(value, list):
        return [_normalize(item) for item in value]
    if isinstance(value, dict):
        return {key: _normalize(item) for key, item in value.items()}
    return value


def _row_key(row: list[Any] | tuple[Any, ...]) -> tuple[str, ...]:
    """Create a hashable row key."""
    return tuple(
        json.dumps(_normalize(value), sort_keys=True, default=str)
        for value in row
    )


def _same_results(
    generated_rows: list[list[Any]],
    gold_rows: list[tuple[Any, ...]],
    gold_sql: str,
) -> bool:
    """Compare result sets, preserving order only for ordered gold SQL."""
    generated = [_row_key(row) for row in generated_rows]
    gold = [_row_key(row) for row in gold_rows]


    # An explicit ORDER BY is the only case where row position is meaningful.
    if re.search(r"\bORDER\s+BY\b", gold_sql, re.IGNORECASE):
        return generated == gold
    return Counter(generated) == Counter(gold)


def _execute_gold(sql: str) -> tuple[list[tuple[Any, ...]], str | None]:
    """Execute gold SQL through the shared database executor."""


    # The shared executor applies the same safety and database settings as the app.
    rows, _, error = SQLExecutor(DB_URI, get_dialect()).execute(sql)
    return rows or [], error


def _metric(results: list[dict[str, Any]], key: str) -> float:
    """Calculate a pass rate for a result field."""
    if not results:
        return 0.0
    return sum(bool(result[key]) for result in results) / len(results)


def _failure_type(
    passed: bool,
    generated_error: str | None,
    gold_error: str | None,
) -> str | None:
    """Classify a failed evaluation result."""
    if passed:
        return None

    error = f"{generated_error or ''} {gold_error or ''}".lower()
    if "429" in error or "rate limit" in error or "rate_limit" in error:
        return "rate_limit"
    if any(
        marker in error
        for marker in (
            "connection",
            "operationalerror",
            "timeout",
            "server closed",
            "could not connect",
        )
    ):
        return "infrastructure"
    if gold_error:
        return "gold_sql_error"
    if generated_error:
        return "sql_or_pipeline_error"
    return "result_mismatch"


def _is_rate_limited(result: dict[str, Any]) -> bool:
    """Identify a result caused by an API rate limit."""
    if result.get("failure_type") == "rate_limit":
        return True
    error = " ".join(
        str(result.get(key) or "")
        for key in ("generated_error", "gold_error")
    ).lower()
    return "429" in error or "rate limit" in error or "rate_limit" in error


def _difficulty_text(results: list[dict[str, Any]], difficulty: str) -> str:
    """Format one difficulty tier with count and percentage."""
    subset = [result for result in results if result["difficulty"] == difficulty]
    if not subset:
        return "N/A"
    passed = sum(bool(result["passed"]) for result in subset)
    return f"{difficulty}: {passed}/{len(subset)} ({_metric(subset, 'passed'):.1%})"


def _print_summary(results: list[dict[str, Any]]) -> None:
    """Print evaluation metrics as a compact table."""
    if not results:
        print("\nNo questions evaluated.")
        return

    print("\nEvaluation summary")
    print(f"{'Metric':<32} {'Value':>10}")
    print("-" * 43)
    print(f"{'Execution accuracy':<32} {_metric(results, 'passed'):>9.1%}")
    print(f"{'Valid SQL rate':<32} {_metric(results, 'valid_sql'):>9.1%}")


    # Only questions that needed correction should enter this success rate.
    failed_first = [result for result in results if result["attempts"] > 1]
    correction_rate = (
        sum(result["correction_success"] for result in failed_first) / len(failed_first)
        if failed_first
        else 0.0
    )
    print(f"{'Correction success rate':<32} {correction_rate:>9.1%}")
    print(
        f"{'Average attempts':<32} "
        f"{sum(result['attempts'] for result in results) / len(results):>9.2f}"
    )
    print(
        f"{'Average latency (s)':<32} "
        f"{sum(result['latency'] for result in results) / len(results):>9.2f}"
    )

    print("\nExecution accuracy by difficulty")
    print(f"{'Difficulty':<20} {'Accuracy':>10}")
    print("-" * 31)
    for difficulty in ("easy", "medium", "hard"):
        print(f"{difficulty:<20} {_difficulty_text(results, difficulty):>18}")


async def _evaluate(question: dict[str, Any]) -> dict[str, Any]:
    """Evaluate one question and return its result record."""
    started = time.perf_counter()
    state: dict[str, Any] = {}
    pipeline_error: str | None = None
    try:
        state = await run_pipeline(question["question"])
    except Exception as exc:


        # Preserve the pipeline failure in the report instead of stopping the set.
        pipeline_error = str(exc)

    execution = state.get("execution_result") or {}
    validation = state.get("validation_result") or {}
    attempts = int(state.get("iteration_count", 0)) + 1
    generated_sql = state.get("final_sql_query") or state.get("sql_query")
    generated_rows = execution.get("rows", []) if execution.get("status") == "success" else []
    generated_error = (
        execution.get("error_message") or execution.get("error") or pipeline_error
    )

    gold_rows, gold_error = _execute_gold(question["gold_sql"])


    # A pass requires valid gold execution and the same result set from the pipeline.
    passed = (
        not gold_error
        and execution.get("status") == "success"
        and _same_results(generated_rows, gold_rows, question["gold_sql"])
    )
    latency_s = time.perf_counter() - started

    return {
        "id": question["id"],
        "question": question["question"],
        "difficulty": question["difficulty"],
        "model": MODEL_NAME,
        "gold_sql": question["gold_sql"],
        "generated_sql": generated_sql,
        "passed": passed,
        "failure_type": _failure_type(passed, generated_error, gold_error),
        "validation_errors": (
            validation.get("errors", [])
            if validation.get("status") == "error"
            else []
        ),
        "valid_sql": (
            validation.get("status") == "success"
            or execution.get("status") == "success"
            and not generated_error
        ),
        "retrieved_tables": state.get("retrieved_tables", []),
        "attempts": attempts,
        "correction_success": attempts > 1 and execution.get("status") == "success",
        "prompt_tokens": int(state.get("prompt_tokens", 0)),
        "completion_tokens": int(state.get("completion_tokens", 0)),
        "latency_s": latency_s,
        "latency": latency_s,
        "generated_error": generated_error,
        "gold_error": gold_error,
    }


def _select_questions(
    questions: list[dict[str, Any]],
    limit: int | None,
    per_difficulty: int | None,
) -> list[dict[str, Any]]:
    """Select questions by first-N limit or balanced difficulty count."""
    if per_difficulty is not None:
        selected: list[dict[str, Any]] = []
        for difficulty in ("easy", "medium", "hard"):
            tier = [item for item in questions if item["difficulty"] == difficulty]
            selected.extend(tier[:per_difficulty])
        return selected
    if limit is not None:
        return questions[:limit]
    return questions


async def _run(
    limit: int | None,
    per_difficulty: int | None,
    initial_results: list[dict[str, Any]] | None = None,
    checkpoint: Callable[[list[dict[str, Any]]], None] | None = None,
    questions_path: Path = QUESTIONS_PATH,
) -> list[dict[str, Any]]:
    """Run the evaluation set and return all result records."""
    questions = json.loads(questions_path.read_text(encoding="utf-8"))


    # Slicing keeps --limit predictable: it always runs the first N questions.
    questions = _select_questions(questions, limit, per_difficulty)
    delay_seconds = float(os.environ.get("EVAL_DELAY_SECONDS", "1"))
    if delay_seconds < 0:
        raise ValueError("EVAL_DELAY_SECONDS must be non-negative")
    results = list(initial_results or [])
    completed_ids = {
        str(result["id"])
        for result in results
        if result.get("id") is not None and not _is_rate_limited(result)
    }
    remaining = [
        question for question in questions
        if str(question["id"]) not in completed_ids
    ]

    for index, question in enumerate(remaining):
        result = await _evaluate(question)
        results.append(result)
        if checkpoint:
            checkpoint(results)
        if _is_rate_limited(result):
            break
        if index + 1 < len(remaining):
            # Pace requests to avoid burst-driven Groq rate-limit errors.
            await asyncio.sleep(delay_seconds)
    return results


def _write_results(
    path: Path,
    results: list[dict[str, Any]],
    timestamp: str,
    questions_path: Path,
) -> None:
    """Save a complete or partial evaluation result file."""
    output = {
        "timestamp": timestamp,
        "settings": {
            "use_retrieval": USE_RETRIEVAL,
            "max_corrections": MAX_CORRECTIONS,
            "model": MODEL_NAME,
            "questions_file": str(questions_path),
        },
        "results": results,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(output, indent=2, default=str), encoding="utf-8")


def main() -> None:
    """Parse arguments, run evaluations, and save results."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, help="Run only the first N questions")
    parser.add_argument(
        "--per-difficulty",
        type=int,
        help="Run up to N questions from each difficulty",
    )
    parser.add_argument(
        "--out",
        help="Save results to this exact JSON path",
    )
    parser.add_argument(
        "--questions",
        default=str(QUESTIONS_PATH),
        help="Read questions from this JSON file",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Resume incomplete results from the --out JSON file",
    )
    args = parser.parse_args()

    # UTC timestamps prevent result files from overwriting one another.
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    output_path = Path(args.out) if args.out else RESULTS_DIR / f"{timestamp}.json"
    questions_path = Path(args.questions)
    initial_results: list[dict[str, Any]] = []

    if args.resume:
        if not args.out:
            parser.error("--resume requires --out")
        if not output_path.is_file():
            parser.error(f"Cannot resume; result file does not exist: {output_path}")
        previous = json.loads(output_path.read_text(encoding="utf-8"))
        if previous.get("settings", {}).get("use_retrieval") != USE_RETRIEVAL:
            parser.error("Cannot resume a result file with different retrieval settings")
        expected_model = {
            "openai": OPENAI_MODEL,
            "gemini": GEMINI_MODEL,
        }.get(LLM_PROVIDER, GROQ_MODEL)
        previous_model = previous.get("settings", {}).get("model")
        if previous_model not in (None, expected_model):
            parser.error("Cannot resume a result file with a different model")
        previous_questions = previous.get("settings", {}).get("questions_file")
        if previous_questions not in (None, str(questions_path)):
            parser.error("Cannot resume a result file with a different questions file")
        initial_results = [
            result
            for result in previous.get("results", [])
            if not _is_rate_limited(result)
        ]
        timestamp = str(previous.get("timestamp") or timestamp)

    def checkpoint(results: list[dict[str, Any]]) -> None:
        _write_results(output_path, results, timestamp, questions_path)

    results = asyncio.run(
        _run(
            args.limit,
            args.per_difficulty,
            initial_results,
            checkpoint,
            questions_path,
        )
    )
    _write_results(output_path, results, timestamp, questions_path)
    _print_summary(results)
    print(f"\nSaved: {output_path}")
    if any(_is_rate_limited(result) for result in results):
        print(
            "Rate limit hit; rerun with --resume after increasing "
            "EVAL_DELAY_SECONDS."
        )
        raise SystemExit(2)


if __name__ == "__main__":
    main()
