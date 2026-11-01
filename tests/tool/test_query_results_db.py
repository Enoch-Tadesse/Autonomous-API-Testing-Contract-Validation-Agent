import sqlite3
import pytest
from app.tools.query_results_db import execute_query_results_db, QueryResultsDbArgs


@pytest.fixture
def sample_db(tmp_path):
    db_file = tmp_path / "app.sqlite"
    conn = sqlite3.connect(str(db_file))
    cur = conn.cursor()
    cur.execute("CREATE TABLE evidence (id TEXT PRIMARY KEY, endpoint TEXT, status INTEGER)")
    for i in range(250):
        cur.execute("INSERT INTO evidence VALUES (?, ?, ?)", (f"e_{i:04d}", f"/v1/res/{i}", 200))
    conn.commit()
    conn.close()
    return str(db_file)


@pytest.mark.tool
def test_query_results_db_select_and_cap(sample_db):
    args = QueryResultsDbArgs(
        query="SELECT id, endpoint, status FROM evidence",
        db_path=sample_db,
    )
    result = execute_query_results_db(args)

    assert result.status == "ok"
    assert len(result.rows) == 200  # Cap of 200 rows enforced!
    assert result.rows[0]["id"] == "e_0000"


@pytest.mark.tool
@pytest.mark.parametrize("bad_query", [
    "DROP TABLE evidence",
    "INSERT INTO evidence VALUES ('bad', '/v1', 500)",
    "ATTACH DATABASE ':memory:' AS leak",
    "SELECT * FROM evidence; DROP TABLE evidence;",
    "UPDATE evidence SET status = 500",
    "DELETE FROM evidence",
])
def test_query_results_db_rejects_modifications(sample_db, bad_query):
    args = QueryResultsDbArgs(
        query=bad_query,
        db_path=sample_db,
    )
    result = execute_query_results_db(args)

    assert result.status == "blocked"
    assert "read-only" in (result.error or "").lower() or "rejected" in (result.error or "").lower()


@pytest.mark.tool
def test_query_results_db_error(sample_db):
    args = QueryResultsDbArgs(
        query="SELECT * FROM non_existent_table",
        db_path=sample_db,
    )
    result = execute_query_results_db(args)

    assert result.status == "tool_error"
    assert "no such table" in (result.error or "").lower()

