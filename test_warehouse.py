import json
import math
import shutil
import sqlite3

import numpy as np
import pandas as pd
import pytest

import etl
import generate_source_data as gen
import schema_docs

MAN_KEYS = {  # DQ rule -> the generator's record of how many problems it injected
    "PAT01": "patient_duplicate_rows", "PAT02": "birth_date_missing", "PAT03": "birth_date_future",
    "PAT04": "sex_noncanonical", "PAT05": "sex_unknown", "PRC01": "proc_duplicate_rows",
    "PRC02": "proc_end_before_start", "PRC03": "proc_missing_start", "PRC04": "proc_orphan_patient",
    "PRC05": "proc_orphan_operator", "PRC06": "contrast_out_of_range", "PRC07": "d2b_negative",
    "PRC08": "access_site_noncanonical", "INF01": "infection_orphan"}
SHOULD_PASS = ["ENC01", "PRC09", "PRC10", "SUP01", "SUP02", "SUP03"]


@pytest.fixture(scope="session")
def built(tmp_path_factory):
    d = tmp_path_factory.mktemp("dw")
    src, wh = d / "source.db", d / "warehouse.db"
    manifest = gen.write(str(src), str(d / "manifest.json"))
    summary = etl.build_warehouse(str(src), str(wh))
    return dict(dir=d, src=src, wh=wh, manifest=manifest, summary=summary)


def q(built, sql):
    con = sqlite3.connect(built["wh"])
    try:
        return pd.read_sql(sql, con)
    finally:
        con.close()


# ---------------------------------------------------------------- data quality
@pytest.mark.parametrize("rule, key", sorted(MAN_KEYS.items()))
def test_each_rule_finds_exactly_the_injected_problems(built, rule, key):
    row = q(built, f"SELECT failed_rows FROM dq_result WHERE rule_id = '{rule}'").iloc[0, 0]
    assert row == built["manifest"][key], f"{rule}: found {row}, injected {built['manifest'][key]}"


@pytest.mark.parametrize("rule", SHOULD_PASS)
def test_clean_rules_pass(built, rule):
    r = q(built, f"SELECT failed_rows, status FROM dq_result WHERE rule_id = '{rule}'").iloc[0]
    assert r["failed_rows"] == 0 and r["status"] == "PASS"


def test_every_rule_has_a_result_and_a_description(built):
    rules, results = q(built, "SELECT * FROM dq_rule"), q(built, "SELECT * FROM dq_result")
    assert set(rules["rule_id"]) == set(results["rule_id"])
    assert (rules["description"].str.len() > 10).all() and (rules["action_taken"].str.len() > 5).all()
    assert set(rules["severity"]) <= {"error", "warning"}


def test_only_error_rules_quarantine(built):
    quarantined_rules = set(q(built, "SELECT DISTINCT rule_id FROM dq_quarantine")["rule_id"])
    error_rules = set(q(built, "SELECT rule_id FROM dq_rule WHERE severity = 'error'")["rule_id"])
    assert quarantined_rules <= error_rules


# ---------------------------------------------------------------- reconciliation
def test_every_procedure_is_loaded_or_quarantined(built):
    m = built["manifest"]
    s = built["summary"]
    assert s["procedures_unique"] == m["unique_procedures"]
    assert s["procedures_quarantined"] == m["quarantined_expected"] == 60
    assert s["procedures_loaded"] == m["unique_procedures"] - m["quarantined_expected"]
    staged = q(built, "SELECT COUNT(*) n FROM stg_procedure").iloc[0, 0]
    assert staged == m["procedure_rows_in_source"] == m["unique_procedures"] + m["proc_duplicate_rows"]


def test_staging_is_an_untouched_copy_of_the_source(built):
    src = sqlite3.connect(built["src"])
    for t in ("patient", "procedure", "infection_event", "supply_usage"):
        n_src = src.execute(f"SELECT COUNT(*) FROM src_{t}").fetchone()[0]
        assert q(built, f"SELECT COUNT(*) n FROM stg_{t}").iloc[0, 0] == n_src
    src.close()


def test_cancelled_and_completed_counts_match_the_source(built):
    m = built["manifest"]
    got = q(built, "SELECT status, COUNT(*) n FROM fact_procedure GROUP BY status").set_index("status")["n"].to_dict()
    # quarantined procedures were all completed ones, so cancelled cases are all loaded
    assert got["Cancelled"] == m["cancelled_unique"]
    assert got["Completed"] == m["completed_unique"] - m["quarantined_expected"]


