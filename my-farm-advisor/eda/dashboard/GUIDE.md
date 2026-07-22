---
name: dashboard
description: >
  Row Crop Intelligence Data Dashboard — a grower-level capstone integration
  that combines boundaries, soil, weather, and satellite NDVI into a single
  self-contained interactive HTML file using Plotly.
version: "1.0.0"
author: Boreal Bytes / Capstone Student
license: Apache-2.0
tags: [dashboard, plotly, integration, ndvi, soil, weather, fis, capstone]
---

# Row Crop Intelligence Dashboard

## Purpose

Produce one reusable, grower-generic interactive HTML dashboard per grower.
Given a grower slug, the subskill:

1. Integrates per-field runtime data (boundaries, SSURGO soil, NASA POWER weather, Sentinel-2/Landsat NDVI, NASS CDL cropland).
2. Computes a transparent Field Intelligence Score (FIS) per field.
3. Writes a tidy summary CSV and a self-contained Plotly HTML file.

## Prerequisites

- Python 3.12+
- Runtime venv with `pandas`, `geopandas`, `plotly`, `rasterio`, `shapely`, `numpy`
- `DATA_PIPELINE_DATA_ROOT` exported and pointing to an initialized runtime

## Run

```bash
export DATA_PIPELINE_DATA_ROOT=/absolute/path/to/my-farm-advisor-runtime
cd my-farm-advisor/eda/dashboard
${DATA_PIPELINE_DATA_ROOT}/data-pipeline/.venv/bin/python scripts/run_dashboard.py
```

This loops over all three growers (Illinois, Iowa, Nebraska) and produces:

- `<runtime>/growers/<grower>/dashboard/<grower>_field_summary.csv`
- `<runtime>/growers/<grower>/dashboard/<grower>_dashboard.html`

## Single grower

```bash
${DATA_PIPELINE_DATA_ROOT}/data-pipeline/.venv/bin/python \
  src/lib/dashboard_v2.py --grower-slug illinois-grower --year 2025
```

## Output standards

- **HTML:** Self-contained, no server required. Loads Plotly 2.35.2 from CDN.
- **CSV:** One row per field with FIS component breakdown columns.
- **Map:** `scattermapbox` with OpenStreetMap basemap, polygons colored by FIS.
- **Weather:** 2025 May–Sep daily precipitation, temperature, and cumulative GDD (base 10°C).

## Screenshots

Run `scripts/generate_screenshots.py` to regenerate static PNG previews:

```bash
${DATA_PIPELINE_DATA_ROOT}/data-pipeline/.venv/bin/python scripts/generate_screenshots.py
```

Outputs land in `examples/output/`.

## Key design notes

- The dashboard is **grower-generic**: the same script runs for any grower with the standard runtime tree.
- Weather stress (W) uses county-scale NASA POWER data, so it does not differentiate fields within a grower. The methodology section states this honestly.
- Heat-day threshold is auto-calibrated per grower (default 10 days; widened to 20 if all fields exceed 10 days).
- Nebraska CDL was missing due to a NASS 503 error during Assignment 2; a targeted retry succeeded. If unavailable, the dashboard marks dominant crop as "Unknown".

## Validation

After running, verify each HTML output:

- KPI row shows real numbers (no NaN/None).
- Map section contains `scattermapbox` traces.
- Methodology table lists all 10 fields with component scores.

## AI usage disclosure

OpenCode/Claude were used for scaffolding, debugging, visualization iteration, and documentation drafting. All outputs were reviewed, validated, and adjusted by the student against actual computed numbers.
