# Data

This folder is filled by the scripts and is not stored in the repository.

- `python generate_source_data.py` writes `source.db` (the synthetic source system) and `injected_issues.json` (how many problems were injected, used by the tests).
- `python etl.py` writes `warehouse.db` (staging, clean, star schema and KPI views).

All data is synthetic.
