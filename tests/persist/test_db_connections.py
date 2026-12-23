from __future__ import annotations
import sqlite3

import pytest

from app import db


@pytest.fixture
def opened(monkeypatch):
    connections: list[sqlite3.Connection] = []
    real_connect = sqlite3.connect

    def tracking_connect(*args, **kwargs):
        conn = real_connect(*args, **kwargs)
        connections.append(conn)
        return conn

    monkeypatch.setattr(db.sqlite3, "connect", tracking_connect)
    return connections


def assert_all_closed(connections):
    assert connections
    for conn in connections:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            conn.execute("SELECT 1")


def test_operations_close_their_connections(tmp_path, opened):
    path = str(tmp_path / "app.sqlite")
    db.init_db(path)
    db.save_run("r1", "running", 1.0, "{}", db_path=path)
    assert db.get_run("r1", db_path=path)["status"] == "running"
    db.save_report("r1", "# md", "{}", db_path=path)
    assert db.get_report("r1", db_path=path)["markdown"] == "# md"

    assert len(opened) == 5
    assert_all_closed(opened)


def test_error_rolls_back_and_closes(tmp_path, opened):
    path = str(tmp_path / "app.sqlite")
    db.init_db(path)
    with pytest.raises(RuntimeError):
        with db.get_connection(path) as conn:
            conn.execute(
                "INSERT INTO runs (id, status, created_at, config_json) VALUES ('r1', 'running', 1.0, '{}')"
            )
            raise RuntimeError("boom")

    assert db.get_run("r1", db_path=path) is None
    assert_all_closed(opened)
