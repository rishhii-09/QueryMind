"""Tests for SQL safety checks and automatic row limiting."""

from text2sql.dialects.engine import check_safety


def check(sql: str, allowed_tables: set[str] | None = None):
    """Run the safety check with the test's PostgreSQL settings."""
    return check_safety(sql, "postgres", allowed_tables or set(), 500)


def test_valid_select_passes():
    safe_sql, error = check("SELECT * FROM users", {"users"})

    assert error is None
    assert safe_sql == "SELECT * FROM users LIMIT 500"


def test_cte_select_passes():
    safe_sql, error = check(
        "WITH active AS (SELECT * FROM users) SELECT * FROM active",
        {"users"},
    )

    assert error is None
    assert "LIMIT 500" in safe_sql


def test_drop_is_blocked():
    _, error = check("DROP TABLE users")

    assert error is not None


def test_multiple_statements_are_blocked():
    _, error = check("SELECT 1; DROP TABLE users")

    assert error is not None


def test_delete_in_cte_is_blocked():
    _, error = check(
        "WITH deleted AS (DELETE FROM users RETURNING *) SELECT * FROM deleted"
    )

    assert error is not None


def test_select_into_is_blocked():
    _, error = check("SELECT * INTO copied_users FROM users")

    assert error is not None


def test_pg_sleep_is_blocked():
    _, error = check("SELECT pg_sleep(1)")

    assert error is not None


def test_disallowed_table_is_blocked():
    _, error = check("SELECT * FROM users", {"orders"})

    assert error is not None


def test_missing_limit_is_added():
    safe_sql, error = check("SELECT 1")

    assert error is None
    assert safe_sql == "SELECT 1 LIMIT 500"
