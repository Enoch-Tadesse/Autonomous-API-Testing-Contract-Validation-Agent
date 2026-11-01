from __future__ import annotations
import re
import sqlite3
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class QueryResultsDbArgs(BaseModel):
    query: str
    db_path: str = "data/app.sqlite"


class QueryResultsDbResult(BaseModel):
    status: str  # ok, blocked, tool_error
    rows: List[Dict[str, Any]] = Field(default_factory=list)
    error: Optional[str] = None


FORBIDDEN_SQL_PATTERN = re.compile(
    r'\b(DROP|INSERT|UPDATE|DELETE|ATTACH|ALTER|CREATE|PRAGMA|REPLACE|TRUNCATE)\b',
    re.IGNORECASE,
)


def execute_query_results_db(args: QueryResultsDbArgs) -> QueryResultsDbResult:
    cleaned_query = args.query.strip().rstrip(";")

    # Multi-statement injection check
    if ";" in cleaned_query:
        return QueryResultsDbResult(
            status="blocked",
            error="Multi-statement SQL queries are rejected.",
        )

    # Check for non-SELECT or forbidden statements
    if not cleaned_query.upper().startswith("SELECT"):
        return QueryResultsDbResult(
            status="blocked",
            error="Only read-only SELECT queries are allowed.",
        )

    if FORBIDDEN_SQL_PATTERN.search(cleaned_query):
        return QueryResultsDbResult(
            status="blocked",
            error="Data modification or administrative SQL commands are rejected.",
        )

    conn = None
    try:
        # Open in read-only mode using SQLite URI
        uri_path = f"file:{args.db_path}?mode=ro"
        conn = sqlite3.connect(uri_path, uri=True)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()

        # Enforce 200 row cap
        cur.execute(cleaned_query)
        rows_data = cur.fetchmany(200)

        results = [dict(row) for row in rows_data]

        return QueryResultsDbResult(
            status="ok",
            rows=results,
        )


    except sqlite3.Error as e:
        return QueryResultsDbResult(
            status="tool_error",
            error=f"Database query error: {str(e)}",
        )
    except Exception as e:
        return QueryResultsDbResult(
            status="tool_error",
            error=f"SQL execution error: {str(e)}",
        )
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass

