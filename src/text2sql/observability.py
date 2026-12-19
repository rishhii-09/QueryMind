"""Sanitized JSON request logging for Text-to-SQL runs."""
from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)


def log_request(state: dict[str, Any], latency_ms: int) -> None:
    """Write one sanitized JSON log line for a pipeline run."""
    execution = state.get("execution_result") or {}
    payload = {
        "question": state.get("message", ""),
        "retrieved_tables": state.get("retrieved_tables", []),
        "final_sql": state.get("final_sql_query"),
        "attempts": int(state.get("iteration_count", 0)) + 1,
        "status": execution.get("status", "error"),
        "latency_ms": latency_ms,
        "prompt_tokens": int(state.get("prompt_tokens", 0)),
        "completion_tokens": int(state.get("completion_tokens", 0)),
    }
    logger.info(json.dumps(payload, separators=(",", ":")))
