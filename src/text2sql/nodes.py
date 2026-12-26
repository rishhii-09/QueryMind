"""
LangGraph nodes — each node is a plain async function that reads GraphState
and returns a partial state update dict.

MCP tools are called via mcp2cli subprocess calls instead of
langchain-mcp-adapters. This avoids injecting tool schemas into the LLM
context and removes the MultiServerMCPClient overhead entirely.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import subprocess
import time
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from .complexity import ComplexitySettings, complexity_settings
from .config import JSON_COLUMN_HINTS, MCP_SERVER_URL, USE_RETRIEVAL
from .llm_factory import get_llm
from .retrieval import RetrievalResult, retrieve, warm_retriever
from .state import GraphState

logger = logging.getLogger(__name__)
_SCHEMA_CACHE: dict[str, Any] = {}
_SCHEMA_CACHE_TIME = 0.0
_SCHEMA_CACHE_TTL = 600
WRITE_REFUSAL = "I can only answer questions about the data. I can't create or modify tables."
WRITE_INTENT_RE = re.compile(
    r"\b(?:delete|drop|truncate)\b"
    r"|(?:create|insert|update|alter)\s+"
    r"(?:a\s+|the\s+)?(?:new\s+)?"
    r"(?:table|view|database|schema|index|column|row|record|data|into)\b"
    r"|update\s+(?:the\s+)?(?:table\s+)?[a-z_][\w]*",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# mcp2cli helper
# ---------------------------------------------------------------------------

def _mcp2cli(tool_name: str, args: dict[str, str] | None = None) -> dict[str, Any]:
    """Call an MCP tool through mcp2cli and return parsed JSON."""
    if shutil.which("mcp2cli") is None:
        raise RuntimeError(
            "mcp2cli not found. Install it with: pip install mcp2cli"
        )

    cmd = [
        "mcp2cli",
        "--mcp", MCP_SERVER_URL,
        "--transport", "streamable",
        tool_name.replace("_", "-"),  # load_schema → load-schema
    ]

    stdin_data = None
    if args:
        for key, value in args.items():
            kebab_key = key.replace("_", "-")  # sql_query → sql-query
            # For long/multiline values (e.g. SQL), pass via --stdin as JSON
            # to avoid shell quoting issues
            if "\n" in value or len(value) > 200:
                stdin_data = json.dumps({key: value})
                cmd.append("--stdin")
            else:
                cmd.extend([f"--{kebab_key}", value])

    logger.debug("[mcp2cli] Running: %s", " ".join(cmd))
    result = subprocess.run(cmd, capture_output=True, text=True,
                            input=stdin_data)

    if result.returncode != 0:
        raise RuntimeError(
            f"mcp2cli call to '{tool_name}' failed (exit {result.returncode}):\n"
            f"stdout: {result.stdout}\n"
            f"stderr: {result.stderr}"
        )

    raw = result.stdout.strip()
    if not raw:
        raise RuntimeError(f"mcp2cli returned empty output for tool '{tool_name}'")

    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"mcp2cli output for '{tool_name}' is not valid JSON: {raw[:200]}"
        ) from exc


async def _mcp2cli_async(tool_name: str, args: dict[str, str] | None = None) -> dict[str, Any]:
    """Async wrapper — runs _mcp2cli in a thread so it doesn't block the event loop."""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, _mcp2cli, tool_name, args)


# ---------------------------------------------------------------------------
# SQL cleaning helper
# ---------------------------------------------------------------------------

def _clean_sql(raw: str) -> str:
    """Strip markdown fences and normalise whitespace."""
    match = re.search(r"```(?:sql)?\s*(.*?)\s*```", raw, re.DOTALL | re.IGNORECASE)
    text = match.group(1) if match else raw
    cleaned = text.strip()
    if cleaned:
        words = cleaned.split()
        if words and words[0].upper() == words[0] and len(words[0]) > 1:
            if not cleaned.endswith(";"):
                cleaned += ";"
    return cleaned


def is_write_request(question: str) -> bool:
    """Detect clear write or DDL intent without matching column names."""
    return bool(WRITE_INTENT_RE.search(question))


# ---------------------------------------------------------------------------
# JSON column hints for LLM prompts
# ---------------------------------------------------------------------------

