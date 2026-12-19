"""
LLM factory — returns a LangChain chat model for the configured free-tier provider.

Supported providers (set LLM_PROVIDER env var):
  groq   → llama-3.1-8b-instant   (default)
  gemini → gemini-1.5-flash
"""
from __future__ import annotations

import logging
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel

from .config import (
    GEMINI_MODEL,
    GOOGLE_API_KEY,
    GROQ_API_KEY,
    GROQ_BASE_URL,
    GROQ_MAX_TOKENS,
    GROQ_MODEL,
    LANGFUSE_PUBLIC_KEY,
    LANGFUSE_SECRET_KEY,
    LLM_PROVIDER,
    OPENAI_API_KEY,
    OPENAI_BASE_URL,
    OPENAI_MODEL,
)

logger = logging.getLogger(__name__)


def _langfuse_callbacks() -> list[Any]:
    """Return a Langfuse callback only when both credentials are configured."""
    if not LANGFUSE_PUBLIC_KEY or not LANGFUSE_SECRET_KEY:
        return []
    try:
        from langfuse.langchain import CallbackHandler
    except ImportError as exc:
        raise ImportError(
            "Install langfuse: pip install langfuse"
        ) from exc
    return [CallbackHandler(public_key=LANGFUSE_PUBLIC_KEY)]


def get_llm(
    temperature: float = 0.0,
    max_tokens: int | None = None,
) -> BaseChatModel:
    """Return a configured LangChain chat model (zero cost for POC)."""
    callbacks = _langfuse_callbacks()
    callback_config = {"callbacks": callbacks} if callbacks else {}

    if LLM_PROVIDER == "openai":
        try:
            from langchain_openai import ChatOpenAI  # type: ignore
        except ImportError as exc:
            raise ImportError(
                "Install langchain-openai: pip install langchain-openai"
            ) from exc

        if not OPENAI_API_KEY:
            raise ValueError("Set OPENAI_API_KEY for the OpenAI provider.")
        logger.info("Using OpenAI model: %s", OPENAI_MODEL)
        return ChatOpenAI(
            model=OPENAI_MODEL,
            api_key=OPENAI_API_KEY,
            base_url=OPENAI_BASE_URL,
            temperature=temperature,
            **callback_config,
        )

    if LLM_PROVIDER == "gemini":
        try:
            from langchain_google_genai import ChatGoogleGenerativeAI  # type: ignore
        except ImportError as exc:
            raise ImportError(
                "Install langchain-google-genai: pip install langchain-google-genai"
            ) from exc

        if not GOOGLE_API_KEY:
            raise ValueError(
                "Set GOOGLE_API_KEY for the Gemini provider. "
                "Get a free key at https://aistudio.google.com"
            )
        logger.info("Using Gemini free-tier model: %s", GEMINI_MODEL)
        return ChatGoogleGenerativeAI(
            model=GEMINI_MODEL,
            google_api_key=GOOGLE_API_KEY,
            temperature=temperature,
            **callback_config,
        )

    # Default: Groq free tier
    try:
        from langchain_groq import ChatGroq  # type: ignore
    except ImportError as exc:
        raise ImportError(
            "Install langchain-groq: pip install langchain-groq"
        ) from exc

    if not GROQ_API_KEY:
        raise ValueError(
            "Set GROQ_API_KEY for the Groq provider. "
            "Get a free key at https://console.groq.com"
        )
    logger.info("Using Groq free-tier model: %s", GROQ_MODEL)
    # The Groq SDK adds /openai/v1 to the base URL, so pass its root.
    groq_base_url = GROQ_BASE_URL.removesuffix("/openai/v1")
    reasoning = (
        {"reasoning_effort": "none"}
        if GROQ_MODEL == "qwen/qwen3.8-27b"
        else {}
    )
    return ChatGroq(
        model=GROQ_MODEL,
        api_key=GROQ_API_KEY,
        base_url=groq_base_url,
        temperature=temperature,
        max_tokens=max_tokens or GROQ_MAX_TOKENS,
        **reasoning,
        **callback_config,
    )
