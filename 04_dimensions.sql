-- 04_dimensions.sql: dimension tables of the star schema. Surrogate keys are assigned here.

CREATE TABLE dim_date AS
WITH RECURSIVE d(dt) AS (
    SELECT (SELECT date_start FROM etl_batch)
    UNION ALL
    SELECT date(dt, '+1 day') FROM d WHERE dt < (SELECT date_end FROM etl_batch)
)
SELECT CAST(strftime('%Y%m%d', dt) AS INTEGER) AS date_key,
       dt                                       AS full_date,
       CAST(strftime('%Y', dt) AS INTEGER)      AS year,
       (CAST(strftime('%m', dt) AS INTEGER) - 1) / 3 + 1 AS quarter,
       strftime('%Y-%m', dt)                    AS year_month,
       CASE strftime('%w', dt) WHEN '0' THEN 'Sunday' WHEN '1' THEN 'Monday' WHEN '2' THEN 'Tuesday'
            WHEN '3' THEN 'Wednesday' WHEN '4' THEN 'Thursday' WHEN '5' THEN 'Friday' ELSE 'Saturday' END AS day_name,
       CASE WHEN strftime('%w', dt) IN ('5', '6') THEN 1 ELSE 0 END AS is_weekend   -- Friday and Saturday
FROM d;

CREATE TABLE dim_patient AS
SELECT ROW_NUMBER() OVER (ORDER BY patient_id) AS patient_key,
       patient_id,
       CASE sex WHEN 'M' THEN 'Male' WHEN 'F' THEN 'Female' ELSE 'Unknown' END AS sex,
       birth_date
FROM clean_patient;

-- operators: a slowly changing dimension (type 2). Each change of role or status creates a new row.
CREATE TABLE dim_operator AS
WITH versions AS (
    SELECT provider_id, provider_name, role, is_active, effective_from,
           LEAD(effective_from) OVER (PARTITION BY provider_id ORDER BY effective_from) AS next_from
    FROM stg_provider
)
SELECT ROW_NUMBER() OVER (ORDER BY provider_id, effective_from) AS operator_key,
       provider_id, provider_name, role, is_active,
       effective_from                    AS valid_from,
       COALESCE(next_from, '9999-12-31') AS valid_to,        -- valid_to is exclusive
       CASE WHEN next_from IS NULL THEN 1 ELSE 0 END AS is_current
FROM versions
UNION ALL
SELECT -1, 'UNKNOWN', 'Unknown operator', 'Unknown', 0, '1900-01-01', '9999-12-31', 1;

CREATE TABLE dim_procedure_type AS
SELECT ROW_NUMBER() OVER (ORDER BY code) AS proc_type_key, code AS proc_type_code, description AS procedure_type, category
FROM stg_procedure_type;

CREATE TABLE dim_lab AS
SELECT ROW_NUMBER() OVER (ORDER BY lab_id) AS lab_key, lab_id, lab_name, room_type
FROM stg_lab;

CREATE TABLE dim_access_site AS
SELECT 1 AS access_site_key, 'Radial' AS access_site
UNION ALL SELECT 2, 'Femoral'
UNION ALL SELECT -1, 'Not recorded';

CREATE TABLE dim_supply_item AS
SELECT ROW_NUMBER() OVER (ORDER BY item_code) AS item_key, item_code, item_name, category, unit_cost_sar
FROM stg_supply_item;
