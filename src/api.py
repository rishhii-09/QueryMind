"""FastAPI bridge for the QueryMind dashboard."""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from text2sql import nodes
from text2sql.graph import run_pipeline
from text2sql.retrieval import retrieve

app = FastAPI(title="QueryMind API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_pipeline_lock = asyncio.Lock()
QUESTIONS_PATH = Path(__file__).resolve().parents[1] / "evals" / "questions.json"


class QueryRequest(BaseModel):
    """Request body for a natural-language query."""

    question: str
    use_retrieval: bool = False


class QueryResponse(BaseModel):
    """Dashboard-ready pipeline response."""

    sql: str
    columns: list[str]
    rows: list[list[Any]]
    retrieved_tables: list[str]
    attempts: int
    latency_ms: int
    prompt_tokens: int
    valid_sql: bool
    error: str | None


def _prompt_tokens(question: str, state: dict[str, Any], use_retrieval: bool) -> int:
    """Estimate prompt tokens from the schema and retrieved context."""
    schema = state.get("schema_ddl", "")
    text = question + schema
    if use_retrieval:
        result = retrieve(question, schema)
        text += result.schema_ddl + result.glossary_block + result.examples_block
    return max(1, (len(text) + 3) // 4)


async def _run_with_retrieval(
    question: str,
    use_retrieval: bool,
) -> dict[str, Any]:
    """Run the pipeline with a request-specific retrieval toggle."""
    async with _pipeline_lock:
        original = nodes.USE_RETRIEVAL
        nodes.USE_RETRIEVAL = use_retrieval
        try:
            return await run_pipeline(question)
        finally:
            nodes.USE_RETRIEVAL = original


@app.get("/api/health")
def health() -> dict[str, str]:
    """Return backend and database health."""
    return {"status": "ok", "database": "Neon PostgreSQL"}


@app.get("/api/questions")
def questions() -> list[dict[str, Any]]:
    """Return question-library metadata from the evaluation set."""
    items = json.loads(QUESTIONS_PATH.read_text(encoding="utf-8"))
    return [
        {
            "id": item["id"],
            "question": item["question"],
            "difficulty": item.get("difficulty", "medium"),
        }
        for item in items
    ]


@app.post("/api/query", response_model=QueryResponse)
async def query(request: QueryRequest) -> QueryResponse:
    """Run Text-to-SQL and return dashboard-ready output."""
    started = time.perf_counter()
    state: dict[str, Any] = {}
    pipeline_error: str | None = None
    try:
        state = await _run_with_retrieval(
            request.question,
            request.use_retrieval,
        )
    except Exception as exc:
        pipeline_error = str(exc)

    execution = state.get("execution_result") or {}
    validation = state.get("validation_result") or {}
    sql = state.get("final_sql_query") or state.get("sql_query") or ""
    columns = state.get("result_columns") or execution.get("columns", [])
    rows = execution.get("rows", []) if execution.get("status") == "success" else []
    error = (
        execution.get("error_message")
        or execution.get("error")
        or pipeline_error
    )

    return QueryResponse(
        sql=sql,
        columns=columns,
        rows=rows,
        retrieved_tables=state.get("retrieved_tables", []),
        attempts=int(state.get("iteration_count", 0)) + 1,
        latency_ms=int((time.perf_counter() - started) * 1000),
        prompt_tokens=_prompt_tokens(
            request.question,
            state,
            request.use_retrieval,
        ),
        valid_sql=validation.get("status") == "success",
        error=error,
    )
