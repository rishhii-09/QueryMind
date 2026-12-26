

# QueryMind: Hybrid Text-to-SQL with Evals Harness


QueryMind is an AI-powered Text-to-SQL system that allows users to query PostgreSQL databases using natural language instead of writing SQL manually. It uses a LangGraph-based workflow and Hybrid RAG (BM25 + Vector Search + RRF) to retrieve relevant database schema and relationships, generate SQL queries, and validate them before execution. Built with FastAPI and Next.js, QueryMind focuses on safe SQL execution, query accuracy, and measurable evaluation.

[![Python](https://img.shields.io/badge/Python-3.10+-blue.svg)](https://www.python.org/)
[![Next.js](https://img.shields.io/badge/Next.js-15+-black.svg)](https://nextjs.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688.svg)](https://fastapi.tiangolo.com/)
[![PostgreSQL](https://img.shields.io/badge/Neon-PostgreSQL-336791.svg)](https://neon.tech/)
[![LangGraph](https://img.shields.io/badge/Orchestration-LangGraph-1C3C3C.svg)]()



## Demo

https://github.com/user-attachments/assets/5ff587b9-967d-4caa-99ab-2c24b6e397d0


## Problem & Solution

Non-technical staff should be able to query company data without learning SQL.
LLMs can generate useful SQL, but they can also produce unsafe or incorrect
queries.

QueryMind adds deterministic routing, bounded correction, read-only safety,
retrieval, and result-set evaluation. It answers questions with SQL and
execution evidence instead of relying on generated SQL text alone.

## Key Features

- Deterministic LangGraph workflow with bounded self-correction.
- Hybrid retrieval using BM25, local FastEmbed vectors, reciprocal rank
  fusion (`k=60`), direct FK expansion, glossary hints, and few-shot examples.
- Defense-in-depth read-only safety: AST checks, blocked columns, a read-only
  transaction, statement timeout, row limit, and a read-only PostgreSQL role.
- 30-question evaluation harness (10 per difficulty) that compares result sets,
  not SQL text.
- Langfuse callback tracing when both keys exist, plus sanitized JSON logs.
- Write-intent refusal and sensitive-column guardrails before or during
  execution.
- FastMCP server exposing `load_schema`, `validate_sql`, and `execute_sql`.
### Hybrid Retrieval

![Hybrid Retrieval](docs/hybrid-retrieval.png)

## Evaluation Results

Stratified **30-question gold-SQL benchmark** (`evals/questions_30.json` — 10 Easy, 10 Medium, 10 Hard) evaluated with `openai/gpt-oss-120b`, comparing **Retrieval OFF** (full schema) vs. **Retrieval ON** (Hybrid RAG + schema-aware prompting):

| Metric | Retrieval OFF | Retrieval ON | Delta (ON − OFF) |
|---|---:|---:|---:|
| Execution accuracy (overall) | 20/30 (66.7%) | **26/30 (86.7%)** | **+20.0 pp** |
| Execution accuracy (easy) | 8/10 (80.0%) | **10/10 (100.0%)** | **+20.0 pp** |
| Execution accuracy (medium) | 8/10 (80.0%) | **9/10 (90.0%)** | **+10.0 pp** |
| Execution accuracy (hard) | 4/10 (40.0%) | **7/10 (70.0%)** | **+30.0 pp** |
| Valid-SQL rate | 30/30 (100.0%) | **29/30 (96.7%)** | **-3.3 pp** |
| Average attempts | 1.10 | 1.17 | +0.07 |
| Average latency | 28.37s | **21.93s** | **-6.44s (-22.7%)** |
| Latency p50 (median) | 28.60s | **21.67s** | **-6.93s (-24.2%)** |
| Latency p95 | 40.83s | **39.12s** | **-1.71s (-4.2%)** |
| Avg prompt tokens | 2,556.50 | **717.43** | **-1,839.07 (-71.9%)** |
| Avg completion tokens | 200.73 | 219.30 | +18.57 |

### Key Takeaways & Iteration (`v1` → `v2`)
- **Higher accuracy, 96.7% valid SQL, 71.9% fewer prompt tokens:** On the 30-question benchmark, **Retrieval ON** reached **86.7% overall accuracy** (**100% Easy, 90% Medium, 70% Hard**) with **29/30 (96.7%) valid SQL**, outperforming the full-schema baseline by **+20.0 pp** (**+30.0 pp on Hard queries**) while cutting **average prompt tokens by 71.9%** (`2,556.50` → `717.43`) and **median (p50) latency by 24.2%** (`28.60s` → `21.67s`).
- **Error-analysis driven fixes (`v1` → `v2`):**
  - On the initial 30-question run (`v1`), Retrieval ON scored **23/30 (76.7%)** vs. **21/30 (70.0%)** OFF due to dropped foreign-key tables and extra projected columns.
  - Implementing **relevance-aware 1-hop FK expansion** (`retriever.py`), **tighter column/grouping-grain constraints** (`nodes.py`), and **validation-error logging** (`run_eval.py`) lifted Retrieval ON from **76.7% → 86.7%** with zero gold-SQL edits.
- **Safety & verification:** **29/30** generated queries passed SQL validation, and all 20 automated unit tests passed.

- In this run, Retrieval ON had **6.44s lower average latency** and **6.93s lower p50 latency** than OFF. Latency can vary between runs.

## Architecture

```mermaid
flowchart LR
    U[User] --> UI[Next.js dashboard]
    UI --> API[FastAPI /api/query]
    API --> LG[LangGraph run_pipeline]
    LG -->|load schema / validate / execute| MCP[FastMCP server]
    MCP --> EX[SQLExecutor safety layers]
    EX --> DB[(Neon PostgreSQL)]

    LG --> RET[Hybrid retrieval]
    RET -->|schema + glossary + examples| GEN[generate_sql]
    GEN --> LG

    LLM[Groq / OpenAI / Gemini] --> LF[Langfuse tracing]
    LG -->|structured request log| LOG[JSON logs]
```
![System Architecture](docs/system-architecture.png)
![LangGraph Workflow](docs/langgraph-workflow.png)
1. The dashboard sends a question and the Hybrid RAG toggle to FastAPI.
2. `run_pipeline()` initializes the LangGraph state.
3. `extract_schema` calls the MCP `load_schema` tool and keeps the full
   validation schema.
4. Write-intent requests stop before SQL generation.
5. Retrieval selects compact table documents, glossary hints, and examples.
6. `generate_sql` asks the configured LLM for one read-only SELECT.
7. Medium/hard questions pass through SQLGlot validation; easy questions go
   directly to the executor.
8. `execute_sql` applies safety checks, read-only settings, timeout, and row
   limit before returning rows.
9. The pipeline logs latency, attempts, SQL, tables, and token counts.

## Safety Model

![Safety Layers](docs/safety-layers.png)
| Layer | Protects against |
|---|---|
| AST SELECT-only, single statement, table allow-list, blocked columns | DDL/DML, stacked statements, unapproved tables, sensitive columns |
| Read-only transaction, statement timeout, row limit | Accidental writes, long-running queries, oversized result sets |
| Read-only PostgreSQL role from `scripts/create_readonly_role.sql` | Writes even if application-level checks are bypassed |
| Write-intent refusal before the LLM | Create, insert, update, delete, drop, alter, and truncate requests |

The executor preserves the existing SQLGlot safety checks and adds blocked
column checks before opening a database connection.

## Safety Testing

Run `pytest -q` to exercise the SQL safety and guardrail unit tests. These tests
are not a substitute for an end-to-end security assessment.


## Tech Stack

| Area | Stack |
|---|---|
| Orchestration | LangGraph, Python async nodes |
| LLM | Groq, OpenAI-compatible client, Google Gemini adapter |
| Retrieval | rank-bm25, FastEmbed, NumPy, RRF, YAML/JSON resources |
| Backend | FastAPI, Uvicorn, Pydantic |
| Frontend | Next.js App Router, TypeScript, Tailwind CSS, Recharts, lucide-react |
| Database | Neon PostgreSQL, psycopg2 |
| Observability | Langfuse callbacks, structured JSON logs |
| Testing | pytest |

## Design Decisions & Limitations

- The graph is deterministic. It routes schema extraction, generation,
  validation, execution, and correction without giving the LLM control over
  workflow edges.
- Retrieval is in-memory for this scale. It caches the embedding model,
  document corpus, and BM25 index. A managed vector database would be more
  suitable for larger schemas or frequent document updates.
- The current code uses `mcp2cli` subprocess calls. This keeps MCP tool schemas
  out of the LLM context and keeps the graph simple, but it adds subprocess
  overhead compared with a persistent native MCP client.
- Ambiguous questions can map to the wrong table or join.
- Result-set evaluation ignores aliases and row order unless the gold SQL has
  `ORDER BY`. Duplicate-row differences remain visible.
- MCP authentication, Docker packaging, deployment automation, and CI are not
  implemented yet.

## Quick Start

1. Install Python dependencies:

   ```bash
   python -m pip install -e .
   ```

2. Copy `.env.example` to `.env`. Set `DB_DIALECT=postgresql`, a Groq key and
   model, and `USE_RETRIEVAL=true` or `false`.

3. As a database administrator, update the password placeholder in
   `scripts/create_readonly_role.sql`, apply it, and set `DB_URI` to that
   read-only role. Do not use an admin database URI for the app.

4. Seed the demo schema and data:

   ```bash
   psql "<DB_URI>" -f seed_data.sql
   ```

![MCP Architecture](docs/mcp-architecture.png)
5. Start the MCP server:

   ```bash
   python -m text2sql.mcp_server
   ```

6. Start the FastAPI backend:

   ```bash
   uvicorn api:app --app-dir src --host 0.0.0.0 --port 8000
   ```

7. Start the frontend:

   ```bash
   cd frontend
   npm install
   npm run dev
   ```

Open `http://localhost:3000`. The MCP endpoint is
`http://localhost:3001/mcp`.

### Sample Test Prompts

- "How many experiments are there?"
- "List all experiment names."
- "What is the average assay result by assay name?"
- "Show experiment names with their project names."
- "Which projects have no experiments?"
- "Which experiment has the highest average assay result?"

## Evaluation & Testing

Run the balanced 30-question benchmark (10 per difficulty) from the project root.

```powershell
$env:GROQ_MODEL="openai/gpt-oss-120b"
$env:EVAL_DELAY_SECONDS="3"
$env:USE_RETRIEVAL="false"
python evals\run_eval.py --questions evals\questions_30.json --per-difficulty 10 --out evals\results\off_30q_v2.json

$env:USE_RETRIEVAL="true"
python evals\run_eval.py --questions evals\questions_30.json --per-difficulty 10 --out evals\results\on_30q_v2.json
```

Results are written to the specified files in `evals/results/`.

Run unit tests:

```bash
pytest -q
```

## Project Structure

```text
src/text2sql/
├── graph.py                     # LangGraph workflow and run_pipeline()
├── nodes.py                     # schema, generation, validation, execution nodes
├── config.py                    # environment settings
├── llm_factory.py               # Groq/OpenAI/Gemini model setup
├── mcp_server.py                # FastMCP tools
├── observability.py             # sanitized JSON request logs
├── complexity.py                # question-tier settings
├── dialects/
│   ├── engine.py                # SQLGlot safety and SQLExecutor
│   └── postgres.py              # PostgreSQL connection handling
└── retrieval/
    ├── retriever.py             # BM25 + vector + RRF retrieval
    ├── schema_docs.py           # compact table documents and FK map
    ├── links.yaml               # manual table links
    ├── glossary.yaml            # business-term hints
    └── examples.json            # few-shot SQL examples

src/api.py                       # FastAPI health/query endpoints
frontend/                        # Next.js dashboard
evals/
├── questions_30.json            # 30 questions: 10 per difficulty
└── run_eval.py                  # result-set benchmark runner
tests/                           # pytest unit tests
scripts/create_readonly_role.sql # read-only PostgreSQL role
```
### Hybrid RAG (Toggle ON)
Demonstrates schema filtering and foreign-key expansion retrieving only the most relevant tables before SQL generation.

![Hybrid RAG Toggle ON](docs/hybrid-rag-Toggle-on.png)

### Safety Guardrail Refusal
Demonstrates the pre-LLM guardrail blocking write/destructive intent before any SQL reaches the database.

![Safety Refusal](docs/safety-refusal.png)


## Roadmap

- Docker Compose for MCP, API, frontend, and database setup.
- Production deployment and environment-specific configuration.
- CI for tests, frontend build, and evaluation smoke checks.
- MCP authentication and authorization.


### What I added

- AST, blocked-column, read-only transaction, timeout, and row-limit safety.
- Hybrid BM25/vector retrieval with RRF, FK expansion, glossary, and examples.
- A 30-question result-set evaluation harness with 10 questions per difficulty.
- Langfuse tracing and sanitized structured logs.
- Write-intent and sensitive-column guardrails.
- A Next.js QueryMind dashboard with history and observability panels.