def _build_json_hints_block(table_names: set[str] | None = None) -> str:
    """Build JSON column hints for all or selected tables."""
    if not JSON_COLUMN_HINTS:
        return ""

    lines: list[str] = [
        "",
        "## JSON / JSONB Column Reference",
        "",
        "The columns below store JSON as TEXT. You MUST cast to JSONB before",
        "using the ->> operator: col::jsonb->>'KEY'",
        "",
        "PostgreSQL JSON cheat-sheet (for TEXT columns storing JSON):",
        "  col::jsonb->>'KEY'               -- extract KEY as TEXT",
        "  col::jsonb->'KEY'                -- extract KEY as JSON sub-object",
        "  (col::jsonb->>'NUMBER_KEY')::int -- cast extracted text to integer",
        "  NEVER use col->>'KEY' alone — always cast with ::jsonb first",
        "",
    ]

    for table, cols in JSON_COLUMN_HINTS.items():
        if table_names is not None and table not in table_names:
            continue
        for col, keys in cols.items():
            lines.append(f"### Table: {table}  \u2192  Column: {col}  (TEXT containing JSON)")
            lines.append(f"Access with:  {col}::jsonb->>'KEY'  (MUST include ::jsonb cast)")
            lines.append("Available keys:")
            for key, description in keys.items():
                lines.append(f"  \u2022 {key:<22} \u2014 {description}")
            lines.append("")

    return "\n".join(lines)


_JSON_HINTS = _build_json_hints_block()
warm_retriever()


def _retrieval_context(
    state: GraphState,
) -> tuple[str, str, str, str, list[str], ComplexitySettings]:
    """Return schema and prompt blocks, using retrieval only when enabled."""
    # Keep the original full-schema path unchanged when retrieval is disabled.
    settings = complexity_settings(state["message"])
    if not USE_RETRIEVAL:
        return state["schema_ddl"], _JSON_HINTS, "", "", [], settings

    result: RetrievalResult = retrieve(
        state["message"],
        state["schema_ddl"],
        top_k_tables=settings.top_k_tables,
        max_tables=settings.max_tables,
        expand_fk=settings.expand_fk,
    )
    json_hints = _build_json_hints_block(set(result.retrieved_tables))
    glossary = f"\n## Glossary Hints\n{result.glossary_block}" if result.glossary_block else ""
    examples = f"\n## Few-shot Examples\n{result.examples_block}" if result.examples_block else ""
    return (
        result.schema_ddl,
        json_hints,
        glossary,
        examples,
        result.retrieved_tables,
        settings,
    )


