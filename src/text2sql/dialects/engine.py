"""SQL validation and execution through a configured database dialect."""

import logging
from typing import Any

import psycopg2
from sqlglot import exp, parse
from sqlglot.optimizer import optimize as sqlglot_optimize
from sqlglot.schema import MappingSchema

from ..config import (
    ALLOWED_TABLES,
    BLOCKED_COLUMNS,
    MAX_ROWS,
    STATEMENT_TIMEOUT_SECONDS,
)
from .dialect import DatabaseDialect

logger = logging.getLogger(__name__)

BLOCKED_FUNCTIONS = {
    "pg_sleep",
    "pg_read_file",
    "pg_ls_dir",
    "lo_import",
    "lo_export",
    "dblink",
}
BLOCKED_EXPRESSIONS = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Drop,
    exp.Create,
    exp.Alter,
    exp.Command,
    exp.Into,
)


def check_safety(
    sql: str,
    sqlglot_dialect: str,
    allowed_tables: set[str],
    max_rows: int,
) -> tuple[str | None, str | None]:
    """Checks SQL safety and adds a result-row limit."""
    try:
        statements = parse(sql, read=sqlglot_dialect)
    except Exception as exc:
        return None, f"SQL parse error: {exc}"

    if len(statements) != 1 or statements[0] is None:
        return None, "SQL must contain exactly one statement."

    expression = statements[0]
    if not isinstance(expression, (exp.Select, exp.Union)):
        return None, "Only SELECT or UNION statements are allowed."

    for node in expression.walk():
        if isinstance(node, BLOCKED_EXPRESSIONS):
            return None, f"Unsafe SQL expression: {type(node).__name__}."
        if isinstance(node, exp.Func) and node.name.lower() in BLOCKED_FUNCTIONS:
            return None, f"Unsafe SQL function: {node.name}."

    cte_names = {
        cte.alias_or_name.lower()
        for cte in expression.find_all(exp.CTE)
        if cte.alias_or_name
    }
    allowed = {table.strip().lower() for table in allowed_tables if table.strip()}
    if allowed:
        for table in expression.find_all(exp.Table):
            table_name = table.name.lower()
            table_sql = table.sql(dialect=sqlglot_dialect).lower()
            if table_name in cte_names:
                continue
            if table_name not in allowed and table_sql not in allowed:
                return None, f"Table '{table.name}' is not allowed."

    if expression.args.get("limit") is None:
        expression = expression.limit(max_rows)

    return expression.sql(dialect=sqlglot_dialect), None


def check_blocked_columns(
    sql: str,
    sqlglot_dialect: str,
    blocked_columns: set[str],
) -> str | None:
    """Reject SQL that selects a configured sensitive column."""
    try:
        expression = parse(sql, read=sqlglot_dialect)[0]
    except Exception as exc:
        return f"SQL parse error: {exc}"

    blocked = {column.strip().lower() for column in blocked_columns if column.strip()}
    aliases: dict[str, str] = {}
    table_names: set[str] = set()
    for table in expression.find_all(exp.Table):
        table_name = table.name.lower()
        table_names.add(table_name)
        aliases[table_name] = table_name
        aliases[table.alias_or_name.lower()] = table_name

    for column in expression.find_all(exp.Column):
        column_name = column.name.lower()
        qualifier = column.table.lower()
        names = [aliases.get(qualifier)] if qualifier else table_names
        for table_name in names:
            if table_name and f"{table_name}.{column_name}" in blocked:
                return f"Blocked column '{table_name}.{column_name}' is not allowed."

    for star in expression.find_all(exp.Star):
        parent = star.parent
        if isinstance(parent, exp.Column):
            table_name = aliases.get(parent.table.lower())
            names = [table_name] if table_name else []
        elif isinstance(parent, exp.Select):
            names = table_names
        else:
            continue
        for table_name in names:
            blocked_for_table = sorted(
                item for item in blocked if item.startswith(f"{table_name}.")
            )
            if blocked_for_table:
                return f"Blocked column '{blocked_for_table[0]}' is not allowed."
    return None


class SQLValidator:
    """Validates SQL using SQLGlot."""

    def validate(
        self,
        sql_query: str,
        dialect: DatabaseDialect,
        sqlglot_schema_dict: dict[str, dict[str, str]],
    ) -> dict[str, Any]:
        """Validates the syntax and semantics of the SQL query."""
        logger.info("--- Starting SQL Validation ---")
        logger.info(f"Query to validate: {sql_query}")
        try:
            sqlglot_dialect = dialect.get_sqlglot_dialect()
            logger.info(f"Using SQLGlot dialect: {sqlglot_dialect}")

            safe_sql, safety_error = check_safety(
                sql_query, sqlglot_dialect, ALLOWED_TABLES, MAX_ROWS
            )
            if safety_error:
                return {"status": "error", "errors": [safety_error]}

            expression = parse(safe_sql, read=sqlglot_dialect)[0]

            logger.info("Building SQLGlot schema object...")
            schema_obj = MappingSchema(sqlglot_schema_dict, dialect=sqlglot_dialect)
            logger.info(
                f"Schema object built. Tables: {list(sqlglot_schema_dict.keys())}"
            )

            logger.info("Running SQLGlot optimization and validation...")
            sqlglot_optimize(
                expression,
                schema=schema_obj,
                dialect=sqlglot_dialect,
                validate_qualify_columns=True,
            )
            logger.info("--- SQL Validation Successful ---")
            return {"status": "success"}

        except Exception as e:
            logger.error(f"--- SQL Validation FAILED: {e} ---", exc_info=True)
            return {"status": "error", "errors": [str(e)]}


class SQLExecutor:
    """Executes SQL queries against the database."""

    def __init__(self, db_uri: str, dialect: DatabaseDialect):
        self.db_uri = db_uri
        self.dialect = dialect

    def execute(
        self, sql_query: str
    ) -> tuple[list[tuple] | None, list[str] | None, str | None]:
        """Executes a SQL query."""
        try:
            logger.info(f"Executing SQL query: {sql_query}")
            safe_sql, safety_error = check_safety(
                sql_query,
                self.dialect.get_sqlglot_dialect(),
                ALLOWED_TABLES,
                MAX_ROWS,
            )
            if safety_error:
                return None, None, safety_error
            blocked_error = check_blocked_columns(
                safe_sql,
                self.dialect.get_sqlglot_dialect(),
                BLOCKED_COLUMNS,
            )
            if blocked_error:
                return None, None, blocked_error

            try:
                return self._execute_once(safe_sql)
            except (psycopg2.OperationalError, psycopg2.InterfaceError):
                logger.warning("Transient database disconnect; retrying once.")
                return self._execute_once(safe_sql)
        except Exception as e:
            logger.error(f"SQL execution failed: {e}", exc_info=True)
            return None, None, str(e)

    def _execute_once(
        self,
        safe_sql: str,
    ) -> tuple[list[tuple], list[str], None]:
        """Execute one query using a health-checked connection."""
        with self.dialect.get_connection(self.db_uri) as conn:
            logger.info("Database connection established")
            cursor = conn.cursor()
            logger.info("Executing query...")
            cursor.execute("SET TRANSACTION READ ONLY")
            cursor.execute(
                f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT_SECONDS}s'"
            )
            cursor.execute(safe_sql)
            columns = (
                [desc[0] for desc in cursor.description]
                if cursor.description
                else []
            )
            result = cursor.fetchmany(MAX_ROWS + 1)[:MAX_ROWS]
            logger.info(f"Query returned {len(result)} rows")
            return result, columns, None
