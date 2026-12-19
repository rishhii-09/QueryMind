"""Split PostgreSQL DDL into table documents and FK links."""
from __future__ import annotations

import re
from typing import Any

TABLE_RE = re.compile(
    r"CREATE\s+TABLE\s+(?:public\.)?(?P<table>[A-Za-z_][\w]*|\"[^\"]+\")"
    r"\s*\((?P<body>.*?)\)\s*;",
    re.IGNORECASE | re.DOTALL,
)
REF_RE = re.compile(
    r"REFERENCES\s+(?:public\.)?"
    r"(?P<table>[A-Za-z_][\w]*|\"[^\"]+\")\s*\((?P<column>[^)]+)\)",
    re.IGNORECASE,
)
FK_RE = re.compile(
    r"FOREIGN\s+KEY\s*\((?P<local>[^)]+)\)\s*REFERENCES\s+"
    r"(?:public\.)?(?P<table>[A-Za-z_][\w]*|\"[^\"]+\")"
    r"\s*\((?P<column>[^)]+)\)",
    re.IGNORECASE,
)
PK_RE = re.compile(r"PRIMARY\s+KEY\s*\((?P<columns>[^)]+)\)", re.IGNORECASE)


def _clean_name(name: str) -> str:
    """Remove SQL identifier quotes."""
    return name.strip().strip('"')


def _split_parts(body: str) -> list[str]:
    """Split a table body on commas outside parentheses."""
    parts: list[str] = []
    start = 0
    depth = 0
    for index, char in enumerate(body):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(body[start:index].strip())
            start = index + 1
    parts.append(body[start:].strip())
    return [part for part in parts if part]


def _parse_ref(text: str) -> tuple[str, str] | None:
    """Extract a referenced table and column."""
    match = REF_RE.search(text)
    if not match:
        return None
    table = _clean_name(match.group("table"))
    column = _clean_name(match.group("column").split(",")[0])
    return table, column


def _parse_fk(text: str) -> tuple[str, str, str] | None:
    """Extract a local column and its referenced table/column."""
    match = FK_RE.search(text)
    if match:
        local = _clean_name(match.group("local").split(",")[0])
        table = _clean_name(match.group("table"))
        column = _clean_name(match.group("column").split(",")[0])
        return local, table, column

    ref = _parse_ref(text)
    if ref:
        return "", ref[0], ref[1]
    return None


def _short_type(type_text: str) -> str:
    """Normalize a PostgreSQL type to a compact prompt-friendly name."""
    type_text = re.split(
        r"\s+(?:NOT\s+NULL|NULL|DEFAULT|PRIMARY\s+KEY|UNIQUE|CHECK|REFERENCES)\b",
        type_text,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    type_text = re.sub(r"\s+", " ", type_text).strip()
    replacements = {
        "character varying": "varchar",
        "integer": "int",
        "timestamp without time zone": "timestamp",
        "timestamp with time zone": "timestamptz",
        "double precision": "float",
    }
    for name, short_name in replacements.items():
        type_text = re.sub(
            rf"\b{name}\b",
            short_name,
            type_text,
            flags=re.IGNORECASE,
        )
    return type_text


def build_schema_docs(ddl: str) -> tuple[dict[str, str], dict[str, set[str]]]:
    """Build one prompt-ready document and an undirected FK map per table."""
    docs: dict[str, str] = {}
    adjacency: dict[str, set[str]] = {}

    for match in TABLE_RE.finditer(ddl):
        table = _clean_name(match.group("table"))
        parts = _split_parts(match.group("body"))
        primary_keys: set[str] = set()
        columns: list[tuple[str, str]] = []
        foreign_keys: dict[str, tuple[str, str]] = {}

        for part in parts:
            pk_match = PK_RE.search(part)
            if pk_match:
                primary_keys.update(
                    _clean_name(column)
                    for column in pk_match.group("columns").split(",")
                )

        for part in _split_parts(match.group("body")):
            upper = part.upper()
            if upper.startswith(("FOREIGN KEY", "PRIMARY KEY", "CONSTRAINT")):
                fk = _parse_fk(part)
                if fk and fk[0]:
                    foreign_keys[fk[0]] = (fk[1], fk[2])
                continue

            name_match = re.match(r'(?:"[^"]+"|[A-Za-z_][\w]*)\s+', part)
            if not name_match:
                continue
            column = _clean_name(name_match.group(0).strip())
            column_type = _short_type(part[name_match.end():])
            columns.append((column, column_type))
            if re.search(r"\bPRIMARY\s+KEY\b", part, re.IGNORECASE):
                primary_keys.add(column)
            fk = _parse_fk(part)
            if fk:
                foreign_keys[column] = (fk[1], fk[2])

        # Compact one-line schema reduces prompt tokens without losing joins.
        formatted: list[str] = []
        for column, column_type in columns:
            tags: list[str] = []
            if column in primary_keys:
                tags.append("PK")
            if column in foreign_keys:
                target, target_column = foreign_keys[column]
                tags.append(f"FK->{target}({target_column})")
            suffix = " ".join(tags)
            formatted.append(f"{column} {column_type}{' ' + suffix if suffix else ''}")

        docs[table] = f"{table}({', '.join(formatted)})"
        adjacency.setdefault(table, set())

        for target, _ in foreign_keys.values():
            adjacency[table].add(target)
            adjacency.setdefault(target, set()).add(table)

    return docs, adjacency


def build_manual_adjacency(links: list[dict[str, Any]]) -> dict[str, set[str]]:
    """Convert manual table links into an undirected adjacency map."""
    adjacency: dict[str, set[str]] = {}
    for link in links:
        source = link["from"].split(".", 1)[0]
        target = link["to"].split(".", 1)[0]
        adjacency.setdefault(source, set()).add(target)
        adjacency.setdefault(target, set()).add(source)
    return adjacency
