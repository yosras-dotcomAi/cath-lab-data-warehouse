# Cath Lab Data Warehouse: From a Messy Source System to a Tested Star Schema

> **Note on data:** Everything here is **synthetic**. No real patient, staff or hospital data is used, names are placeholders such as "Operator 01", and costs are invented. The source data also contains problems that were **injected on purpose**, so the data-quality checks have something real to find.

**Live dashboard:** [Open the Streamlit dashboard](https://cath-lab-data-warehouse-lwmqqbfz2ogzgbexk2vpcf.streamlit.app/)

## The problem

A dashboard built straight on an operational system shows whatever is in it: duplicate patients, procedures that end before they start, codes spelled five ways, records pointing at people who do not exist. This project builds the layer in between: a warehouse that **finds the problems, handles each one in a documented way, proves that nothing was lost, and then answers questions** such as door-to-balloon time and room turnover.

It is written in SQL and Python, follows the common pattern of an operational reporting database feeding a dimensional warehouse, and is covered by **86 automated tests**.

## How it works

```mermaid
flowchart LR
    SRC[(Source system)] --> STG[Staging<br/>raw copy]
    STG --> DQ{{Data-quality gate<br/>20 rules}}
    DQ -->|error rules| Q[(Quarantine)]
    DQ -->|passed or repaired| CLEAN[Clean]
    CLEAN --> DW[Star schema]
    DW --> KPI[KPI views]
    KPI --> APP[Dashboard]
```

| Layer | What it holds | Rows in this build |
|---|---|---|
| Source | 9 operational tables as a hospital system might hold them | 44039 |
| Staging | An untouched copy, stamped with the load batch | 44039 |
| Clean | Latest copy of each record, standardised codes, repaired warnings | 43439 |
| Star schema | 7 dimensions and 3 fact tables | 38943 |
| Quarantine | Records rejected by `error` rules, with the rule that rejected them | 68 |

### Every record is accounted for

Of 4,978 procedure rows in the source, 25 were duplicate copies, 60 were rejected, and **4,893** were loaded (4,764 completed and 129 cancelled). The load only finishes if this adds up and every foreign key resolves; otherwise it stops.

## Data quality

Twenty rules are stored **as data** (`sql/02_dq_rules.sql`), each with a severity, a failure threshold and a documented action. `error` rules quarantine the record; `warning` rules load it and repair or flag it. If a rule exceeds its threshold the whole load stops and the failing result is kept for the report.

| Rule | Check | Severity | Found | Status |
|---|---|---|---|---|
| `ENC01` | Discharge is before admission | warning | 0 of 4,953 | PASS |
| `INF01` | Infection event refers to a procedure that does not exist | error | 8 of 68 | WARN |
| `PAT01` | Patient appears more than once (several versions of the record) | warning | 40 of 3,900 | WARN |
| `PAT02` | Birth date is missing | warning | 18 of 3,900 | WARN |
| `PAT03` | Birth date is in the future (after the data cut-off) | warning | 12 of 3,900 | WARN |
| `PAT04` | Sex is recorded in a non-standard spelling (Male, f, ...) | warning | 300 of 3,900 | WARN |
| `PAT05` | Sex is unknown or blank | warning | 20 of 3,900 | WARN |
| `PRC01` | Procedure loaded more than once | warning | 25 of 4,953 | WARN |
| `PRC02` | Procedure ends before it starts | error | 25 of 4,953 | WARN |
| `PRC03` | Completed procedure has no start time | error | 20 of 4,953 | WARN |
| `PRC04` | Procedure refers to a patient that does not exist | error | 15 of 4,953 | WARN |
| `PRC05` | Procedure refers to an operator that does not exist | warning | 10 of 4,953 | WARN |
| `PRC06` | Contrast volume outside 0 to 600 ml | warning | 12 of 4,953 | WARN |
| `PRC07` | First device time is before the ED arrival time (STEMI) | warning | 10 of 4,953 | WARN |
| `PRC08` | Access site recorded in a non-standard spelling | warning | 150 of 4,953 | WARN |
| `PRC09` | Procedure type code is not in the reference table | error | 0 of 4,953 | PASS |
| `PRC10` | Lab id is not in the reference table | error | 0 of 4,953 | PASS |
| `SUP01` | Supply usage refers to a procedure that does not exist | error | 0 of 30,072 | PASS |
| `SUP02` | Supply quantity is zero or negative | error | 0 of 30,072 | PASS |
| `SUP03` | Supply item code is not in the reference table | error | 0 of 30,072 | PASS |

The generator records how many problems of each kind it injected, and **a test checks that every rule finds exactly that number**.

## Star schema

```mermaid
erDiagram
    fact_procedure }o--|| dim_date : date_key
    fact_procedure }o--|| dim_patient : patient_key
    fact_procedure }o--|| dim_operator : operator_key
    fact_procedure }o--|| dim_procedure_type : proc_type_key
    fact_procedure }o--|| dim_lab : lab_key
    fact_procedure }o--|| dim_access_site : access_site_key
    fact_supply_usage }o--|| fact_procedure : procedure_key
    fact_supply_usage }o--|| dim_supply_item : item_key
    fact_infection_event }o--|| fact_procedure : procedure_key
```

- **Grain:** one row per booked procedure in `fact_procedure`, one per procedure and item in `fact_supply_usage`, one per event in `fact_infection_event`.
- **Operators are a slowly changing dimension (type 2).** Operator 06 and 07 are Fellows until 1 July and Attendings after; each procedure links to the version valid on its date. Operator 05 leaves on 1 October.
- **An `Unknown` member** (key -1) means a bad operator code never drops a fact.
- Every column is described in [`docs/data_dictionary.md`](docs/data_dictionary.md), and a test fails if a column is added without a description.

## SQL techniques used

CTEs and **recursive CTEs** (the date dimension), **window functions** (`ROW_NUMBER` to keep the latest copy, `LAG` for room turnover, `LEAD` for the validity windows of the slowly changing dimension, ranked first-case flags), correlated subqueries, conditional aggregation, views, indexes, and **median and 90th percentile built from window functions** because SQLite has no such functions.

## What the KPIs look like (synthetic data, not findings)

| Procedure type | Completed | Infection events per 1,000 | Average supply cost (SAR) | Average stay (days) |
|---|---|---|---|---|
| Diagnostic coronary angiography | 2,197 | 8.6 | 924 | 0.79 |
| Elective PCI | 1,534 | 17.6 | 8,413 | 0.83 |
| Other cardiac procedure | 609 | 6.6 | 910 | 0.81 |
| Primary PCI (STEMI) | 424 | 21.2 | 8,414 | 3.63 |

- **Door-to-balloon (primary PCI):** median 59 minutes, 88% within 90 minutes.
- **First scheduled case starting within 10 minutes:** 61.7%.
- **Average room turnover:** 22.4 minutes.

The 90-minute figure is the traditional door-to-balloon benchmark. The 2013 ACCF/AHA STEMI guideline restated the system goal as first-medical-contact-to-device of 90 minutes or less ([AHA commentary](https://professional.heart.org/en/science-news/2013-guideline-for-the-management-of-st-elevation-myocardial-infarction/commentary)), and European guidance is stricter for patients diagnosed in a PCI-capable hospital ([overview](https://pmc.ncbi.nlm.nih.gov/articles/PMC11312358)). The benchmark is a single number in the view, so it is easy to change. The distributions here are assumptions made up for the demonstration.

## How it is tested

- **Data quality:** each rule finds exactly the injected number of problems; rules that should pass, pass; only `error` rules quarantine.
- **Reconciliation:** every procedure is loaded or quarantined; child records of rejected procedures are not loaded; staging equals the source.
- **Model integrity:** unique grain, no orphan keys, complete date dimension, standardised codes, latest patient version wins, repaired values are blanked.
- **Slowly changing dimension:** no overlapping windows, one current row per operator, and every fact uses the version valid on its date.
- **KPIs:** every view is recomputed independently in pandas and compared.
- **Pipeline behaviour:** a run can be repeated with the same result, a failing rule stops the load, a broken key is caught by reconciliation, and the generator is deterministic.
- **Documentation:** every column is described, and the data dictionary matches the code.
- **SQL explorer:** only a single read-only `SELECT` is accepted, results are capped, and runaway queries are stopped.

During development I also broke the SQL on purpose in three ways (an off-by-one in a KPI, keeping the oldest patient version, a boundary error in the slowly changing dimension) to confirm the tests catch each one.

## Dashboard

The [live dashboard](https://cath-lab-data-warehouse-lwmqqbfz2ogzgbexk2vpcf.streamlit.app/) (`app.py`) is a Streamlit dashboard with six tabs: the pipeline, data quality, the star schema (with the dictionary and sample rows), KPIs, a read-only SQL explorer, and design and limits. It builds the warehouse from the synthetic source data when it starts.

## How to run

```
pip install -r requirements.txt
python generate_source_data.py   # writes data/source.db and data/injected_issues.json
python etl.py                    # writes data/warehouse.db and prints the data-quality results
pip install pytest && python -m pytest
streamlit run app.py
```

## Files

| File | Purpose |
|---|---|
| `generate_source_data.py` | Builds the synthetic source system and injects known problems |
| `etl.py` | Runs the pipeline: load, data-quality gate, reconciliation |
| `sql/00_schema.sql` to `sql/06_kpi_views.sql` | Each step of the warehouse build |
| `schema_docs.py` | Descriptions of every column; writes the data dictionary |
| `query_guard.py` | Keeps the dashboard's SQL explorer read-only |
| `app.py` | Streamlit dashboard |
| `docs/` | Data dictionary and architecture diagrams |
| `test_warehouse.py`, `test_query_guard.py`, `test_app.py` | The test suite |

## Limitations

- **Synthetic data.** Timings, costs and event rates are made-up assumptions.
- **Full refresh.** The warehouse is rebuilt on every run. A production system would load incrementally.
- **Simplified definitions.** Real KPIs need definitions agreed with clinicians, for example when the door-to-balloon clock starts.
- **Generic model.** It follows a general operational-to-dimensional pattern built from public concepts. It does not copy any vendor's schema and uses no vendor documentation or data.
- **SQLite** keeps the project easy to run. Moving to SQL Server or PostgreSQL needs small changes, for example date arithmetic and a native median.

## Author

**Yosra El Nagar**, Cath Lab Head Nurse moving into Healthcare Data Analytics. [LinkedIn](https://www.linkedin.com/in/yosra-nagar-9a6862118/)
