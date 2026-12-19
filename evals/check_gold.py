"""Check whether every gold SQL query produces a useful result."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from text2sql.config import DB_URI, MAX_ROWS
from text2sql.dialects.engine import SQLExecutor
from text2sql.dialects.factory import get_dialect

QUESTIONS_PATH = Path(__file__).with_name("questions.json")


def _check(question: dict[str, Any], executor: SQLExecutor) -> tuple[str, int, str]:
    """Execute one gold query and classify its result."""
    try:
        rows, _, error = executor.execute(question["gold_sql"])
    except Exception as exc:
        return "ERROR", 0, str(exc)

    if error:
        return "ERROR", 0, error
    row_count = len(rows or [])
    if row_count == 0:
        return "EMPTY", row_count, ""
    if row_count >= MAX_ROWS:
        return "TOO_BIG", row_count, ""
    return "OK", row_count, ""


def main() -> None:
    """Check all gold queries and exit nonzero if any are problematic."""
    questions = json.loads(QUESTIONS_PATH.read_text(encoding="utf-8"))
    executor = SQLExecutor(DB_URI, get_dialect())
    results = []

    print(f"{'ID':>4} {'Difficulty':<10} {'Status':<8} {'Rows':>5}")
    print("-" * 32)
    for question in questions:
        status, row_count, error = _check(question, executor)
        results.append((question["id"], status))
        print(
            f"{question['id']:>4} "
            f"{question['difficulty']:<10} "
            f"{status:<8} "
            f"{row_count:>5}"
        )
        if error:
            print(f"  Error: {error}")

    problems = [question_id for question_id, status in results if status != "OK"]
    ok_count = len(results) - len(problems)
    print(f"\nSummary: {ok_count} OK vs {len(problems)} problems")
    print(f"Problem IDs: {', '.join(map(str, problems)) or 'none'}")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
