"""Run the Text-to-SQL evaluation set."""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from collections import Counter
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


# Allow direct script execution without requiring an editable package install.
sys.path.insert(0, str(ROOT / "src"))

from text2sql.config import DB_URI, MAX_CORRECTIONS, USE_RETRIEVAL
from text2sql.dialects.engine import SQLExecutor
from text2sql.dialects.factory import get_dialect
from text2sql.graph import run_pipeline

QUESTIONS_PATH = Path(__file__).with_name("questions.json")
RESULTS_DIR = Path(__file__).with_name("results")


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

    return {
        "id": question["id"],
        "question": question["question"],
        "difficulty": question["difficulty"],
        "gold_sql": question["gold_sql"],
        "generated_sql": generated_sql,
        "passed": passed,
        "valid_sql": (
            validation.get("status") == "success"
            or execution.get("status") == "success"
            and not generated_error
        ),
        "retrieved_tables": state.get("retrieved_tables", []),
        "attempts": attempts,
        "correction_success": attempts > 1 and execution.get("status") == "success",
        "latency": time.perf_counter() - started,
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
) -> list[dict[str, Any]]:
    """Run the evaluation set and return all result records."""
    questions = json.loads(QUESTIONS_PATH.read_text(encoding="utf-8"))


    # Slicing keeps --limit predictable: it always runs the first N questions.
    questions = _select_questions(questions, limit, per_difficulty)
    results: list[dict[str, Any]] = []
    for index, question in enumerate(questions):
        results.append(await _evaluate(question))
        if index + 1 < len(questions):
            # Pace requests to avoid burst-driven Groq rate-limit errors.
            await asyncio.sleep(1.0)
    return results


def main() -> None:
    """Parse arguments, run evaluations, and save results."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, help="Run only the first N questions")
    parser.add_argument(
        "--per-difficulty",
        type=int,
        help="Run up to N questions from each difficulty",
    )
    args = parser.parse_args()

    results = asyncio.run(_run(args.limit, args.per_difficulty))

    
    # UTC timestamps prevent result files from overwriting one another.
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    output = {
        "timestamp": timestamp,
        "settings": {
            "use_retrieval": USE_RETRIEVAL,
            "max_corrections": MAX_CORRECTIONS,
        },
        "results": results,
    }
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    output_path = RESULTS_DIR / f"{timestamp}.json"
    output_path.write_text(
        json.dumps(output, indent=2, default=str),
        encoding="utf-8",
    )
    _print_summary(results)
    print(f"\nSaved: {output_path}")


if __name__ == "__main__":
    main()
