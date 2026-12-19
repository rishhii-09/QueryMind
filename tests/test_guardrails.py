"""Tests for request and sensitive-column guardrails."""
from text2sql.dialects.engine import check_blocked_columns
from text2sql.nodes import is_write_request


def test_delete_request_is_detected():
    """Delete intent is refused."""
    assert is_write_request("Delete all experiments from 2024")


def test_drop_request_is_detected():
    """DDL drop intent is refused."""
    assert is_write_request("Drop the assays table")


def test_created_date_question_is_safe():
    """Column-name words do not trigger write refusal."""
    assert not is_write_request("Show experiments ordered by created_date")


def test_explicit_blocked_column_is_rejected():
    """An explicit sensitive column is rejected."""
    error = check_blocked_columns(
        "SELECT username FROM scientists",
        "postgres",
        {"scientists.username"},
    )

    assert error == "Blocked column 'scientists.username' is not allowed."


def test_wildcard_blocked_table_is_rejected():
    """A wildcard on a table with a blocked column is rejected."""
    error = check_blocked_columns(
        "SELECT * FROM scientists",
        "postgres",
        {"scientists.username"},
    )

    assert error == "Blocked column 'scientists.username' is not allowed."
