"""Business descriptions for every table and column of the star schema. A test checks that nothing is undocumented,
and `python schema_docs.py` writes docs/data_dictionary.md from this file."""

from __future__ import annotations

from pathlib import Path

TABLES = {
    "dim_date": ("One row per calendar day. Weekend is Friday and Saturday.", {
        "date_key": "Surrogate key in the form YYYYMMDD.", "full_date": "Calendar date.", "year": "Calendar year.",
        "quarter": "Calendar quarter, 1 to 4.", "year_month": "Year and month, for example 2025-03.",
        "day_name": "Name of the weekday.", "is_weekend": "1 for Friday and Saturday, otherwise 0."}),
    "dim_patient": ("One row per patient (synthetic identifiers only, no names).", {
        "patient_key": "Surrogate key.", "patient_id": "Source patient identifier.",
        "sex": "Male, Female or Unknown, after standardising the source codes.",
        "birth_date": "Date of birth, empty when missing or impossible in the source."}),
    "dim_operator": ("Operators as a slowly changing dimension (type 2): a new row each time the role or status changes.", {
        "operator_key": "Surrogate key of this version of the operator. -1 is the Unknown operator.",
        "provider_id": "Source operator identifier (the natural key).", "provider_name": "Placeholder name.",
        "role": "Role during this version, for example Fellow or Attending.",
        "is_active": "1 if the operator is working during this version.",
        "valid_from": "First date this version applies.", "valid_to": "First date it no longer applies (exclusive).",
        "is_current": "1 for the latest version of the operator."}),
    "dim_procedure_type": ("Procedure types.", {
        "proc_type_key": "Surrogate key.", "proc_type_code": "Source code, for example PCI_STEMI.",
        "procedure_type": "Description of the procedure type.", "category": "Diagnostic, Intervention or Other."}),
    "dim_lab": ("Catheterisation rooms.", {
        "lab_key": "Surrogate key.", "lab_id": "Source lab identifier.", "lab_name": "Name of the lab.",
        "room_type": "Standard or Hybrid."}),
    "dim_access_site": ("Arterial access site. -1 means the site was not recorded (for example cancelled cases).", {
        "access_site_key": "Surrogate key.", "access_site": "Radial, Femoral or Not recorded."}),
    "dim_supply_item": ("Consumable items used in procedures. Unit costs are invented for this project.", {
        "item_key": "Surrogate key.", "item_code": "Source item code.", "item_name": "Item name.",
        "category": "Item category, for example Stents.", "unit_cost_sar": "Invented unit cost in Saudi riyals."}),
    "fact_procedure": ("One row per booked procedure: completed or cancelled. Quarantined records are not loaded.", {
        "procedure_key": "Surrogate key.", "procedure_id": "Source procedure identifier (degenerate dimension, unique).",
        "date_key": "Date of the procedure (the scheduled date for cancelled cases).", "patient_key": "Link to dim_patient.",
        "operator_key": "Link to dim_operator: the operator version valid on the procedure date.",
        "proc_type_key": "Link to dim_procedure_type.", "lab_key": "Link to dim_lab.", "access_site_key": "Link to dim_access_site.",
        "status": "Completed or Cancelled.", "admission_source": "Emergency or Elective admission.",
        "scheduled_start_ts": "Scheduled start (empty for emergency cases).", "ed_arrival_ts": "Emergency department arrival (STEMI).",
        "in_room_ts": "Patient entered the room.", "start_ts": "Procedure start.",
        "first_device_ts": "First device activation (STEMI), empty when the source value was impossible.",
        "end_ts": "Procedure end.", "out_room_ts": "Patient left the room.",
        "prep_min": "Minutes from entering the room to procedure start.", "procedure_min": "Minutes from start to end.",
        "recovery_min": "Minutes from procedure end to leaving the room.", "room_min": "Minutes in the room.",
        "start_delay_min": "Minutes between the scheduled and the actual start (scheduled cases only).",
        "d2b_min": "Door-to-balloon minutes: ED arrival to first device (STEMI only).",
        "turnover_min": "Minutes from the previous patient leaving the same lab, same day, to this patient entering.",
        "is_first_scheduled_case": "1 if this is the first scheduled completed case of the day in its lab.",
        "contrast_ml": "Contrast volume in ml, empty when the source value was out of range.",
        "age_at_procedure": "Age in whole years on the procedure date, empty when birth date is unknown.",
        "los_days": "Length of stay in days from admission to discharge.",
        "supply_cost_sar": "Sum of supply quantity times unit cost, in invented riyals.",
        "dq_flag_count": "Number of data-quality rules this record triggered."}),
    "fact_supply_usage": ("One row per procedure and supply item used.", {
        "usage_key": "Surrogate key.", "procedure_key": "Link to fact_procedure.", "item_key": "Link to dim_supply_item.",
        "date_key": "Date of the procedure.", "quantity": "Quantity used.", "cost_sar": "Quantity times unit cost."}),
    "fact_infection_event": ("One row per infection event linked to a procedure.", {
        "event_key": "Surrogate key.", "procedure_key": "Link to fact_procedure.", "date_key": "Date of the event.",
        "event_type": "Suspected or Confirmed.", "days_after_procedure": "Days from the procedure end to the event."}),
}


def markdown() -> str:
    out = ["# Data dictionary", "", "Generated from `schema_docs.py`. All data is synthetic.", ""]
    for table, (desc, cols) in TABLES.items():
        out += [f"## {table}", "", desc, "", "| Column | Description |", "|---|---|"]
        out += [f"| `{c}` | {d} |" for c, d in cols.items()]
        out.append("")
    return "\n".join(out)


if __name__ == "__main__":
    Path("docs").mkdir(exist_ok=True)
    Path("docs/data_dictionary.md").write_text(markdown())
    print("docs/data_dictionary.md written")
