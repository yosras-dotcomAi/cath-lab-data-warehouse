"""Read-only SQL for the dashboard's explorer. A visitor can type a SELECT, nothing else."""

from __future__ import annotations

import re
import sqlite3
import time
from typing import Tuple

import pandas as pd

_FORBIDDEN = re.compile(r"\b(insert|update|delete|drop|alter|create|replace|attach|detach|pragma|vacuum|reindex|load_extension)\b", re.I)


class UnsafeQuery(ValueError):
    """The query is not a single, read-only SELECT."""


def validate(sql: str) -> str:
    """Return the cleaned query or raise UnsafeQuery."""
    cleaned = (sql or "").strip().rstrip(";").strip()
    if not cleaned:
        raise UnsafeQuery("Type a query first.")
    if "--" in cleaned or "/*" in cleaned:
        raise UnsafeQuery("Comments are not allowed in this explorer.")
    if ";" in cleaned:
        raise UnsafeQuery("Only one statement at a time.")
    if not re.match(r"^(select|with)\b", cleaned, re.I):
        raise UnsafeQuery("Only SELECT queries are allowed.")
    if _FORBIDDEN.search(cleaned):
        raise UnsafeQuery("This explorer is read-only: that keyword is not allowed.")
    return cleaned


def run_readonly_query(db_path: str, sql: str, max_rows: int = 1000, max_seconds: float = 4.0) -> Tuple[pd.DataFrame, bool]:
    """Run a validated SELECT on a read-only connection. Returns (rows, truncated)."""
    cleaned = validate(sql)
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        deadline = time.time() + max_seconds
        con.set_progress_handler(lambda: 1 if time.time() > deadline else 0, 10000)
        cur = con.execute(cleaned)
        cols = [c[0] for c in cur.description]
        rows = cur.fetchmany(max_rows + 1)
        return pd.DataFrame(rows[:max_rows], columns=cols), len(rows) > max_rows
    except sqlite3.OperationalError as exc:
        raise UnsafeQuery(f"The query could not run: {exc}") from exc
    finally:
        con.close()
