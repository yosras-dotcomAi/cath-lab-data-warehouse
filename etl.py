"""ETL for the cath lab data warehouse: source -> staging -> data-quality gate -> clean -> star schema -> KPI views.

    python etl.py                         # builds data/warehouse.db from data/source.db

The warehouse is rebuilt from scratch on every run (a full refresh). That keeps the build simple and repeatable.
An incremental load would be the next step for a real system.
"""

from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path
from typing import Dict, List

HERE = Path(__file__).parent
SQL_DIR = HERE / "sql"


class DataQualityError(RuntimeError):
    """A data-quality rule failed its threshold, so the load was stopped."""


class ReconciliationError(RuntimeError):
    """Row counts or keys do not add up after the load."""


def _log(con, step: str, detail: str, rows: int | None, started: float) -> None:
    con.execute("INSERT INTO etl_run_log VALUES (?, ?, ?, ?)", (step, detail, rows, round(time.time() - started, 3)))


def _run_file(con, name: str) -> None:
    started = time.time()
    con.executescript((SQL_DIR / name).read_text())
    _log(con, name, "executed", None, started)


def run_dq(con) -> List[dict]:
    """Run every rule in dq_rule against the staging tables and record the outcome."""
    started = time.time()
    rules = con.execute("SELECT rule_id, table_name, key_column, severity, max_fail_pct, description, failing_sql "
                        "FROM dq_rule ORDER BY rule_id").fetchall()
    results, failed_rules = [], []
    for rule_id, table, key, severity, max_pct, description, failing_sql in rules:
        keys = sorted({str(r[0]) for r in con.execute(failing_sql).fetchall()})
        total = con.execute(f"SELECT COUNT(DISTINCT {key}) FROM {table}").fetchone()[0]
        failed = len(keys)
        pct = round(100.0 * failed / total, 3) if total else 0.0
        status = "PASS" if failed == 0 else ("FAIL" if pct > max_pct else "WARN")
        con.execute("INSERT INTO dq_result VALUES (?, ?, ?, ?, ?, ?, ?)", (rule_id, table, severity, total, failed, pct, status))
        con.executemany("INSERT INTO dq_flagged VALUES (?, ?, ?)", [(rule_id, table, k) for k in keys])
        if severity == "error":
            con.executemany("INSERT INTO dq_quarantine VALUES (?, ?, ?, ?)", [(table, k, rule_id, description) for k in keys])
        results.append(dict(rule_id=rule_id, table=table, severity=severity, failed=failed, total=total, pct=pct, status=status))
        if status == "FAIL":
            failed_rules.append(f"{rule_id} ({failed} of {total} records, {pct}% > {max_pct}%): {description}")
    _log(con, "dq", f"{len(rules)} rules", sum(r["failed"] for r in results), started)
    con.commit()
    if failed_rules:
        raise DataQualityError("Load stopped, these rules failed their threshold:\n  " + "\n  ".join(failed_rules))
    return results


def _scalar(con, sql: str) -> int:
    return con.execute(sql).fetchone()[0]