def test_child_records_of_rejected_procedures_are_not_loaded(built):
    bad = set(q(built, "SELECT record_key FROM dq_quarantine WHERE source_table = 'stg_procedure'")["record_key"])
    loaded = set(q(built, "SELECT procedure_id FROM fact_procedure")["procedure_id"])
    assert bad.isdisjoint(loaded)
    assert q(built, "SELECT COUNT(*) n FROM fact_supply_usage f JOIN fact_procedure p USING (procedure_key)").iloc[0, 0] == \
        q(built, "SELECT COUNT(*) n FROM fact_supply_usage").iloc[0, 0]


# ---------------------------------------------------------------- model integrity
def test_grain_is_unique(built):
    assert q(built, "SELECT COUNT(*) - COUNT(DISTINCT procedure_id) d FROM fact_procedure").iloc[0, 0] == 0
    assert q(built, "SELECT COUNT(*) - COUNT(DISTINCT procedure_key || '-' || item_key) d FROM fact_supply_usage").iloc[0, 0] == 0
    assert q(built, "SELECT COUNT(*) - COUNT(DISTINCT patient_id) d FROM dim_patient").iloc[0, 0] == 0


@pytest.mark.parametrize("fact_col, dim, dim_col", [
    ("patient_key", "dim_patient", "patient_key"), ("operator_key", "dim_operator", "operator_key"),
    ("proc_type_key", "dim_procedure_type", "proc_type_key"), ("lab_key", "dim_lab", "lab_key"),
    ("date_key", "dim_date", "date_key"), ("access_site_key", "dim_access_site", "access_site_key")])
def test_no_orphan_keys_in_fact_procedure(built, fact_col, dim, dim_col):
    n = q(built, f"SELECT COUNT(*) n FROM fact_procedure f LEFT JOIN {dim} d ON d.{dim_col} = f.{fact_col} WHERE d.{dim_col} IS NULL").iloc[0, 0]
    assert n == 0


def test_dim_date_is_complete(built):
    d = q(built, "SELECT * FROM dim_date")
    assert len(d) == 365 and d["date_key"].is_unique and d["full_date"].min() == "2025-01-01" and d["full_date"].max() == "2025-12-31"
    assert set(d.loc[d["is_weekend"] == 1, "day_name"]) == {"Friday", "Saturday"}


# ---------------------------------------------------------------- slowly changing dimension
def test_scd2_windows_do_not_overlap_and_have_one_current_row(built):
    d = q(built, "SELECT provider_id, valid_from, valid_to, is_current FROM dim_operator ORDER BY provider_id, valid_from")
    for pid, g in d.groupby("provider_id"):
        assert g["is_current"].sum() == 1, pid
        assert (g["valid_to"].iloc[:-1].values == g["valid_from"].iloc[1:].values).all(), f"gap or overlap for {pid}"
        assert g["valid_to"].iloc[-1] == "9999-12-31"


def test_fact_uses_the_operator_version_valid_on_the_procedure_date(built):
    bad = q(built, """SELECT COUNT(*) n FROM fact_procedure f
                      JOIN dim_operator o ON o.operator_key = f.operator_key
                      JOIN dim_date d ON d.date_key = f.date_key
                      WHERE d.full_date < o.valid_from OR d.full_date >= o.valid_to""").iloc[0, 0]
    assert bad == 0


def test_role_change_is_visible_in_the_facts(built):
    r = q(built, """SELECT o.provider_id, o.role, MIN(d.full_date) first_date, MAX(d.full_date) last_date
                    FROM fact_procedure f JOIN dim_operator o USING (operator_key) JOIN dim_date d USING (date_key)
                    WHERE o.provider_id IN ('OP06', 'OP07') GROUP BY o.provider_id, o.role""")
    for _, row in r.iterrows():
        if row["role"] == "Fellow":
            assert row["last_date"] < "2025-07-01"
        else:
            assert row["first_date"] >= "2025-07-01"
    assert set(r["role"]) == {"Fellow", "Attending"}


def test_leaver_has_no_procedures_after_leaving(built):
    last = q(built, "SELECT MAX(d.full_date) m FROM fact_procedure f JOIN dim_operator o USING (operator_key) JOIN dim_date d USING (date_key) WHERE o.provider_id = 'OP05'").iloc[0, 0]
    assert last < "2025-10-01"


