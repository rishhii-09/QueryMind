"""Tests for local retrieval helpers."""

from text2sql.retrieval.retriever import (
    _load_manual_links,
    expand_tables,
    reciprocal_rank_fusion,
)


def test_fk_expansion_pulls_linked_tables():

    """FK expansion includes tables linked to the initial table."""

    adjacency = {
        "experiments": {"projects", "scientists"},
        "projects": {"experiments"},
        "scientists": {"experiments"},
    }

    selected = expand_tables(["experiments"], adjacency, {}, max_tables=6)

    assert set(selected) == {"experiments", "projects", "scientists"}


def test_expansion_respects_cap():
    """Table expansion stops at the configured maximum."""
    adjacency = {"a": {"b", "c", "d"}}

    selected = expand_tables(["a"], adjacency, {}, max_tables=2)

    assert len(selected) == 2


def test_manual_link_expands_eln_table():
    """Manual links connect eln_writeup_anonymized to experiments."""
    manual_links = _load_manual_links()

    selected = expand_tables(
        ["eln_writeup_anonymized"],
        {},
        manual_links,
        max_tables=6,
    )

    assert "experiments" in selected


def test_rrf_merges_rankings():
    """RRF combines two rankings using reciprocal-rank scores."""
    rankings = [
        ["a", "b", "c"],
        ["b", "d", "a"],
    ]

    merged = reciprocal_rank_fusion(rankings)

    assert merged[:3] == ["b", "a", "d"]
