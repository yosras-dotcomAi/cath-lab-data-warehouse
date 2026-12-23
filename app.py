"""
Cath lab data warehouse: from a messy source system to a tested star schema.

On first load the app builds the whole warehouse (generate synthetic source data, run the ETL, run the data-quality gate)
and then reads from it. All data is synthetic. Run locally:  streamlit run app.py
"""

import sqlite3
import tempfile
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import etl
import generate_source_data
import schema_docs
from query_guard import UnsafeQuery, run_readonly_query

TEAL, AMBER, GREY, RED, BLUE, VIOLET, CYAN = "#2a9d8f", "#e9a23b", "#8d99ae", "#d1495b", "#3B8FD9", "#8b7cf6", "#4cc9f0"
COLORS = [BLUE, TEAL, AMBER, RED, VIOLET, CYAN]
st.set_page_config(page_title="Cath lab data warehouse", page_icon="🗄️", layout="wide")


@st.cache_resource(show_spinner="Building the warehouse from synthetic source data (a few seconds)...")
def build():
    base = Path(tempfile.gettempdir()) / "cathlab_dw"
    base.mkdir(exist_ok=True)
    manifest = generate_source_data.write(str(base / "source.db"), str(base / "injected_issues.json"))
    summary = etl.build_warehouse(str(base / "source.db"), str(base / "warehouse.db"))
    return str(base / "warehouse.db"), manifest, summary


WH, MANIFEST, SUMMARY = build()


@st.cache_data
def sql(query: str) -> pd.DataFrame:
    con = sqlite3.connect(f"file:{WH}?mode=ro", uri=True)
    try:
        return pd.read_sql(query, con)
    finally:
        con.close()


def style(fig, height=330):
    fig.update_layout(template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", height=height,
                      margin=dict(l=10, r=10, t=50, b=10), legend=dict(orientation="h", y=-0.2))
    return fig


st.title("🗄️ Cath lab data warehouse")
st.caption("A messy source system, a data-quality gate and a tested star schema, built with SQL and Python. "
           "Inspired by the common pattern of an operational reporting database feeding a dimensional warehouse.")
st.warning("**All data is synthetic.** No real patient, staff or hospital data is used. Names are placeholders, costs are invented, "
           "and the data contains problems that were injected on purpose so the quality checks have something to find.")

tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs(["Pipeline", "Data quality", "Star schema", "KPIs", "SQL explorer", "Design and limits"])

# ---------------------------------------------------------------- 1 pipeline
with tab1:
    st.graphviz_chart("""digraph G { rankdir=LR; bgcolor="transparent";
      node [shape=box, style="rounded,filled", fontname="Helvetica", color="#3B8FD9", fillcolor="#121C2E", fontcolor="#E6EEF7", fontsize=11];
      edge [color="#8d99ae", fontcolor="#8d99ae", fontname="Helvetica", fontsize=10];
      Source [label="Source system\\n9 tables"]; Staging [label="Staging\\nraw copy"]; DQ [label="Data-quality\\ngate", color="#e9a23b"];
      Clean [label="Clean\\nde-duplicated, standardised"]; Star [label="Star schema\\ndim_ and fact_", color="#2a9d8f"]; KPI [label="KPI views"];
      Quarantine [label="Quarantine", color="#d1495b"];
      Source -> Staging -> DQ -> Clean -> Star -> KPI; DQ -> Quarantine [label="rejected rows", color="#d1495b"]; }""")
    lc = sql("SELECT layer, SUM(rows) AS rows FROM layer_counts GROUP BY layer").set_index("layer")["rows"]
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Source rows", f"{lc['Source']:,}"); c2.metric("Staging rows", f"{lc['Staging']:,}")
    c3.metric("Clean rows", f"{lc['Clean']:,}"); c4.metric("Warehouse rows", f"{lc['Warehouse']:,}")
    c5.metric("Quarantined records", f"{lc['Quarantine']:,}")
    m = MANIFEST
    fig = go.Figure(go.Waterfall(
        orientation="v", measure=["absolute", "relative", "relative", "total"],
        x=["Procedure rows in source", "Duplicate copies removed", "Quarantined (rejected)", "Loaded into fact_procedure"],
        y=[m["procedure_rows_in_source"], -m["proc_duplicate_rows"], -SUMMARY["procedures_quarantined"], 0],
        connector=dict(line=dict(color=GREY)), increasing=dict(marker=dict(color=TEAL)), decreasing=dict(marker=dict(color=RED)),
        totals=dict(marker=dict(color=BLUE)), text=[f"{m['procedure_rows_in_source']:,}", f"-{m['proc_duplicate_rows']}",
                                                      f"-{SUMMARY['procedures_quarantined']}", f"{SUMMARY['procedures_loaded']:,}"]))
    st.plotly_chart(style(fig.update_layout(title="Every procedure row is accounted for"), 340), width="stretch")
    st.markdown(
        "**What each step does**\n"
        "1. **Staging:** an untouched copy of the source tables, stamped with the load batch.\n"
        "2. **Data-quality gate:** 20 rules written as SQL. Rules with severity *error* send the record to quarantine, "
        "rules with severity *warning* load it and repair or flag it. If a rule fails its threshold the whole load stops.\n"
        "3. **Clean:** keeps the latest copy of duplicated records, standardises codes, blanks impossible values.\n"
        "4. **Star schema:** dimensions with surrogate keys (operators as a slowly changing dimension) and fact tables.\n"
        "5. **Reconciliation:** the load only finishes if every source record is loaded, quarantined or explained, and every key resolves.")