# ---------------------------------------------------------------- repairs and standardisation
def test_unknown_operator_member_is_used_for_orphan_operators(built):
    assert q(built, "SELECT COUNT(*) n FROM fact_procedure WHERE operator_key = -1").iloc[0, 0] == built["manifest"]["proc_orphan_operator"]


def test_flagged_values_are_blanked_not_kept(built):
    m = built["manifest"]
    assert q(built, "SELECT COUNT(*) n FROM fact_procedure WHERE status = 'Completed' AND contrast_ml IS NULL").iloc[0, 0] == m["contrast_out_of_range"]
    assert q(built, "SELECT COUNT(*) n FROM fact_procedure f JOIN dim_procedure_type t USING (proc_type_key) "
                    "WHERE t.proc_type_code = 'PCI_STEMI' AND f.status = 'Completed' AND f.d2b_min IS NULL").iloc[0, 0] == m["d2b_negative"]
    assert q(built, "SELECT COUNT(*) n FROM fact_procedure WHERE contrast_ml < 0 OR contrast_ml > 600").iloc[0, 0] == 0
    assert q(built, "SELECT COUNT(*) n FROM fact_procedure WHERE d2b_min < 0").iloc[0, 0] == 0


def test_codes_are_standardised(built):
    assert set(q(built, "SELECT DISTINCT sex FROM dim_patient")["sex"]) <= {"Male", "Female", "Unknown"}
    assert q(built, "SELECT COUNT(*) n FROM dim_patient WHERE sex = 'Unknown'").iloc[0, 0] == built["manifest"]["sex_unknown"]
    assert set(q(built, "SELECT DISTINCT access_site FROM dim_access_site")["access_site"]) == {"Radial", "Femoral", "Not recorded"}


def test_latest_patient_version_wins(built):
    src = sqlite3.connect(built["src"])
    dup = pd.read_sql("SELECT patient_id FROM src_patient GROUP BY patient_id HAVING COUNT(*) > 1", src)["patient_id"].tolist()
    newest = pd.read_sql("SELECT patient_id, birth_date, MAX(src_updated_ts) FROM src_patient WHERE patient_id IN (%s) GROUP BY patient_id" %
                         ",".join(f"'{p}'" for p in dup), src).set_index("patient_id")["birth_date"]
    src.close()
    got = q(built, "SELECT patient_id, birth_date FROM dim_patient").set_index("patient_id")["birth_date"]
    assert len(dup) == 40 and (got.loc[dup] == newest.loc[dup]).all()


def test_age_is_missing_exactly_for_patients_with_bad_birth_dates(built):
    src = sqlite3.connect(built["src"])
    bad = set(pd.read_sql("SELECT DISTINCT patient_id FROM src_patient WHERE birth_date IS NULL OR birth_date > '2025-12-31'", src)["patient_id"])
    src.close()
    f = q(built, "SELECT p.patient_id, f.age_at_procedure a FROM fact_procedure f JOIN dim_patient p USING (patient_key)")
    assert set(f.loc[f["a"].isna(), "patient_id"]) == set(f.loc[f["patient_id"].isin(bad), "patient_id"])
    assert f.loc[f["patient_id"].isin(bad), "a"].isna().all() and f.loc[~f["patient_id"].isin(bad), "a"].notna().all()
    ages = f["a"].dropna()
    assert ages.between(15, 100).all()


def test_times_are_consistent_in_loaded_procedures(built):
    f = q(built, "SELECT * FROM fact_procedure WHERE status = 'Completed'")
    assert (f["procedure_min"] > 0).all() and (f["prep_min"] > 0).all() and (f["recovery_min"] > 0).all()
    assert (f["room_min"] >= f["procedure_min"]).all()
    assert (f["turnover_min"].dropna() >= 0).all()
    assert f["d2b_min"].dropna().between(10, 400).all()


def test_no_personal_identifiers_in_the_model(built):
    cols = {c for t in ("dim_patient", "dim_operator") for c in q(built, f"SELECT * FROM {t} LIMIT 1").columns}
    assert not ({"name", "first_name", "last_name", "mrn", "phone", "address", "national_id", "email"} & cols)
    assert q(built, "SELECT COUNT(*) n FROM dim_operator WHERE provider_id <> 'UNKNOWN' AND provider_name NOT LIKE 'Operator %'").iloc[0, 0] == 0


