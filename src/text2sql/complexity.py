"""Classify question complexity for adaptive retrieval and token limits."""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class ComplexitySettings:
    """Retrieval and generation settings for one complexity tier."""

    tier: str
    top_k_tables: int
    max_tables: int
    expand_fk: bool
    max_tokens: int


def classify_question(question: str) -> str:
    """Return easy, medium, or hard from lightweight SQL-language heuristics."""
    text = question.lower()
    hard_markers = (
        "subquery",
        "not exists",
        "overall average",
        "exceeds",
        "at least",
        "highest",
        "lowest",
        "completion ratio",
        "ratio",
        "no experiments",
        "no projects",
        "cte",
        "union",
        "except",
        "intersect",
        "multi-hop",
    )
    join_count = len(re.findall(r"\bjoin\b", text))
    # Hard queries need more schema context and output room for multi-step SQL.
    if any(marker in text for marker in hard_markers) or join_count >= 2:
        return "hard"

    medium_markers = (
        "group by",
        "join",
        "with their",
        "and their",
        "names with",
        "each",
        "per ",
        "by project",
        "by experiment",
        "having",
    )
    # Medium queries usually need one-hop joins or grouping context.
    if any(marker in text for marker in medium_markers):
        return "medium"
    return "easy"


def complexity_settings(question: str) -> ComplexitySettings:
    """Return tier-specific retrieval and generation settings."""
    tier = classify_question(question)
    if tier == "hard":
        return ComplexitySettings("hard", 3, 4, True, 512)
    if tier == "medium":
        return ComplexitySettings("medium", 2, 3, True, 384)
    # Easy queries use only the best table and a small output budget.
    return ComplexitySettings("easy", 1, 1, False, 256)
