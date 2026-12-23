-- 00_schema.sql: control tables. Everything else is built in the later steps.
-- Layers:  src (source system, attached read-only)  ->  stg_ (raw copy)  ->  clean_ (standardised, de-duplicated)
--          ->  dim_ / fact_ (star schema)  ->  kpi_ (views for reporting)

CREATE TABLE etl_batch (
    batch_id    INTEGER PRIMARY KEY,
    started_at  TEXT NOT NULL,
    as_of_date  TEXT NOT NULL,      -- data is complete up to this date; later birth dates are impossible
    date_start  TEXT NOT NULL,      -- first date in dim_date
    date_end    TEXT NOT NULL       -- last date in dim_date
);

CREATE TABLE etl_run_log (
    step          TEXT NOT NULL,
    detail        TEXT,
    rows_affected INTEGER,
    seconds       REAL
);

-- data-quality framework
CREATE TABLE dq_rule (
    rule_id       TEXT PRIMARY KEY,
    table_name    TEXT NOT NULL,
    key_column    TEXT NOT NULL,     -- the column that identifies a record in table_name
    severity      TEXT NOT NULL CHECK (severity IN ('error', 'warning')),   -- error: reject the row; warning: load it and fix or flag
    max_fail_pct  REAL NOT NULL,     -- above this share of records the rule FAILS
    description   TEXT NOT NULL,
    action_taken  TEXT NOT NULL,
    failing_sql   TEXT NOT NULL      -- returns the record_key of every failing record
);

CREATE TABLE dq_result (
    rule_id      TEXT NOT NULL,
    table_name   TEXT NOT NULL,
    severity     TEXT NOT NULL,
    total_rows   INTEGER NOT NULL,   -- distinct records checked
    failed_rows  INTEGER NOT NULL,
    failed_pct   REAL NOT NULL,
    status       TEXT NOT NULL CHECK (status IN ('PASS', 'WARN', 'FAIL'))
);

CREATE TABLE dq_flagged (            -- every record that failed a rule, error or warning
    rule_id     TEXT NOT NULL,
    table_name  TEXT NOT NULL,
    record_key  TEXT NOT NULL
);

CREATE TABLE dq_quarantine (         -- records rejected from the warehouse (rules with severity = error)
    source_table TEXT NOT NULL,
    record_key   TEXT NOT NULL,
    rule_id      TEXT NOT NULL,
    reason       TEXT NOT NULL
);
