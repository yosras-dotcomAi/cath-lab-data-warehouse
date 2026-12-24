# Architecture

```mermaid
flowchart LR
    SRC[(Source system<br/>src_ tables)] --> STG[Staging<br/>stg_ tables]
    STG --> DQ{Data-quality<br/>gate}
    DQ -->|error rules| Q[(Quarantine)]
    DQ -->|passed or repaired| CLEAN[Clean<br/>clean_ tables]
    CLEAN --> DW[Star schema<br/>dim_ and fact_ tables]
    DW --> KPI[KPI views<br/>kpi_ views]
    KPI --> APP[Streamlit dashboard]
```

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

## Load steps

| Step | File | What happens |
|---|---|---|
| 0 | `00_schema.sql` | Control tables for the batch, run log and data-quality results |
| 1 | `01_staging.sql` | Raw copy of every source table, with the batch id |
| 2 | `02_dq_rules.sql` | Rules stored as data; `etl.py` runs them and records results |
| 3 | `03_clean.sql` | Keep the latest copy, standardise codes, repair warnings, drop quarantined records |
| 4 | `04_dimensions.sql` | Dimensions with surrogate keys, operators as a type 2 slowly changing dimension |
| 5 | `05_facts.sql` | Fact tables; turnover and first-case flags with window functions |
| 6 | `06_kpi_views.sql` | Reporting views |
| 7 | `etl.py` | Reconciliation: every source record is loaded, quarantined or explained; every key resolves |
