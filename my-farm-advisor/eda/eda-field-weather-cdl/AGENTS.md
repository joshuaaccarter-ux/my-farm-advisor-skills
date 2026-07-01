# Local Instructions

## Purpose

This folder owns the Assignment 2 exploratory data analysis (EDA) workflow for field boundaries, weather, and CDL/cropland data across Illinois, Iowa, and Nebraska growers. It produces exactly 10 static Matplotlib/Seaborn/GeoPandas outputs as PNG files plus a summary markdown file.

## Safe edit scope

Edits should stay in this folder and its children unless the user explicitly asks for a broader skill change. Do not change parent SKILL.md, sibling EDA workflows, or root policy from a subskill unless explicitly requested.

## Read nearby docs first

Read GUIDE.md first, then the main script docstring. If routing context is needed, read ../INDEX.md and ../../SKILL.md.

## Command runbook

Run from the runtime venv after install:

```bash
export DATA_PIPELINE_DATA_ROOT=/absolute/path/to/my-farm-advisor-runtime
cd my-farm-advisor/eda/eda-field-weather-cdl
${DATA_PIPELINE_DATA_ROOT}/data-pipeline/.venv/bin/python scripts/run_assignment2_eda.py
```

## Output contract

- Working outputs live under `${DATA_PIPELINE_DATA_ROOT}/data-pipeline/eda/field-weather-cdl/output/`
- Committed example copies live under `examples/output/` inside this subskill
- Nebraska CDL is automatically detected as missing and skipped with a clear note

## Local validation

Run `./scripts/validate.sh` from the repository root after structural changes. Run the script against the live data and verify 10 PNGs + 1 MD appear in the output directory.

## Local-delta-only reminder

This nested AGENTS.md only records instructions that differ from the parent or root files. Do not duplicate root-wide asset, vendor, or validation policy here except this pointer to ../../../AGENTS.md.