# ---------------------------------------------------------------- KPI views against an independent calculation in pandas
@pytest.fixture(scope="module")
def facts(built):
    return q(built, """SELECT f.*, d.year_month, d.full_date, t.procedure_type, l.lab_name
                       FROM fact_procedure f JOIN dim_date d USING (date_key)
                       JOIN dim_procedure_type t USING (proc_type_key) JOIN dim_lab l USING (lab_key)""")


def test_monthly_volume_view(built, facts):
    exp = facts.groupby(["year_month", "procedure_type"]).agg(booked=("procedure_id", "size"),
          completed=("status", lambda s: (s == "Completed").sum()), cancelled=("status", lambda s: (s == "Cancelled").sum())).reset_index()
    got = q(built, "SELECT year_month, procedure_type, booked, completed, cancelled FROM kpi_monthly_volume").sort_values(["year_month", "procedure_type"]).reset_index(drop=True)
    assert got.equals(exp.sort_values(["year_month", "procedure_type"]).reset_index(drop=True).astype(got.dtypes.to_dict()))
    assert got["booked"].sum() == len(facts)


def test_door_to_balloon_view(built, facts):
    d = facts.dropna(subset=["d2b_min"])
    exp = d.groupby("year_month")["d2b_min"].agg(cases="size", median="median", within=lambda s: 100 * (s <= 90).mean()).round(1)
    got = q(built, "SELECT * FROM kpi_door_to_balloon").set_index("year_month")
    assert (got["cases"] == exp["cases"]).all()
    assert np.allclose(got["median_d2b_min"], exp["median"], atol=0.051)
    assert np.allclose(got["pct_within_90_min"], exp["within"], atol=0.051)


def test_room_turnover_view(built, facts):
    d = facts[facts["turnover_min"].between(0, 90)]
    def p90(s):
        s = np.sort(s.to_numpy()); return s[math.ceil(0.9 * len(s)) - 1]
    exp = d.groupby(["year_month", "lab_name"])["turnover_min"].agg(n="size", avg="mean", med="median", p90=p90)
    got = q(built, "SELECT * FROM kpi_room_turnover").set_index(["year_month", "lab_name"])
    assert (got["turnovers"] == exp["n"]).all()
    assert np.allclose(got["avg_turnover_min"], exp["avg"].round(1), atol=0.051)
    assert np.allclose(got["median_turnover_min"], exp["med"].round(1), atol=0.051)
    assert np.allclose(got["p90_turnover_min"], exp["p90"], atol=0.051)


def test_first_case_on_time_view(built, facts):
    d = facts[(facts["is_first_scheduled_case"] == 1) & (facts["status"] == "Completed")]
    assert d.groupby(["lab_name", "full_date"]).size().max() == 1, "more than one 'first' case per lab and day"
    exp = d.groupby("year_month").agg(n=("procedure_id", "size"), ok=("start_delay_min", lambda s: (s <= 10).sum()))
    got = q(built, "SELECT year_month, SUM(first_cases) n, SUM(on_time) ok FROM kpi_first_case_on_time GROUP BY year_month").set_index("year_month")
    assert (got["n"] == exp["n"]).all() and (got["ok"] == exp["ok"]).all()


def test_infection_rate_and_cost_views(built, facts):
    done = facts[facts["status"] == "Completed"]
    ev = q(built, "SELECT procedure_key, event_type FROM fact_infection_event").merge(facts[["procedure_key", "procedure_type"]])
    rate = q(built, "SELECT * FROM kpi_infection_rate").set_index("procedure_type")
    for t, g in done.groupby("procedure_type"):
        n_ev = (ev["procedure_type"] == t).sum()
        assert rate.loc[t, "procedures"] == len(g)
        assert rate.loc[t, "suspected_events"] + rate.loc[t, "confirmed_events"] == n_ev
        assert abs(rate.loc[t, "events_per_1000"] - round(1000 * n_ev / len(g), 1)) < 0.051
    cost = q(built, "SELECT * FROM kpi_cost_per_case").set_index("procedure_type")
    for t, g in done.groupby("procedure_type"):
        assert abs(cost.loc[t, "avg_supply_cost_sar"] - g["supply_cost_sar"].mean()) <= 0.5
    cats = q(built, "SELECT SUM(cost_sar) s FROM kpi_cost_by_category").iloc[0, 0]
    assert abs(cats - q(built, "SELECT SUM(cost_sar) s FROM fact_supply_usage").iloc[0, 0]) < len(done)


