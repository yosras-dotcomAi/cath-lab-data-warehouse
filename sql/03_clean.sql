-- 03_clean.sql: standardise, de-duplicate and remove the records that the 'error' rules sent to quarantine.
-- Warnings are repaired here using the flags recorded in dq_flagged.

-- patients: keep the latest version of each patient, standardise sex, blank out impossible birth dates
CREATE TABLE clean_patient AS
WITH ranked AS (
    SELECT p.*, ROW_NUMBER() OVER (PARTITION BY patient_id ORDER BY src_updated_ts DESC) AS rn
    FROM stg_patient p
)
SELECT patient_id,
       CASE WHEN lower(sex) IN ('m', 'male')   THEN 'M'
            WHEN lower(sex) IN ('f', 'female') THEN 'F'
            ELSE 'U' END AS sex,
       CASE WHEN birth_date IS NULL OR birth_date > (SELECT as_of_date FROM etl_batch) THEN NULL
            ELSE birth_date END AS birth_date
FROM ranked
WHERE rn = 1;

-- procedures: keep the latest copy, repair warnings, drop quarantined procedures
CREATE TABLE clean_procedure AS
WITH ranked AS (
    SELECT p.*, ROW_NUMBER() OVER (PARTITION BY procedure_id ORDER BY src_updated_ts DESC) AS rn
    FROM stg_procedure p
),
latest AS (SELECT * FROM ranked WHERE rn = 1)
SELECT l.procedure_id, l.encounter_id, l.patient_id, l.proc_type_code, l.lab_id,
       CASE WHEN l.procedure_id IN (SELECT record_key FROM dq_flagged WHERE rule_id = 'PRC05') THEN 'UNKNOWN'
            ELSE l.operator_id END AS operator_id,
       l.status, l.scheduled_start_ts, l.ed_arrival_ts, l.in_room_ts, l.start_ts,
       CASE WHEN l.procedure_id IN (SELECT record_key FROM dq_flagged WHERE rule_id = 'PRC07') THEN NULL
            ELSE l.first_device_ts END AS first_device_ts,
       l.end_ts, l.out_room_ts,
       CASE WHEN lower(l.access_site) IN ('radial', 'rad')   THEN 'Radial'
            WHEN lower(l.access_site) IN ('femoral', 'fem')  THEN 'Femoral'
            ELSE NULL END AS access_site,
       CASE WHEN l.procedure_id IN (SELECT record_key FROM dq_flagged WHERE rule_id = 'PRC06') THEN NULL
            ELSE l.contrast_ml END AS contrast_ml
FROM latest l
WHERE l.procedure_id NOT IN (SELECT record_key FROM dq_quarantine WHERE source_table = 'stg_procedure');

-- encounters that belong to a kept procedure
CREATE TABLE clean_encounter AS
SELECT e.encounter_id, e.patient_id, e.admit_ts,
       CASE WHEN e.discharge_ts < e.admit_ts THEN NULL ELSE e.discharge_ts END AS discharge_ts,
       e.admission_source
FROM stg_encounter e
WHERE e.encounter_id IN (SELECT encounter_id FROM clean_procedure);

-- child records are kept only if their procedure was kept
CREATE TABLE clean_infection_event AS
SELECT event_id, procedure_id, event_ts, event_type
FROM stg_infection_event
WHERE event_id NOT IN (SELECT record_key FROM dq_quarantine WHERE source_table = 'stg_infection_event')
  AND procedure_id IN (SELECT procedure_id FROM clean_procedure);

CREATE TABLE clean_supply_usage AS
SELECT usage_id, procedure_id, item_code, quantity
FROM stg_supply_usage
WHERE usage_id NOT IN (SELECT record_key FROM dq_quarantine WHERE source_table = 'stg_supply_usage')
  AND procedure_id IN (SELECT procedure_id FROM clean_procedure);
