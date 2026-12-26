"""Tests for evaluation result records."""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from evals import run_eval


def test_validation_errors_are_saved_in_result(monkeypatch):
    """Failed validation details are preserved in the evaluation output."""
    async def fake_run_pipeline(_question):
        return {
            "iteration_count": 1,
            "sql_query": "SELECT",
            "final_sql_query": None,
            "validation_result": {
                "status": "error",
                "errors": ["Expected a query"],
            },
            "execution_result": {
                "status": "error",
                "error_message": "Validation failed",
            },
        }

    monkeypatch.setattr(run_eval, "run_pipeline", fake_run_pipeline)
    monkeypatch.setattr(run_eval, "_execute_gold", lambda _sql: ([], None))

    result = asyncio.run(
        run_eval._evaluate(
            {
                "id": 1,
                "question": "Show results",
                "difficulty": "easy",
                "gold_sql": "SELECT 1",
            }
        )
    )

    assert result["validation_errors"] == ["Expected a query"]
