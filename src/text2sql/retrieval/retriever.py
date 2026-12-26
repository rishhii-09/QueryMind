"""Hybrid BM25 and local-vector retrieval for SQL prompts."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import yaml

from ..config import MAX_TABLES, TOP_K_EXAMPLES, TOP_K_TABLES
from .schema_docs import build_manual_adjacency, build_schema_docs

DATA_DIR = Path(__file__).parent
RRF_K = 60


@dataclass
class RetrievalResult:
    """Prompt-ready retrieval output."""

    schema_ddl: str
    glossary_block: str
    examples_block: str
    retrieved_tables: list[str]


@dataclass
class _Document:
    """A searchable retrieval document."""

    id: str
    kind: str
    text: str
    name: str
    sql: str | None = None


def reciprocal_rank_fusion(
    rankings: list[list[str]],
    k: int = RRF_K,
) -> list[str]:
    """Merge rankings by reciprocal rank score."""
    # k=60 keeps lower-ranked matches from dominating the combined score.
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return sorted(scores, key=scores.get, reverse=True)


def expand_tables(
    top_tables: list[str],
    adjacency: dict[str, set[str]],
    manual_links: dict[str, set[str]],
    max_tables: int,
    expand_fk: bool = True,
    ranked_tables: list[str] | None = None,
) -> list[str]:
    """Expand selected tables with FK/manual links and enforce a cap."""
    selected = list(top_tables)
    if expand_fk:
        neighbors: set[str] = set()
        for table in top_tables:
            neighbors.update(adjacency.get(table, set()))
            neighbors.update(manual_links.get(table, set()))

        neighbors.difference_update(selected)
        ranked_neighbors = [
            table for table in ranked_tables or [] if table in neighbors
        ]
        selected.extend(ranked_neighbors)
        selected.extend(sorted(neighbors.difference(ranked_neighbors)))

    unique: list[str] = []
    for table in selected:
        if table not in unique:
            unique.append(table)
    # A hard cap keeps the prompt small even when a table has many direct links.
    return unique[:max_tables]


@lru_cache(maxsize=1)
def _load_glossary() -> list[dict[str, str]]:
    """Load glossary entries once."""
    data = yaml.safe_load((DATA_DIR / "glossary.yaml").read_text(encoding="utf-8"))
    return data.get("terms", [])


@lru_cache(maxsize=1)
def _load_examples() -> list[dict[str, str]]:
    """Load few-shot examples once."""
    return json.loads((DATA_DIR / "examples.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _load_manual_links() -> dict[str, set[str]]:
    """Load manual table links once."""
    data = yaml.safe_load((DATA_DIR / "links.yaml").read_text(encoding="utf-8"))
    return build_manual_adjacency(data.get("links", []))


@lru_cache(maxsize=1)
def _embedding_model() -> Any:
    """Load the local embedding model once."""
    from fastembed import TextEmbedding

    return TextEmbedding(model_name="sentence-transformers/all-MiniLM-L6-v2")


@lru_cache(maxsize=8)
def _embed_documents(documents: tuple[str, ...]) -> np.ndarray:
    """Embed and cache a document corpus."""
    vectors = list(_embedding_model().embed(documents))
    return np.asarray(vectors, dtype=float)


def _tokenize(text: str) -> list[str]:
    """Tokenize text for BM25."""
    return re.findall(r"[a-z0-9_]+", text.lower())


def _bm25_rank(query: str, documents: list[_Document]) -> list[str]:
    """Rank documents with BM25."""
    corpus = tuple(tuple(_tokenize(document.text)) for document in documents)
    scores = _bm25_index(corpus).get_scores(_tokenize(query))
    return [documents[index].id for index in np.argsort(scores)[::-1]]


@lru_cache(maxsize=8)
def _bm25_index(corpus: tuple[tuple[str, ...], ...]) -> Any:
    """Build and cache a BM25 index for a document corpus."""
    from rank_bm25 import BM25Okapi

    return BM25Okapi(corpus)


def _vector_rank(query: str, documents: list[_Document]) -> list[str]:
    """Rank documents with local embeddings."""
    texts = tuple(document.text for document in documents)
    vectors = _embed_documents(texts)
    query_vector = np.asarray(next(_embedding_model().embed([query])))
    scores = vectors @ query_vector
    return [documents[index].id for index in np.argsort(scores)[::-1]]


@lru_cache(maxsize=8)
def _documents(ddl: str) -> tuple[list[_Document], dict[str, str], dict[str, set[str]]]:
    """Build all searchable documents from schema and static resources."""
    table_docs, adjacency = build_schema_docs(ddl)
    documents = [
        _Document(
            id=f"table:{table}",
            kind="table",
            text=doc,
            name=table,
        )
        for table, doc in table_docs.items()
    ]
    for item in _load_glossary():
        documents.append(
            _Document(
                id=f"glossary:{item['term']}",
                kind="glossary",
                text=f"{item['term']}: {item['hint']}",
                name=item["term"],
            )
        )
    for index, item in enumerate(_load_examples()):
        documents.append(
            _Document(
                id=f"example:{index}",
                kind="example",
                text=f"{item['question']} {item['sql']}",
                name=item["question"],
                sql=item["sql"],
            )
        )
    return documents, table_docs, adjacency


def warm_retriever() -> None:
    """Warm the local embedding model and static retrieval resources."""
    _embedding_model()
    _load_glossary()
    _load_examples()
    _load_manual_links()


def _by_id(documents: list[_Document]) -> dict[str, _Document]:
    """Index documents by ID."""
    return {document.id: document for document in documents}


def _format_glossary(documents: Iterable[_Document]) -> str:
    """Format glossary documents for a prompt."""
    lines = [
        f"- {document.name}: {document.text.split(': ', 1)[1]}"
        for document in documents
    ]
    return "\n".join(lines)


def _format_examples(documents: Iterable[_Document]) -> str:
    """Format SQL examples for a prompt."""
    lines: list[str] = []
    for document in documents:
        lines.extend(["Question: " + document.name, "SQL:\n" + (document.sql or ""), ""])
    return "\n".join(lines).strip()


def retrieve(
    question: str,
    ddl: str,
    top_k_tables: int = TOP_K_TABLES,
    max_tables: int = MAX_TABLES,
    top_k_examples: int = TOP_K_EXAMPLES,
    expand_fk: bool = True,
) -> RetrievalResult:
    """Retrieve relevant schema, glossary hints, and SQL examples."""
    documents, table_docs, adjacency = _documents(ddl)
    # BM25 catches exact terms while vectors catch semantic wording.
    bm25 = _bm25_rank(question, documents)
    vector = _vector_rank(question, documents)
    # RRF combines both rankings without requiring comparable score scales.
    merged = reciprocal_rank_fusion([bm25, vector])
    indexed = _by_id(documents)

    table_ids = [item for item in merged if indexed[item].kind == "table"]
    ranked_tables = [indexed[item].name for item in table_ids]
    top_tables = ranked_tables[:top_k_tables]
    selected = expand_tables(
        top_tables,
        adjacency,
        _load_manual_links(),
        max_tables,
        expand_fk,
        ranked_tables,
    )

    glossary_ids = [item for item in merged if indexed[item].kind == "glossary"][:5]
    example_ids = [item for item in merged if indexed[item].kind == "example"][:top_k_examples]

    return RetrievalResult(
        schema_ddl="\n\n".join(table_docs[table] for table in selected),
        glossary_block=_format_glossary(indexed[item] for item in glossary_ids),
        examples_block=_format_examples(indexed[item] for item in example_ids),
        retrieved_tables=selected,
    )
