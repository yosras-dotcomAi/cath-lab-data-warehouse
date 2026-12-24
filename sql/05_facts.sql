-- 05_facts.sql: fact tables. One row per procedure (fact_procedure), per procedure and supply item (fact_supply_usage)
-- and per infection event (fact_infection_event).

CREATE TABLE fact_procedure AS
WITH base AS (
    SELECT p.procedure_id, p.patient_id, p.operator_id, p.proc_type_code, p.lab_id, p.status, p.access_site,
           p.scheduled_start_ts, p.ed_arrival_ts, p.in_room_ts, p.start_ts, p.first_device_ts, p.end_ts,
           p.out_room_ts, p.contrast_ml, e.admit_ts, e.discharge_ts, e.admission_source,
           date(COALESCE(p.start_ts, p.scheduled_start_ts)) AS proc_date
    FROM clean_procedure p
    JOIN clean_encounter e ON e.encounter_id = p.encounter_id
),
completed AS (SELECT * FROM base WHERE status = 'Completed'),
win AS (
    -- turnover: time from the previous patient leaving the room to this one entering, same lab and day
    SELECT procedure_id,
           ROUND((julianday(in_room_ts) - julianday(LAG(out_room_ts) OVER w)) * 1440, 1) AS turnover_min,
           CASE WHEN scheduled_start_ts IS NOT NULL
                THEN ROW_NUMBER() OVER (PARTITION BY lab_id, proc_date, scheduled_start_ts IS NOT NULL ORDER BY scheduled_start_ts)
           END AS sched_rank
    FROM completed
    WINDOW w AS (PARTITION BY lab_id, proc_date ORDER BY in_room_ts)
)
SELECT ROW_NUMBER() OVER (ORDER BY b.procedure_id)                       AS procedure_key,
       b.procedure_id,
       CAST(strftime('%Y%m%d', b.proc_date) AS INTEGER)                  AS date_key,
       dp.patient_key,
       COALESCE(op.operator_key, -1)                                     AS operator_key,
       pt.proc_type_key,
       lb.lab_key,
       COALESCE(ac.access_site_key, -1)                                  AS access_site_key,
       b.status,
       b.admission_source,
       b.scheduled_start_ts, b.ed_arrival_ts, b.in_room_ts, b.start_ts, b.first_device_ts, b.end_ts, b.out_room_ts,
       ROUND((julianday(b.start_ts) - julianday(b.in_room_ts)) * 1440, 1)   AS prep_min,
       ROUND((julianday(b.end_ts) - julianday(b.start_ts)) * 1440, 1)       AS procedure_min,
       ROUND((julianday(b.out_room_ts) - julianday(b.end_ts)) * 1440, 1)    AS recovery_min,
       ROUND((julianday(b.out_room_ts) - julianday(b.in_room_ts)) * 1440, 1) AS room_min,
       CASE WHEN b.scheduled_start_ts IS NOT NULL AND b.status = 'Completed'
            THEN ROUND((julianday(b.start_ts) - julianday(b.scheduled_start_ts)) * 1440, 1) END AS start_delay_min,
       CASE WHEN b.proc_type_code = 'PCI_STEMI' AND b.ed_arrival_ts IS NOT NULL AND b.first_device_ts IS NOT NULL
            THEN ROUND((julianday(b.first_device_ts) - julianday(b.ed_arrival_ts)) * 1440, 1) END AS d2b_min,
       w.turnover_min,
       CASE WHEN w.sched_rank = 1 THEN 1 ELSE 0 END                      AS is_first_scheduled_case,
       b.contrast_ml,
       CASE WHEN dp.birth_date IS NOT NULL
            THEN CAST((julianday(b.proc_date) - julianday(dp.birth_date)) / 365.25 AS INTEGER) END AS age_at_procedure,
       CASE WHEN b.discharge_ts IS NOT NULL AND b.status = 'Completed'
            THEN ROUND(julianday(b.discharge_ts) - julianday(b.admit_ts), 2) END AS los_days,
       (SELECT ROUND(SUM(u.quantity * i.unit_cost_sar), 2)
        FROM clean_supply_usage u JOIN dim_supply_item i ON i.item_code = u.item_code
        WHERE u.procedure_id = b.procedure_id)                           AS supply_cost_sar,
       (SELECT COUNT(*) FROM dq_flagged f
        WHERE f.table_name = 'stg_procedure' AND f.record_key = b.procedure_id) AS dq_flag_count
FROM base b
JOIN dim_patient dp        ON dp.patient_id = b.patient_id
JOIN dim_procedure_type pt ON pt.proc_type_code = b.proc_type_code
JOIN dim_lab lb            ON lb.lab_id = b.lab_id
LEFT JOIN dim_operator op  ON op.provider_id = b.operator_id AND b.proc_date >= op.valid_from AND b.proc_date < op.valid_to
LEFT JOIN dim_access_site ac ON ac.access_site = b.access_site
LEFT JOIN win w            ON w.procedure_id = b.procedure_id;

CREATE TABLE fact_supply_usage AS
SELECT ROW_NUMBER() OVER (ORDER BY u.usage_id) AS usage_key,
       fp.procedure_key, i.item_key, fp.date_key, u.quantity,
       ROUND(u.quantity * i.unit_cost_sar, 2) AS cost_sar
FROM clean_supply_usage u
JOIN fact_procedure fp  ON fp.procedure_id = u.procedure_id
JOIN dim_supply_item i  ON i.item_code = u.item_code;

CREATE TABLE fact_infection_event AS
SELECT ROW_NUMBER() OVER (ORDER BY ev.event_id) AS event_key,
       fp.procedure_key,
       CAST(strftime('%Y%m%d', ev.event_ts) AS INTEGER) AS date_key,
       ev.event_type,
       CAST(julianday(date(ev.event_ts)) - julianday(date(fp.end_ts)) AS INTEGER) AS days_after_procedure
FROM clean_infection_event ev
JOIN fact_procedure fp ON fp.procedure_id = ev.procedure_id;

CREATE UNIQUE INDEX ix_fact_procedure_id    ON fact_procedure (procedure_id);
CREATE INDEX ix_fact_procedure_date         ON fact_procedure (date_key);
CREATE INDEX ix_fact_procedure_lab_date     ON fact_procedure (lab_key, date_key);
CREATE INDEX ix_fact_supply_procedure       ON fact_supply_usage (procedure_key);
CREATE INDEX ix_fact_infection_procedure    ON fact_infection_event (procedure_key);