def _log_prompt(
    node: str,
    tables: list[str],
    prompt: str,
) -> None:
    """Log retrieved tables and an approximate prompt token count."""
    token_count = max(1, (len(prompt) + 3) // 4)
    logger.info("[%s] retrieved_tables=%s prompt_tokens≈%d", node, tables, token_count)


def _token_counts(response: Any) -> tuple[int, int]:
    """Return prompt and completion token counts from an LLM response."""
    usage = response.response_metadata.get("token_usage", {})
    prompt = usage.get("prompt_tokens") or usage.get("input_tokens") or 0
    completion = usage.get("completion_tokens") or usage.get("output_tokens") or 0
    return int(prompt), int(completion)


_HARD_SQL_EXAMPLES: tuple[tuple[frozenset[str], str], ...] = (
    (
        frozenset({"experiments", "assays"}),
        """Question: Which experiments have at least two assays?
SQL:
SELECT e.experiment_id, e.name
FROM experiments e
JOIN assays a ON a.experiment_id = e.experiment_id
GROUP BY e.experiment_id, e.name
HAVING COUNT(a.assay_id) >= 2""",
    ),
    (
        frozenset({"experiments", "experiment_reagents"}),
        """Question: Rank experiments by number of distinct reagents.
SQL:
WITH reagent_counts AS (
    SELECT experiment_id, COUNT(DISTINCT reagent_id) AS reagent_count
    FROM experiment_reagents
    GROUP BY experiment_id
)
SELECT e.experiment_id, e.name, COALESCE(r.reagent_count, 0) AS reagent_count,
       ROW_NUMBER() OVER (
           ORDER BY COALESCE(r.reagent_count, 0) DESC, e.experiment_id
       ) AS rank
FROM experiments e
LEFT JOIN reagent_counts r ON r.experiment_id = e.experiment_id""",
    ),
    (
        frozenset({"experiments", "scientists"}),
        """Question: Show each scientist's share of completed experiments, using zero when they own none.
SQL:
SELECT s.scientist_id, s.username,
       COALESCE(
           COUNT(e.experiment_id) FILTER (WHERE e.status = 'completed')::numeric
           / NULLIF(COUNT(e.experiment_id), 0),
           0
       ) AS completion_ratio
FROM scientists s
LEFT JOIN experiments e ON e.owner_id = s.scientist_id
GROUP BY s.scientist_id, s.username""",
    ),
)


# ---------------------------------------------------------------------------
# Node: extract_schema
# ---------------------------------------------------------------------------

async def extract_schema(state: GraphState) -> dict[str, Any]:
    """Calls the load_schema MCP tool via mcp2cli."""
    global _SCHEMA_CACHE_TIME

    if _SCHEMA_CACHE and time.monotonic() - _SCHEMA_CACHE_TIME < _SCHEMA_CACHE_TTL:
        logger.info("[extract_schema] Using cached schema.")
        return dict(_SCHEMA_CACHE)

    logger.info("[extract_schema] Loading schema via mcp2cli.")
    for attempt in range(2):
        try:
            payload = await _mcp2cli_async("load_schema")
            if payload.get("status") == "error":
                error = str(payload.get("error", ""))
                if attempt == 0 and _is_transient_db_error(error):
                    logger.warning("[extract_schema] Retrying transient DB error.")
                    continue
                logger.error("[extract_schema] %s", error)
                return {"schema_ddl": "", "sqlglot_schema": {}, "error": error}
            update = {
                "schema_ddl": payload["ddl"],
                "sqlglot_schema": payload["sqlglot_schema"],
                "error": None,
            }
            _SCHEMA_CACHE.clear()
            _SCHEMA_CACHE.update(update)
            _SCHEMA_CACHE_TIME = time.monotonic()
            return update
        except Exception as exc:
            error = str(exc)
            if attempt == 0 and _is_transient_db_error(error):
                logger.warning("[extract_schema] Retrying transient DB error.")
                continue
            logger.error("[extract_schema] %s", exc)
            return {"schema_ddl": "", "sqlglot_schema": {}, "error": error}
    return {"schema_ddl": "", "sqlglot_schema": {}, "error": "DB reconnect failed"}


def _is_transient_db_error(error: str) -> bool:
    """Return whether an error is a transient PostgreSQL disconnect."""
    text = error.lower()
    return (
        "connection already closed" in text
        or "operationalerror" in text
        or "server closed the connection" in text
        or "connection reset" in text
    )


async def refuse_write_request(state: GraphState) -> dict[str, Any]:
    """Return a friendly refusal without calling the LLM."""
    return {
        "error": WRITE_REFUSAL,
        "execution_result": {
            "status": "error",
            "error_message": WRITE_REFUSAL,
        },
    }


# ---------------------------------------------------------------------------
# Node: generate_sql
# ---------------------------------------------------------------------------

async def generate_sql(state: GraphState) -> dict[str, Any]:
    """LLM generates the first SQL attempt from the user question."""
    logger.info("[generate_sql] question=%s", state.get("message"))
    schema_ddl, json_hints, glossary, examples, tables, settings = (
        _retrieval_context(state)
    )
    llm = get_llm(max_tokens=settings.max_tokens)

    hard_guidance = ""
    if settings.tier == "hard":
        available_tables = set(tables)
        hard_examples = [
            example
            for required_tables, example in _HARD_SQL_EXAMPLES
            if required_tables.issubset(available_tables)
        ]
        hard_guidance = f"""## Hard-query guidance
Return only the requested columns and preserve the requested grouping grain.
Do not add helper IDs, dates, dimensions, or aggregates unless asked.

## Hard-query examples
{chr(10).join(hard_examples)}

"""

    system = SystemMessage(content=f"""Write one read-only PostgreSQL SELECT.
Return only SQL—no markdown or explanation.
Use only listed tables and columns. Never DDL/DML.
    Select only columns requested by the question; do not add helper IDs or dates.
    For aggregates, group only at the requested entity grain.
Use clear aliases. Use DISTINCT only when the question asks for unique values.
For JSON/TEXT use col::jsonb->>'KEY'.

{hard_guidance}## Schema
{schema_ddl}
{json_hints}{glossary}{examples}""")
    _log_prompt("generate_sql", tables, system.content)

    human = HumanMessage(content=state["message"])
    response = await llm.ainvoke([system, human])
    prompt_tokens, completion_tokens = _token_counts(response)
    logger.info("[generate_sql] tokens — prompt=%s completion=%s",
                prompt_tokens, completion_tokens)
    raw = response.content if isinstance(response.content, str) else str(response.content)
    cleaned = _clean_sql(raw)
    logger.info("[generate_sql] -> %s", cleaned)

    return {
        "sql_query": cleaned,
        "iteration_count": 0,
        "validation_result": None,
        "execution_result": None,
        "result_columns": None,
        "final_sql_query": None,
        "retrieved_tables": tables,
        "complexity": settings.tier,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
    }


# ---------------------------------------------------------------------------
# Node: validate_sql
# ---------------------------------------------------------------------------

async def validate_sql(state: GraphState) -> dict[str, Any]:
    """Calls the validate_sql MCP tool via mcp2cli."""
    sql = state.get("sql_query", "")
    logger.info("[validate_sql] %s", sql)
    try:
        result = await _mcp2cli_async("validate_sql", {"sql_query": sql})
    except Exception as exc:
        result = {"status": "error", "errors": [str(exc)]}
    logger.info("[validate_sql] result=%s", result)
    return {"validation_result": result}


# ---------------------------------------------------------------------------
# Node: execute_sql
# ---------------------------------------------------------------------------

async def execute_sql(state: GraphState) -> dict[str, Any]:
    """Calls the execute_sql MCP tool via mcp2cli; marks final_sql_query on success."""
    sql = state.get("sql_query", "")
    logger.info("[execute_sql] %s", sql)
    try:
        result = await _mcp2cli_async("execute_sql", {"sql_query": sql})
    except Exception as exc:
        result = {"status": "error", "error_message": str(exc)}
    logger.info("[execute_sql] status=%s", result.get("status"))

    update: dict[str, Any] = {"execution_result": result}
    if result.get("status") == "success":
        update["final_sql_query"] = sql
        update["result_columns"] = result.get("columns", [])
    return update


# ---------------------------------------------------------------------------
# Node: correct_sql
# ---------------------------------------------------------------------------

async def correct_sql(state: GraphState) -> dict[str, Any]:
    """LLM corrects a failing SQL query using the error feedback."""
    iteration = state.get("iteration_count", 0) + 1
    logger.info("[correct_sql] attempt=%d", iteration)
    schema_ddl, json_hints, glossary, examples, tables, settings = (
        _retrieval_context(state)
    )
    llm = get_llm(max_tokens=settings.max_tokens)

    system = SystemMessage(content=f"""Correct the failed read-only PostgreSQL SELECT.
Fix execution errors first. Return only SQL—no markdown.
Use only listed tables/columns; never DDL/DML.
For JSON/TEXT use col::jsonb->>'KEY'.

## Schema
{schema_ddl}
{json_hints}{glossary}{examples}""")
    _log_prompt("correct_sql", tables, system.content)

    human = HumanMessage(content=(
        f"Original question: {state.get('message')}\n\n"
        f"Faulty SQL:\n{state.get('sql_query')}\n\n"
        f"Validation errors: {json.dumps(state.get('validation_result'))}\n\n"
        f"Execution error:   {json.dumps(state.get('execution_result'))}"
    ))

    response = await llm.ainvoke([system, human])
    prompt_tokens, completion_tokens = _token_counts(response)
    logger.info("[correct_sql] tokens — prompt=%s completion=%s",
                prompt_tokens, completion_tokens)
    raw = response.content if isinstance(response.content, str) else str(response.content)
    cleaned = _clean_sql(raw)
    logger.info("[correct_sql] -> %s", cleaned)

    return {
        "sql_query": cleaned,
        "iteration_count": iteration,
        "validation_result": None,
        "execution_result": None,
        "retrieved_tables": tables,
        "complexity": settings.tier,
        "prompt_tokens": state.get("prompt_tokens", 0) + prompt_tokens,
        "completion_tokens": state.get("completion_tokens", 0) + completion_tokens,
    }
