# Row Crop Intelligence Dashboard

A grower-level, reusable dashboard subskill that integrates field boundaries,
SSURGO soil, NASA POWER weather, Sentinel-2/Landsat NDVI, and NASS CDL cropland
data into a single self-contained interactive HTML file.

## What it does

- **Integrates** per-field data into one tidy summary CSV.
- **Scores** each field with a transparent Field Intelligence Score (FIS).
- **Generates** an interactive Plotly HTML dashboard (no server needed).

## Run

```bash
export DATA_PIPELINE_DATA_ROOT=/absolute/path/to/my-farm-advisor-runtime
cd my-farm-advisor/eda/dashboard
${DATA_PIPELINE_DATA_ROOT}/data-pipeline/.venv/bin/python scripts/run_dashboard.py
```

## Outputs

| File | Path |
|------|------|
| Field summary CSV | `<runtime>/growers/<grower>/dashboard/<grower>_field_summary.csv` |
| Interactive dashboard | `<runtime>/growers/<grower>/dashboard/<grower>_dashboard.html` |

## Dashboard sections

1. KPI row (fields, acreage, NDVI, rainfall, avg FIS)
2. Field ranking by FIS
3. Soil pH & organic matter distribution
4. NDVI vs precipitation scatter
5. Geospatial map (boundaries colored by FIS)
6. Weather & climate (precip, temp, cumulative GDD)
7. Methodology, sustainability notes, and action recommendations

## Dependencies

- pandas, geopandas, plotly, rasterio, shapely, numpy
- All are available in the runtime venv.

## See also

- `GUIDE.md` for full technical workflow
- `DASHBOARD_INFO.md` for project overview, dataset description, and interpretation
