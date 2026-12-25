from __future__ import annotations
import os
import sqlite3
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional


DEFAULT_DB_PATH = "data/app.sqlite"


@contextmanager
def get_connection(db_path: str = DEFAULT_DB_PATH) -> Iterator[sqlite3.Connection]:
    """Yield a connection in a transaction, then close it.

    sqlite3's own context manager commits or rolls back but never closes.
    """
    if db_path != ":memory:" and not db_path.startswith("file:"):
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=10.0)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        with conn:
            yield conn
    finally:
        conn.close()


def init_db(db_path: str = DEFAULT_DB_PATH) -> None:
    with get_connection(db_path) as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                created_at REAL NOT NULL,
                config_json TEXT NOT NULL,
                stop_reason TEXT
            );

            CREATE TABLE IF NOT EXISTS decisions (
                run_id TEXT NOT NULL,
                step INTEGER NOT NULL,
                node TEXT NOT NULL,
                decision TEXT NOT NULL,
                reason TEXT NOT NULL,
                next_node TEXT NOT NULL,
                ts REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS evidence (
                run_id TEXT NOT NULL,
                evidence_id TEXT PRIMARY KEY,
                call_id TEXT NOT NULL,
                subtask_id TEXT NOT NULL,
                request_json TEXT NOT NULL,
                response_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS findings (
                run_id TEXT NOT NULL,
                id TEXT NOT NULL,
                status TEXT NOT NULL,
                json TEXT NOT NULL,
                PRIMARY KEY (run_id, id)
            );

            CREATE TABLE IF NOT EXISTS reports (
                run_id TEXT PRIMARY KEY,
                markdown TEXT NOT NULL,
                json TEXT NOT NULL
            );
        """)
        conn.commit()


def save_run(
    run_id: str,
    status: str,
    created_at: float,
    config_json: str,
    stop_reason: Optional[str] = None,
    db_path: str = DEFAULT_DB_PATH,
) -> None:
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO runs (id, status, created_at, config_json, stop_reason)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                status = excluded.status,
                config_json = excluded.config_json,
                stop_reason = excluded.stop_reason;
            """,
            (run_id, status, created_at, config_json, stop_reason),
        )
        conn.commit()


def get_run(run_id: str, db_path: str = DEFAULT_DB_PATH) -> Optional[Dict[str, Any]]:
    with get_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        return dict(row) if row else None


def save_decision(
    run_id: str,
    step: int,
    node: str,
    decision: str,
    reason: str,
    next_node: str,
    ts: float,
    db_path: str = DEFAULT_DB_PATH,
) -> None:
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO decisions (run_id, step, node, decision, reason, next_node, ts)
            VALUES (?, ?, ?, ?, ?, ?, ?);
            """,
            (run_id, step, node, decision, reason, next_node, ts),
        )
        conn.commit()


def get_decisions(run_id: str, db_path: str = DEFAULT_DB_PATH) -> List[Dict[str, Any]]:
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM decisions WHERE run_id = ? ORDER BY step ASC, ts ASC",
            (run_id,),
        ).fetchall()
        return [dict(row) for row in rows]


def save_evidence(
    run_id: str,
    evidence_id: str,
    call_id: str,
    subtask_id: str,
    request_json: str,
    response_json: str,
    db_path: str = DEFAULT_DB_PATH,
) -> None:
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO evidence (run_id, evidence_id, call_id, subtask_id, request_json, response_json)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(evidence_id) DO UPDATE SET
                call_id = excluded.call_id,
                subtask_id = excluded.subtask_id,
                request_json = excluded.request_json,
                response_json = excluded.response_json;
            """,
            (run_id, evidence_id, call_id, subtask_id, request_json, response_json),
        )
        conn.commit()


def get_evidence(run_id: str, db_path: str = DEFAULT_DB_PATH) -> List[Dict[str, Any]]:
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM evidence WHERE run_id = ?",
            (run_id,),
        ).fetchall()
        return [dict(row) for row in rows]


def save_finding(
    run_id: str,
    finding_id: str,
    status: str,
    finding_json: str,
    db_path: str = DEFAULT_DB_PATH,
) -> None:
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO findings (run_id, id, status, json)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(run_id, id) DO UPDATE SET
                status = excluded.status,
                json = excluded.json;
            """,
            (run_id, finding_id, status, finding_json),
        )
        conn.commit()


def get_findings(run_id: str, db_path: str = DEFAULT_DB_PATH) -> List[Dict[str, Any]]:
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM findings WHERE run_id = ?",
            (run_id,),
        ).fetchall()
        return [dict(row) for row in rows]


def save_report(
    run_id: str,
    markdown: str,
    report_json: str,
    db_path: str = DEFAULT_DB_PATH,
) -> None:
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO reports (run_id, markdown, json)
            VALUES (?, ?, ?)
            ON CONFLICT(run_id) DO UPDATE SET
                markdown = excluded.markdown,
                json = excluded.json;
            """,
            (run_id, markdown, report_json),
        )
        conn.commit()


def get_report(run_id: str, db_path: str = DEFAULT_DB_PATH) -> Optional[Dict[str, Any]]:
    with get_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM reports WHERE run_id = ?", (run_id,)).fetchone()
        return dict(row) if row else None


def delete_run(run_id: str, db_path: str = DEFAULT_DB_PATH) -> None:
    with get_connection(db_path) as conn:
        for table in ("decisions", "evidence", "findings", "reports"):
            conn.execute(f"DELETE FROM {table} WHERE run_id = ?", (run_id,))
        conn.execute("DELETE FROM runs WHERE id = ?", (run_id,))
        conn.commit()