# ---------------------------------------------------------------- 2 data quality
with tab2:
    res = sql("""SELECT r.rule_id AS Rule, r.table_name AS "Table", r.description AS Check_, r.severity AS Severity,
                        d.total_rows AS Checked, d.failed_rows AS Failed, d.failed_pct AS "Failed %", d.status AS Status, r.action_taken AS "What was done"
                 FROM dq_rule r JOIN dq_result d USING (rule_id) ORDER BY r.rule_id""").rename(columns={"Check_": "Check"})
    s = res["Status"].value_counts()
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Rules", len(res)); k2.metric("Passed", int(s.get("PASS", 0))); k3.metric("Warnings", int(s.get("WARN", 0)))
    k4.metric("Failed", int(s.get("FAIL", 0)), help="A failed rule stops the load. The count is zero here because the load completed.")
    st.dataframe(res.style.map(lambda v: {"PASS": "color:#2a9d8f", "WARN": "color:#e9a23b", "FAIL": "color:#d1495b"}.get(v, ""), subset=["Status"]),
                 hide_index=True, width="stretch")
    st.info("The generator **injected** these problems and recorded how many of each. The test suite checks that every rule finds "
            "exactly that number, so the rules are tested, not just written.")
    qd = sql("""SELECT q.rule_id AS Rule, r.description AS Reason, COUNT(*) AS Records FROM dq_quarantine q
                JOIN dq_rule r USING (rule_id) GROUP BY q.rule_id, r.description ORDER BY q.rule_id""")
    st.subheader("Quarantined records")
    st.dataframe(qd, hide_index=True, width="stretch")
    st.caption("Quarantined records are kept in `dq_quarantine` with the rule that rejected them, so they can be fixed at the source and reloaded.")

# ---------------------------------------------------------------- 3 star schema
with tab3:
    st.graphviz_chart("""digraph ER { rankdir=LR; bgcolor="transparent";
      node [shape=box, style="rounded,filled", fontname="Helvetica", fillcolor="#121C2E", fontcolor="#E6EEF7", color="#3B8FD9", fontsize=11];
      edge [color="#8d99ae", arrowsize=0.6];
      fact_procedure [color="#2a9d8f", penwidth=2]; fact_supply_usage [color="#2a9d8f"]; fact_infection_event [color="#2a9d8f"];
      dim_date -> fact_procedure; dim_patient -> fact_procedure; dim_operator -> fact_procedure; dim_procedure_type -> fact_procedure;
      dim_lab -> fact_procedure; dim_access_site -> fact_procedure; fact_procedure -> fact_supply_usage; dim_supply_item -> fact_supply_usage;
      fact_procedure -> fact_infection_event; }""")
    table = st.selectbox("Table", list(schema_docs.TABLES), index=list(schema_docs.TABLES).index("fact_procedure"))
    desc, cols = schema_docs.TABLES[table]
    st.markdown(f"**{table}.** {desc}")
    c1, c2 = st.columns([2, 3])
    c1.dataframe(pd.DataFrame({"Column": list(cols), "Description": list(cols.values())}), hide_index=True, width="stretch", height=380)
    c2.dataframe(sql(f"SELECT * FROM {table} LIMIT 12"), hide_index=True, width="stretch", height=380)
    if table == "dim_operator":
        st.caption("Slowly changing dimension (type 2): Operator 06 and 07 appear twice, as Fellow and then Attending. "
                   "Each procedure links to the version valid on its date.")

