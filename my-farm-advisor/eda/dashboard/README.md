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

1. **KPI row** — stat tiles: Total Fields, Total Acreage, Avg NDVI (2025), Season Rainfall (grower-average), Avg FIS (hero tile with range delta)
2. **Field ranking by FIS** — horizontal amber bars, low-to-high, ⚠ at-risk badges on bottom-3
3. **Soil properties** — side-by-side horizontal bars for pH (optimum 6.5 reference) and OM% (grower-median reference), same field order as ranking
4. **NDVI vs Soil Organic Matter** — bubble scatter, size = acreage, color = FIS via amber ramp
5. **Farm Map** — progressive enhancement: satellite view (Esri World Imagery) when online, offline fallback with field polygons + centroid markers; white casings, amber fills
6. **Field Gallery** — small-multiples grid (2×5) always visible, each field zoomed to its own extent with FIS color fill
7. **Weather & Climate** — three stacked panels (TMAX/TMIN with direct labels, cumulative GDD, daily precip bars), year toggle 2024/2025
8. **Methodology & Narrative** — FIS formula breakdown table, per-field component scores, written interpretation, sustainability notes, and action recommendations

## Dependencies

- pandas, geopandas, plotly, rasterio, shapely, numpy
- All are available in the runtime venv.

## See also

- `GUIDE.md` for full technical workflow
- `DASHBOARD_INFO.md` for project overview, dataset description, and interpretation
