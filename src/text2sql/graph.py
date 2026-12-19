"""
LangGraph Graph
===============
MCP tools are called via mcp2cli subprocesses — no MultiServerMCPClient,
no tool schema injection, no langchain-mcp-adapters dependency.

Graph topology
--------------

  START
    |
  extract_schema           (mcp2cli: load_schema)
    |
  generate_sql             (LLM)
    |
  validate_sql <--------+  (mcp2cli: validate_sql)
    |                   |
    +- valid -> execute_sql   (mcp2cli: execute_sql)
    |               |
    |               +- success -> END
    |               +- error   -> correct_sql -> (loop)
    |
    +- invalid -> correct_sql -> (loop, max 3)

Usage
-----
# Terminal 1 — start the MCP server
python -m text2sql.mcp_server

# Terminal 2 — run a query
python -m text2sql.main "How many experiments were completed by r.shetty?"
"""
from __future__ import annotations

import logging
import time
from typing import Any

from langgraph.graph import END, StateGraph

from .config import MAX_CORRECTIONS
from .observability import log_request
from .nodes import (
    correct_sql,
    execute_sql,
    extract_schema,
    generate_sql,
    is_write_request,
    refuse_write_request,
    validate_sql,
)
from .state import GraphState

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Routing functions
# ---------------------------------------------------------------------------

def _route_after_validate(state: GraphState) -> str:
    result = state.get("validation_result") or {}
    if result.get("status") == "success":
        return "execute_sql"

    
    # Stop the loop before a failing query can cause repeated LLM corrections.
    if state.get("iteration_count", 0) >= MAX_CORRECTIONS:
        logger.warning("Max correction iterations reached after validation failure.")
        return END
    return "correct_sql"


def _route_after_generate(state: GraphState) -> str:
    """Skip validation for easy queries; executor still enforces all safety checks."""
    if state.get("complexity") == "easy":
        return "execute_sql"
    return "validate_sql"


def _route_after_extract(state: GraphState) -> str:
    """Route write requests to refusal before SQL generation."""
    if is_write_request(state["message"]):
        return "refuse_write_request"
    return "generate_sql"


def _route_after_execute(state: GraphState) -> str:
    result = state.get("execution_result") or {}
    if result.get("status") == "success":
        return END
    
    # The correction limit applies to both validation and execution failures.
    if state.get("iteration_count", 0) >= MAX_CORRECTIONS:
        logger.warning("Max correction iterations reached after execution failure.")
        return END
    return "correct_sql"


# ---------------------------------------------------------------------------
# Graph builder
# ---------------------------------------------------------------------------

def _build_graph() -> Any:
    builder = StateGraph(GraphState)

    builder.add_node("extract_schema", extract_schema)
    builder.add_node("generate_sql",   generate_sql)
    builder.add_node("validate_sql",   validate_sql)
    builder.add_node("execute_sql",    execute_sql)
    builder.add_node("correct_sql",    correct_sql)
    builder.add_node("refuse_write_request", refuse_write_request)

    builder.set_entry_point("extract_schema")
    builder.add_conditional_edges(
        "extract_schema",
        _route_after_extract,
        {
            "generate_sql": "generate_sql",
            "refuse_write_request": "refuse_write_request",
        },
    )
    builder.add_edge("refuse_write_request", END)
    builder.add_conditional_edges(
        "generate_sql",
        _route_after_generate,
        {"validate_sql": "validate_sql", "execute_sql": "execute_sql"},
    )

    builder.add_conditional_edges(
        "validate_sql",
        _route_after_validate,
        {"execute_sql": "execute_sql", "correct_sql": "correct_sql", END: END},
    )
    builder.add_conditional_edges(
        "execute_sql",
        _route_after_execute,
        {END: END, "correct_sql": "correct_sql"},
    )
    builder.add_edge("correct_sql", "validate_sql")

    return builder.compile()


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

# Compile once at import time — no client setup needed
_graph = _build_graph()


async def run_pipeline(user_question: str) -> dict[str, Any]:
    """
    Run the full Text-to-SQL pipeline for a user question.

    The MCP server must already be running:
        python -m text2sql.mcp_server
    """
    initial_state: GraphState = {
        "message": user_question,
        "schema_ddl": "",
        "sqlglot_schema": {},
        "sql_query": None,
        "validation_result": None,
        "execution_result": None,
        "result_columns": None,
        "final_sql_query": None,
        "retrieved_tables": [],
        "complexity": "easy",
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "iteration_count": 0,
        "error": None,
    }

    logger.info("Invoking graph for: %s", user_question)
    started = time.perf_counter()
    state = initial_state
    try:
        state = await _graph.ainvoke(initial_state)
    finally:
        latency_ms = int((time.perf_counter() - started) * 1000)
        log_request(state, latency_ms)
    return state
