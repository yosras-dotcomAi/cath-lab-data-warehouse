-- 01_staging.sql: raw copy of the source tables with load metadata. Nothing is changed or removed here.

CREATE TABLE stg_patient        AS SELECT s.*, (SELECT batch_id FROM etl_batch) AS load_batch_id FROM src.src_patient s;
CREATE TABLE stg_provider       AS SELECT s.*, (SELECT batch_id FROM etl_batch) AS load_batch_id FROM src.src_provider s;
CREATE TABLE stg_lab            AS SELECT s.*, (SELECT batch_id FROM etl_batch) AS load_batch_id FROM src.src_lab s;
CREATE TABLE stg_procedure_type AS SELECT s.*, (SELECT batch_id FROM etl_batch) AS load_batch_id FROM src.src_procedure_type s;
CREATE TABLE stg_encounter      AS SELECT s.*, (SELECT batch_id FROM etl_batch) AS load_batch_id FROM src.src_encounter s;
CREATE TABLE stg_procedure      AS SELECT s.*, (SELECT batch_id FROM etl_batch) AS load_batch_id FROM src.src_procedure s;
CREATE TABLE stg_infection_event AS SELECT s.*, (SELECT batch_id FROM etl_batch) AS load_batch_id FROM src.src_infection_event s;
CREATE TABLE stg_supply_item    AS SELECT s.*, (SELECT batch_id FROM etl_batch) AS load_batch_id FROM src.src_supply_item s;
CREATE TABLE stg_supply_usage   AS SELECT s.*, (SELECT batch_id FROM etl_batch) AS load_batch_id FROM src.src_supply_usage s;