def test_operator_scorecard_covers_all_completed_procedures(built, facts):
    sc = q(built, "SELECT * FROM kpi_operator_scorecard")
    assert sc["procedures"].sum() == (facts["status"] == "Completed").sum()
    assert sc.loc[sc["provider_id"] == "OP05", "is_active"].iloc[0] == 0
    assert sc["provider_id"].is_unique


# ---------------------------------------------------------------- pipeline behaviour
def test_run_is_repeatable(built, tmp_path):
    again = tmp_path / "wh2.db"
    etl.build_warehouse(str(built["src"]), str(again))
    def snap(path):
        con = sqlite3.connect(path)
        out = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for (t,) in
               con.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'etl_%'").fetchall()}
        out["checksum"] = con.execute("SELECT ROUND(SUM(procedure_min), 3), ROUND(SUM(supply_cost_sar), 2), SUM(operator_key) FROM fact_procedure").fetchone()
        con.close()
        return out
    assert snap(built["wh"]) == snap(again)


def test_generator_is_deterministic(tmp_path):
    a = gen.build(7)
    b = gen.build(7)
    assert a["manifest"] == b["manifest"]
    assert a["procedure"].equals(b["procedure"]) and a["patient"].equals(b["patient"])


def test_dq_gate_stops_the_load_when_a_rule_fails(built, tmp_path):
    broken = tmp_path / "broken.db"
    shutil.copy(built["src"], broken)
    con = sqlite3.connect(broken)
    con.execute("UPDATE src_procedure SET start_ts = NULL WHERE status = 'Completed' AND rowid % 3 = 0")
    con.commit(); con.close()
    wh = tmp_path / "broken_wh.db"
    with pytest.raises(etl.DataQualityError, match="PRC03"):
        etl.build_warehouse(str(broken), str(wh))
    res = sqlite3.connect(wh).execute("SELECT status FROM dq_result WHERE rule_id = 'PRC03'").fetchone()
    assert res[0] == "FAIL", "the failing result should still be recorded for the report"
    assert sqlite3.connect(wh).execute("SELECT COUNT(*) FROM sqlite_master WHERE name = 'fact_procedure'").fetchone()[0] == 0


def test_reconciliation_catches_a_missing_dimension_row(built, tmp_path):
    copy = tmp_path / "copy.db"
    shutil.copy(built["wh"], copy)
    con = sqlite3.connect(copy)
    con.execute("DELETE FROM dim_lab WHERE lab_id = 1")
    with pytest.raises(etl.ReconciliationError, match="lab_key"):
        etl.reconcile(con)
    con.close()


def test_missing_source_file_gives_a_clear_error(tmp_path):
    with pytest.raises(FileNotFoundError, match="generate_source_data"):
        etl.build_warehouse(str(tmp_path / "nope.db"), str(tmp_path / "wh.db"))


def test_every_sql_step_ran_and_was_logged(built):
    steps = set(q(built, "SELECT step FROM etl_run_log")["step"])
    assert {"00_schema.sql", "01_staging.sql", "02_dq_rules.sql", "dq", "03_clean.sql", "04_dimensions.sql",
            "05_facts.sql", "06_kpi_views.sql"} <= steps


def test_layer_counts_table_is_populated(built):
    lc = q(built, "SELECT layer, SUM(rows) r FROM layer_counts GROUP BY layer").set_index("layer")["r"]
    assert lc["Source"] == lc["Staging"] and lc["Quarantine"] == 68 and lc["Warehouse"] > 0


# ---------------------------------------------------------------- documentation stays in step with the model
def test_every_column_is_documented_and_nothing_extra(built):
    con = sqlite3.connect(built["wh"])
    actual = {t: [r[1] for r in con.execute(f"PRAGMA table_info({t})")] for (t,) in
              con.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND (name LIKE 'dim_%' OR name LIKE 'fact_%')")}
    con.close()
    assert set(actual) == set(schema_docs.TABLES)
    for t, cols in actual.items():
        documented = schema_docs.TABLES[t][1]
        assert set(cols) == set(documented), f"{t}: undocumented {set(cols) - set(documented)}, unknown {set(documented) - set(cols)}"
        assert all(len(d) > 8 for d in documented.values())


def test_docs_files_match_the_code():
    from pathlib import Path
    root = Path(__file__).parent
    assert (root / "docs" / "data_dictionary.md").read_text().strip() == schema_docs.markdown().strip()
    arch = (root / "docs" / "architecture.md").read_text()
    assert all(t in arch for t in schema_docs.TABLES if t != "dim_supply_item") and "dim_supply_item" in arch
