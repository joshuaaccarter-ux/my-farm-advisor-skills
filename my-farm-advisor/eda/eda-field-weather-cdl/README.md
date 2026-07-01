# eda-field-weather-cdl

Custom EDA subskill under `my-farm-advisor/eda/`.

## What it does

Generates static Python EDA outputs comparing field boundaries, weather, and CDL cropland data across growers. Produces 10 PNG visualizations (2 statistical + 1 comparison per category + 1 geospatial map) plus `eda_summary.md`.

## Where outputs go

- **Runtime outputs**: `${DATA_PIPELINE_DATA_ROOT}/data-pipeline/eda/field-weather-cdl/output/`
- **Committed examples**: `examples/output/` inside this subskill

See [GUIDE.md](GUIDE.md) for the full workflow documentation.