def reconcile(con) -> Dict[str, int]:
    """Every source row must be accounted for, and every fact key must exist in its dimension."""
    problems: List[str] = []
    q = lambda t: f"(SELECT COUNT(DISTINCT record_key) FROM dq_quarantine WHERE source_table = '{t}')"  # noqa: E731

    stg_p, uniq_p = _scalar(con, "SELECT COUNT(*) FROM stg_procedure"), _scalar(con, "SELECT COUNT(DISTINCT procedure_id) FROM stg_procedure")
    fact_p, quar_p = _scalar(con, "SELECT COUNT(*) FROM fact_procedure"), _scalar(con, f"SELECT {q('stg_procedure')}")
    if uniq_p != fact_p + quar_p:
        problems.append(f"procedures: {uniq_p} unique in staging, but {fact_p} loaded + {quar_p} quarantined")
    if _scalar(con, "SELECT COUNT(*) FROM clean_patient") != _scalar(con, "SELECT COUNT(DISTINCT patient_id) FROM stg_patient"):
        problems.append("patients: clean_patient does not hold one row per distinct staged patient")
    for child, fact, parent_ok in (("stg_infection_event", "fact_infection_event", True), ("stg_supply_usage", "fact_supply_usage", True)):
        total, loaded = _scalar(con, f"SELECT COUNT(*) FROM {child}"), _scalar(con, f"SELECT COUNT(*) FROM {fact}")
        quarantined = _scalar(con, f"SELECT {q(child)}")
        if total < loaded + quarantined:
            problems.append(f"{child}: {total} staged is fewer than {loaded} loaded + {quarantined} quarantined")
    checks = {
        "fact_procedure.patient_key": "SELECT COUNT(*) FROM fact_procedure f LEFT JOIN dim_patient d USING (patient_key) WHERE d.patient_key IS NULL",
        "fact_procedure.operator_key": "SELECT COUNT(*) FROM fact_procedure f LEFT JOIN dim_operator d USING (operator_key) WHERE d.operator_key IS NULL",
        "fact_procedure.proc_type_key": "SELECT COUNT(*) FROM fact_procedure f LEFT JOIN dim_procedure_type d USING (proc_type_key) WHERE d.proc_type_key IS NULL",
        "fact_procedure.lab_key": "SELECT COUNT(*) FROM fact_procedure f LEFT JOIN dim_lab d USING (lab_key) WHERE d.lab_key IS NULL",
        "fact_procedure.date_key": "SELECT COUNT(*) FROM fact_procedure f LEFT JOIN dim_date d USING (date_key) WHERE d.date_key IS NULL",
        "fact_procedure.access_site_key": "SELECT COUNT(*) FROM fact_procedure f LEFT JOIN dim_access_site d USING (access_site_key) WHERE d.access_site_key IS NULL",
        "fact_supply_usage.procedure_key": "SELECT COUNT(*) FROM fact_supply_usage f LEFT JOIN fact_procedure d USING (procedure_key) WHERE d.procedure_key IS NULL",
        "fact_supply_usage.item_key": "SELECT COUNT(*) FROM fact_supply_usage f LEFT JOIN dim_supply_item d USING (item_key) WHERE d.item_key IS NULL",
        "fact_infection_event.procedure_key": "SELECT COUNT(*) FROM fact_infection_event f LEFT JOIN fact_procedure d USING (procedure_key) WHERE d.procedure_key IS NULL",
    }
    for name, sql in checks.items():
        n = _scalar(con, sql)
        if n:
            problems.append(f"{name}: {n} fact rows have no matching dimension row")
    if problems:
        raise ReconciliationError("; ".join(problems))
    return dict(procedures_unique=uniq_p, procedures_loaded=fact_p, procedures_quarantined=quar_p)


def _layer_counts(con) -> None:
    con.execute("CREATE TABLE layer_counts (layer TEXT, table_name TEXT, rows INTEGER)")
    plan = [("Source", None), ("Staging", "stg_"), ("Clean", "clean_"), ("Warehouse", "dim_"), ("Warehouse", "fact_")]
    names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
    for layer, prefix in plan:
        if prefix is None:
            for (t,) in con.execute("SELECT name FROM src.sqlite_master WHERE type = 'table' ORDER BY name").fetchall():
                con.execute("INSERT INTO layer_counts VALUES (?, ?, ?)", (layer, t, _scalar(con, f"SELECT COUNT(*) FROM src.{t}")))
            continue
        for t in [n for n in names if n.startswith(prefix)]:
            con.execute("INSERT INTO layer_counts VALUES (?, ?, ?)", (layer, t, _scalar(con, f"SELECT COUNT(*) FROM {t}")))
    con.execute("INSERT INTO layer_counts VALUES ('Quarantine', 'dq_quarantine', (SELECT COUNT(*) FROM dq_quarantine))")


def build_warehouse(source_db: str = "data/source.db", warehouse_db: str = "data/warehouse.db",
                    as_of_date: str = "2025-12-31", date_start: str = "2025-01-01", date_end: str = "2025-12-31") -> dict:
    """Build the whole warehouse. Raises DataQualityError if a rule fails its threshold."""
    if not os.path.exists(source_db):
        raise FileNotFoundError(f"Source database not found: {source_db}. Run generate_source_data.py first.")
    Path(warehouse_db).parent.mkdir(parents=True, exist_ok=True)
    if os.path.exists(warehouse_db):
        os.remove(warehouse_db)
    con = sqlite3.connect(warehouse_db)
    try:
        _run_file(con, "00_schema.sql")
        con.execute("INSERT INTO etl_batch VALUES (1, datetime('now'), ?, ?, ?)", (as_of_date, date_start, date_end))
        con.execute("ATTACH DATABASE ? AS src", (str(Path(source_db).resolve()),))
        _run_file(con, "01_staging.sql")
        _run_file(con, "02_dq_rules.sql")
        dq = run_dq(con)
        for f in ("03_clean.sql", "04_dimensions.sql", "05_facts.sql", "06_kpi_views.sql"):
            _run_file(con, f)
        summary = reconcile(con)
        _layer_counts(con)
        con.commit()
        con.execute("DETACH DATABASE src")
        summary["dq_results"] = dq
        return summary
    finally:
        con.close()


if __name__ == "__main__":
    s = build_warehouse()
    print({k: v for k, v in s.items() if k != "dq_results"})
    for r in s["dq_results"]:
        print(f"  {r['rule_id']}  {r['status']:<5} {r['failed']:>4} of {r['total']:<5} ({r['pct']}%)  {r['severity']}")
