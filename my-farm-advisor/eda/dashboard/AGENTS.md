## Purpose

This folder owns the capstone Row Crop Intelligence Dashboard subskill.
It integrates field boundaries, soil, weather, NDVI, and CDL data into a
single self-contained interactive HTML dashboard per grower.

## Safe edit scope

Edits stay inside `my-farm-advisor/eda/dashboard/` and its children.
Do not modify upstream `data-pipeline/src/scripts/lib/dashboard_generator.py`;
instead reuse `lib/paths.py` and build new logic in `src/lib/dashboard_v2.py`.

## Command runbook

```bash
export DATA_PIPELINE_DATA_ROOT=/absolute/path/to/my-farm-advisor-runtime
cd my-farm-advisor/eda/dashboard
${DATA_PIPELINE_DATA_ROOT}/data-pipeline/.venv/bin/python scripts/run_dashboard.py
```

## Output contract

- Working outputs live under `${DATA_PIPELINE_DATA_ROOT}/data-pipeline/growers/<grower>/dashboard/`
- Committed example screenshots live under `examples/output/`

## Local-delta-only reminder

This nested AGENTS.md only records instructions that differ from the parent
or root files. Do not duplicate root-wide asset, vendor, or validation policy
here except this pointer to `../../../AGENTS.md`.