# ---------------------------------------------------------------- 4 KPIs
with tab4:
    vol = sql("SELECT * FROM kpi_monthly_volume")
    fig = go.Figure([go.Bar(name=t, x=g["year_month"], y=g["completed"], marker_color=COLORS[i % 6])
                     for i, (t, g) in enumerate(vol.groupby("procedure_type"))])
    st.plotly_chart(style(fig.update_layout(barmode="stack", title="Completed procedures per month, by type", yaxis_title="Procedures")), width="stretch")

    left, right = st.columns(2)
    d2b = sql("SELECT * FROM kpi_door_to_balloon")
    fig = go.Figure([go.Scatter(x=d2b["year_month"], y=d2b["median_d2b_min"], name="Median door-to-balloon", mode="lines+markers", line=dict(color=BLUE))])
    fig.add_hline(y=90, line_dash="dot", line_color=AMBER, annotation_text="90 min benchmark")
    left.plotly_chart(style(fig.update_layout(title="Door-to-balloon, primary PCI (STEMI)", yaxis_title="Minutes")), width="stretch")
    fig = go.Figure(go.Bar(x=d2b["year_month"], y=d2b["pct_within_90_min"], marker_color=TEAL))
    right.plotly_chart(style(fig.update_layout(title="Share within 90 minutes", yaxis_title="%", yaxis_range=[0, 100])), width="stretch")
    st.caption("The 90-minute figure is the traditional door-to-balloon benchmark. The 2013 ACCF/AHA STEMI guideline restated the goal as "
               "first-medical-contact-to-device of 90 minutes or less, and ESC guidance is stricter (60 minutes when the diagnosis is made in a "
               "PCI-capable hospital). The benchmark is a number in the view, so it is easy to change.")

    left, right = st.columns(2)
    tr = sql("SELECT * FROM kpi_room_turnover")
    fig = go.Figure([go.Scatter(x=g["year_month"], y=g["median_turnover_min"], name=lab, mode="lines+markers", line=dict(color=COLORS[i]))
                     for i, (lab, g) in enumerate(tr.groupby("lab_name"))])
    left.plotly_chart(style(fig.update_layout(title="Median room turnover by lab", yaxis_title="Minutes")), width="stretch")
    fc = sql("SELECT * FROM kpi_first_case_on_time")
    fig = go.Figure([go.Scatter(x=g["year_month"], y=g["on_time_pct"], name=lab, mode="lines+markers", line=dict(color=COLORS[i]))
                     for i, (lab, g) in enumerate(fc.groupby("lab_name"))])
    right.plotly_chart(style(fig.update_layout(title="First case starting within 10 minutes of schedule", yaxis_title="%", yaxis_range=[0, 100])), width="stretch")

    left, right = st.columns(2)
    inf = sql("SELECT * FROM kpi_infection_rate")
    right.plotly_chart(style(go.Figure(go.Bar(x=inf["procedure_type"], y=inf["events_per_1000"], marker_color=RED)).update_layout(
        title="Infection events per 1,000 completed procedures", yaxis_title="Events")), width="stretch")
    cost = sql("SELECT * FROM kpi_cost_by_category")
    fig = go.Figure([go.Bar(name=c, x=g["procedure_type"], y=g["cost_sar"]) for c, g in cost.groupby("category")])
    left.plotly_chart(style(fig.update_layout(barmode="stack", title="Supply cost by category (invented prices, SAR)", yaxis_title="SAR")), width="stretch")
    st.subheader("Operator scorecard")
    sc = sql("SELECT * FROM kpi_operator_scorecard").rename(columns={"provider_id": "Operator", "provider_name": "Name", "current_role": "Current role",
              "is_active": "Active", "procedures": "Procedures", "avg_procedure_min": "Avg minutes", "radial_pct": "Radial %", "avg_contrast_ml": "Avg contrast ml"})
    st.dataframe(sc, hide_index=True, width="stretch")
    st.caption("The Unknown operator row holds procedures whose operator code was not in the staff list. They are loaded, flagged and counted.")

