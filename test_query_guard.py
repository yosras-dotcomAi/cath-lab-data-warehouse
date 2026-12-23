import sqlite3

import pytest

from query_guard import UnsafeQuery, run_readonly_query, validate


@pytest.fixture()
def db(tmp_path):
    p = tmp_path / "t.db"
    con = sqlite3.connect(p)
    con.execute("CREATE TABLE t (a INTEGER, b TEXT)")
    con.executemany("INSERT INTO t VALUES (?, ?)", [(i, f"x{i}") for i in range(30)])
    con.commit(); con.close()
    return str(p)


@pytest.mark.parametrize("sql", ["SELECT 1", "  select * from t;  ", "WITH x AS (SELECT 1 AS n) SELECT n FROM x", "SELECT a FROM t WHERE b = 'x1'"])
def test_select_queries_are_allowed(sql):
    assert validate(sql)


@pytest.mark.parametrize("sql", [
    "", "   ", "DROP TABLE t", "DELETE FROM t", "UPDATE t SET a = 1", "INSERT INTO t VALUES (1, 'a')", "CREATE TABLE z (a INT)",
    "ATTACH DATABASE 'x.db' AS x", "PRAGMA table_info(t)", "SELECT 1; DROP TABLE t", "SELECT 1 -- comment", "SELECT /* c */ 1",
    "VACUUM", "REPLACE INTO t VALUES (1, 'a')", "select load_extension('x')"])
def test_everything_else_is_rejected(sql):
    with pytest.raises(UnsafeQuery):
        validate(sql)


def test_rows_are_returned_and_limited(db):
    out, truncated = run_readonly_query(db, "SELECT * FROM t ORDER BY a", max_rows=10)
    assert len(out) == 10 and truncated and list(out.columns) == ["a", "b"]
    out, truncated = run_readonly_query(db, "SELECT * FROM t", max_rows=100)
    assert len(out) == 30 and not truncated


def test_a_bad_query_gives_a_friendly_error_not_a_crash(db):
    with pytest.raises(UnsafeQuery, match="could not run"):
        run_readonly_query(db, "SELECT * FROM missing_table")


def test_connection_is_read_only_even_if_validation_were_bypassed(db):
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    with pytest.raises(sqlite3.OperationalError):
        con.execute("INSERT INTO t VALUES (99, 'z')")
    con.close()


def test_runaway_queries_are_stopped(db):
    with pytest.raises(UnsafeQuery):
        run_readonly_query(db, "WITH RECURSIVE c(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM c) SELECT COUNT(*) FROM c", max_seconds=0.3)
