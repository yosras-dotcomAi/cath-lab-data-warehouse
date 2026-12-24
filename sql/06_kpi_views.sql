-- 06_kpi_views.sql: reporting views on top of the star schema. SQLite has no MEDIAN or PERCENTILE function, so the
-- median and 90th percentile are computed with ROW_NUMBER and COUNT window functions (nearest-rank method).

-- monthly volume by procedure type, with the cancellation rate
CREATE VIEW kpi_monthly_volume AS
SELECT d.year_month, t.procedure_type,
       COUNT(*)                                                          AS booked,
       SUM(f.status = 'Completed')                                       AS completed,
       SUM(f.status = 'Cancelled')                                       AS cancelled,
       ROUND(100.0 * SUM(f.status = 'Cancelled') / COUNT(*), 1)          AS cancel_rate_pct
FROM fact_procedure f
JOIN dim_date d           ON d.date_key = f.date_key
JOIN dim_procedure_type t ON t.proc_type_key = f.proc_type_key
GROUP BY d.year_month, t.procedure_type;

-- door-to-balloon time for primary PCI (STEMI): median and share within 90 minutes
CREATE VIEW kpi_door_to_balloon AS
WITH ranked AS (
    SELECT d.year_month, f.d2b_min,
           ROW_NUMBER() OVER (PARTITION BY d.year_month ORDER BY f.d2b_min) AS rn,
           COUNT(*)     OVER (PARTITION BY d.year_month)                    AS n
    FROM fact_procedure f
    JOIN dim_date d ON d.date_key = f.date_key
    WHERE f.d2b_min IS NOT NULL
)
SELECT year_month,
       COUNT(*)                                                                AS cases,
       ROUND(AVG(CASE WHEN rn IN ((n + 1) / 2, (n + 2) / 2) THEN d2b_min END), 1) AS median_d2b_min,
       ROUND(100.0 * SUM(d2b_min <= 90) / COUNT(*), 1)                         AS pct_within_90_min
FROM ranked
GROUP BY year_month;

-- room turnover by lab and month (gaps over 90 minutes are idle time, not turnover)
CREATE VIEW kpi_room_turnover AS
WITH ranked AS (
    SELECT d.year_month, l.lab_name, f.turnover_min,
           ROW_NUMBER() OVER (PARTITION BY d.year_month, l.lab_name ORDER BY f.turnover_min) AS rn,
           COUNT(*)     OVER (PARTITION BY d.year_month, l.lab_name)                        AS n
    FROM fact_procedure f
    JOIN dim_date d ON d.date_key = f.date_key
    JOIN dim_lab l  ON l.lab_key = f.lab_key
    WHERE f.turnover_min IS NOT NULL AND f.turnover_min BETWEEN 0 AND 90
)
SELECT year_month, lab_name,
       COUNT(*)                                                                    AS turnovers,
       ROUND(AVG(turnover_min), 1)                                                 AS avg_turnover_min,
       ROUND(AVG(CASE WHEN rn IN ((n + 1) / 2, (n + 2) / 2) THEN turnover_min END), 1) AS median_turnover_min,
       MIN(CASE WHEN rn >= CAST(0.9 * n AS INTEGER) + (0.9 * n > CAST(0.9 * n AS INTEGER)) THEN turnover_min END) AS p90_turnover_min
FROM ranked
GROUP BY year_month, lab_name;

-- first scheduled case of the day starting within 10 minutes of its scheduled time
CREATE VIEW kpi_first_case_on_time AS
SELECT d.year_month, l.lab_name,
       COUNT(*)                                                   AS first_cases,
       SUM(f.start_delay_min <= 10)                               AS on_time,
       ROUND(100.0 * SUM(f.start_delay_min <= 10) / COUNT(*), 1)  AS on_time_pct,
       ROUND(AVG(f.start_delay_min), 1)                           AS avg_delay_min
FROM fact_procedure f
JOIN dim_date d ON d.date_key = f.date_key
JOIN dim_lab l  ON l.lab_key = f.lab_key
WHERE f.is_first_scheduled_case = 1 AND f.status = 'Completed'
GROUP BY d.year_month, l.lab_name;

-- one row per operator (not per role version), with the current role
CREATE VIEW kpi_operator_scorecard AS
SELECT o.provider_id, cur.provider_name, cur.role AS current_role, cur.is_active,
       COUNT(*)                                                    AS procedures,
       ROUND(AVG(f.procedure_min), 1)                              AS avg_procedure_min,
       ROUND(100.0 * SUM(a.access_site = 'Radial') / COUNT(*), 1)  AS radial_pct,
       ROUND(AVG(f.contrast_ml), 0)                                AS avg_contrast_ml
FROM fact_procedure f
JOIN dim_operator o      ON o.operator_key = f.operator_key
JOIN dim_operator cur    ON cur.provider_id = o.provider_id AND cur.is_current = 1
JOIN dim_access_site a   ON a.access_site_key = f.access_site_key
WHERE f.status = 'Completed'
GROUP BY o.provider_id, cur.provider_name, cur.role, cur.is_active;

-- infection events per 1,000 completed procedures, by procedure type
CREATE VIEW kpi_infection_rate AS
WITH done AS (
    SELECT t.procedure_type, COUNT(*) AS procedures
    FROM fact_procedure f JOIN dim_procedure_type t ON t.proc_type_key = f.proc_type_key
    WHERE f.status = 'Completed'
    GROUP BY t.procedure_type
),
ev AS (
    SELECT t.procedure_type,
           SUM(e.event_type = 'Suspected') AS suspected,
           SUM(e.event_type = 'Confirmed') AS confirmed
    FROM fact_infection_event e
    JOIN fact_procedure f      ON f.procedure_key = e.procedure_key
    JOIN dim_procedure_type t  ON t.proc_type_key = f.proc_type_key
    GROUP BY t.procedure_type
)
SELECT done.procedure_type, done.procedures,
       COALESCE(ev.suspected, 0) AS suspected_events,
       COALESCE(ev.confirmed, 0) AS confirmed_events,
       ROUND(1000.0 * (COALESCE(ev.suspected, 0) + COALESCE(ev.confirmed, 0)) / done.procedures, 1) AS events_per_1000
FROM done LEFT JOIN ev USING (procedure_type);

-- supply cost per completed procedure, by type
CREATE VIEW kpi_cost_per_case AS
SELECT t.procedure_type,
       COUNT(*)                          AS procedures,
       ROUND(AVG(f.supply_cost_sar), 0)  AS avg_supply_cost_sar,
       ROUND(AVG(f.los_days), 2)         AS avg_los_days
FROM fact_procedure f JOIN dim_procedure_type t ON t.proc_type_key = f.proc_type_key
WHERE f.status = 'Completed'
GROUP BY t.procedure_type;

CREATE VIEW kpi_cost_by_category AS
SELECT t.procedure_type, i.category, ROUND(SUM(u.cost_sar), 0) AS cost_sar
FROM fact_supply_usage u
JOIN fact_procedure f      ON f.procedure_key = u.procedure_key
JOIN dim_procedure_type t  ON t.proc_type_key = f.proc_type_key
JOIN dim_supply_item i     ON i.item_key = u.item_key
GROUP BY t.procedure_type, i.category;