# ---------------------------------------------------------------- 5 SQL explorer
with tab5:
    st.write("Query the warehouse yourself. One read-only `SELECT` (or `WITH ... SELECT`) at a time, up to 1,000 rows.")
    examples = {
        "Median door-to-balloon by month": "SELECT * FROM kpi_door_to_balloon",
        "Cases per operator version (slowly changing dimension)": """SELECT o.provider_id, o.role, o.valid_from, o.valid_to, COUNT(*) AS procedures
FROM fact_procedure f JOIN dim_operator o USING (operator_key)
GROUP BY o.provider_id, o.role, o.valid_from, o.valid_to
ORDER BY o.provider_id, o.valid_from""",
        "Radial share by procedure type": """SELECT t.procedure_type, ROUND(100.0 * SUM(a.access_site = 'Radial') / COUNT(*), 1) AS radial_pct
FROM fact_procedure f JOIN dim_procedure_type t USING (proc_type_key) JOIN dim_access_site a USING (access_site_key)
WHERE f.status = 'Completed' GROUP BY t.procedure_type""",
        "Busiest weekdays": """SELECT d.day_name, COUNT(*) AS procedures FROM fact_procedure f JOIN dim_date d USING (date_key)
WHERE f.status = 'Completed' GROUP BY d.day_name ORDER BY procedures DESC""",
        "Records flagged by data-quality rules": "SELECT rule_id, COUNT(*) AS records FROM dq_flagged GROUP BY rule_id ORDER BY rule_id"}
    pick = st.selectbox("Example queries", list(examples))
    text = st.text_area("SQL", examples[pick], height=170, key=f"sql_{pick}")
    if st.button("Run query"):
        try:
            out, truncated = run_readonly_query(WH, text)
            st.dataframe(out, hide_index=True, width="stretch")
            st.caption(f"{len(out):,} rows" + (" (first 1,000 shown)" if truncated else ""))
        except UnsafeQuery as exc:
            st.error(str(exc))

# ---------------------------------------------------------------- 6 design and limits
with tab6:
    st.markdown(
        "### Design choices\n"
        "- **Star schema** with one fact row per procedure, surrogate keys, and an `Unknown` member so a bad code never drops a fact.\n"
        "- **Slowly changing dimension (type 2) for operators**, so a procedure is linked to the role the operator held that day.\n"
        "- **Quality rules stored as data**, each with a severity, a threshold and a documented action. Errors are quarantined, not deleted.\n"
        "- **A gate that can stop the load**, and a reconciliation step that proves nothing was lost.\n"
        "- **Tested:** the tests recompute the KPIs independently in pandas, check that each rule finds exactly the injected problems, "
        "check the slowly changing dimension, and check that a run can be repeated with the same result.\n"
        "- **SQLite** keeps the project easy to run. The SQL uses standard features (CTEs, window functions) and would need only small changes "
        "for SQL Server or PostgreSQL, for example `julianday` date arithmetic and the lack of a `MEDIAN` function.\n"
        "### Limits\n"
        "- **Synthetic data.** Timings, costs and event rates are assumptions made up for the demonstration.\n"
        "- **Full refresh.** The warehouse is rebuilt on every run. A production system would load incrementally.\n"
        "- **Simplified KPI definitions.** A real programme would agree definitions (for example when the door-to-balloon clock starts) with clinicians.\n"
        "- **Generic model.** It follows a general operational-to-dimensional pattern built from public concepts. It is not a copy of any vendor's "
        "schema and uses no vendor documentation or data.")
