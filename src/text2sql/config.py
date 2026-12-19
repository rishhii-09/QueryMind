"""
Configuration loaded from environment variables.

Free-tier model options (set LLM_PROVIDER env var):
  groq    → llama-3.1-8b-instant  (default, no credit card needed)
  gemini  → gemini-1.5-flash       (Google AI Studio free tier)
"""

import os
from pathlib import Path

from dotenv import load_dotenv

# Load .env from the project root before reading environment variables.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")

# ── Database ──────────────────────────────────────────────────────────────────
DB_URI: str = os.getenv("DB_URI") or os.getenv("DB_URL", "")
DB_DIALECT: str = os.getenv("DB_DIALECT", "sqlite")
MAX_ROWS: int = int(os.getenv("MAX_ROWS", "500"))
STATEMENT_TIMEOUT_SECONDS: int = int(os.getenv("STATEMENT_TIMEOUT_SECONDS", "10"))
ALLOWED_TABLES: set[str] = {
    table.strip().lower()
    for table in os.getenv("ALLOWED_TABLES", "").split(",")
    if table.strip()
}
BLOCKED_COLUMNS: set[str] = {
    column.strip().lower()
    for column in os.getenv("BLOCKED_COLUMNS", "").split(",")
    if column.strip()
}

# ── LLM ───────────────────────────────────────────────────────────────────────
LLM_PROVIDER: str = os.getenv("LLM_PROVIDER", "groq").lower()

# OpenAI-compatible LLM
OPENAI_API_KEY: str = (
    os.getenv("OPENAI_API_KEY")
    or os.getenv("OPENAI_KEY")
    or os.getenv("OpenAI-API-KEY")
    or ""
)
OPENAI_MODEL: str = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
OPENAI_BASE_URL: str | None = os.getenv("OPENAI_BASE_URL") or os.getenv("BASE_URL")

# Groq (free tier) — https://console.groq.com
GROQ_API_KEY: str = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL: str = os.getenv("GROQ_MODEL", "qwen/qwen3.8-27b")
GROQ_BASE_URL: str = os.getenv(
    "GROQ_BASE_URL",
    "https://api.groq.com/openai/v1",
)
GROQ_MAX_TOKENS: int = int(os.getenv("GROQ_MAX_TOKENS", "512"))

# Langfuse tracing (both keys are required to enable tracing)
LANGFUSE_PUBLIC_KEY: str = os.getenv("LANGFUSE_PUBLIC_KEY", "")
LANGFUSE_SECRET_KEY: str = os.getenv("LANGFUSE_SECRET_KEY", "")

# Google Gemini (free tier via AI Studio) — https://aistudio.google.com
GOOGLE_API_KEY: str = os.getenv("GOOGLE_API_KEY", "")
GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

# ── MCP ───────────────────────────────────────────────────────────────────────
# Path to the MCP server entry point; used by the MultiServerMCPClient.
MCP_SERVER_SCRIPT: str = os.path.join(os.path.dirname(__file__), "mcp_server.py")
MCP_SERVER_URL: str = os.environ.get("MCP_SERVER_URL", "http://localhost:3001/mcp")

# ── Loop guard ────────────────────────────────────────────────────────────────
MAX_CORRECTIONS: int = int(os.getenv("MAX_CORRECTIONS", "3"))

# Keep the existing setting name for callers that still import it.
MAX_CORRECTION_ITERATIONS: int = MAX_CORRECTIONS

# Retrieval limits are env-overridable so evaluation runs can compare settings.
# Keep simple queries narrow; direct FK links add only necessary join context.
TOP_K_TABLES: int = int(os.getenv("TOP_K_TABLES", "2"))
MAX_TABLES: int = int(os.getenv("MAX_TABLES", "4"))
TOP_K_EXAMPLES: int = int(os.getenv("TOP_K_EXAMPLES", "2"))

# Explicitly recognize common truthy values so .env settings are predictable.
# The toggle controls whether prompts use retrieved context or the full schema.
USE_RETRIEVAL: bool = os.getenv("USE_RETRIEVAL", "false").lower() in {
    "1",
    "true",
    "yes",
    "on",
}

JSON_COLUMN_HINTS: dict = {
    "eln_writeup_api_extract": {
        "summary_data": {
            # ── Who did what ──────────────────────────────────────────────
            "ISID": "User/login ID of the experiment owner (e.g. 'r.shetty')",
            "COMPLETED_ISID": "User ID of the person who marked the experiment complete",
            "COUNTERSIGNER": "User ID of the person who countersigned the experiment (e.g. 'h.lin')",
            # ── Experiment identity ───────────────────────────────────────
            "EXPERIMENT_ID": "Numeric experiment identifier stored as text (e.g. '138844')",
            "EXPERIMENT_NAME": "Human-readable experiment name / title",
            "PROTOCOL": "Protocol type used (e.g. 'ChemELN')",
            "PROTOCOL_ID": "Numeric protocol identifier stored as text (e.g. '81')",
            # ── Notebook location ─────────────────────────────────────────
            "BOOK": "Lab notebook book number (e.g. '6')",
            "PAGE": "Page number within the lab notebook (e.g. '15')",
            # ── Dates (format DD/MM/YYYY) ─────────────────────────────────
            "CREATED_DATE": "Date the experiment record was created stored as DD/MM/YYYY text. Parse with TO_DATE(summary_data::json->>'CREATED_DATE', 'DD/MM/YYYY')",
            "MODIFIED_DATE": "Date last modified. Stored as DD/MM/YYYY text. Parse with TO_DATE(summary_data::jsonb->>'MODIFIED_DATE', 'DD/MM/YYYY')",
            "COMPLETED_DATE": "Date completed. Stored as DD/MM/YYYY text. Parse with TO_DATE(summary_data::jsonb->>'COMPLETED_DATE', 'DD/MM/YYYY')",
            "COUNTERSIGNED_DATE": "Date countersigned. Stored as DD/MM/YYYY text. Parse with TO_DATE(summary_data::jsonb->>'COUNTERSIGNED_DATE', 'DD/MM/YYYY')",
            # ── Status flags ──────────────────────────────────────────────
            "STATUS": "Workflow status code as text — '0' means completed",
            "CURRENT_VERSION": "Record version number as text (e.g. '1')",
            "PDF_COMPLETE": "'Y' if the PDF has been generated, 'N' otherwise",
        }
    }
}
