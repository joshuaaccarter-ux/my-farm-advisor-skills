# DASHBOARD_INFO.md — Row Crop Intelligence Dashboard

## 1. Project Overview

The **Row Crop Intelligence Data Dashboard** is the capstone final project for
the ELVTR Applied Data Analytics program. It demonstrates end-to-end integration
of multiple agricultural data layers into a single, grower-generic, interactive
dashboard. The dashboard is built as a reusable subskill inside the
`my-farm-advisor` skill tree, routed through the EDA area the same way existing
subskills are documented and invoked.

## 2. Dataset Description

All data were generated during prior assignments and live in the runtime tree
outside the repo.

| Layer | Source | Format | Coverage |
|-------|--------|--------|----------|
| Field boundaries | OpenStreetMap / Overpass | GeoJSON (WGS84) | 10 fields × 3 growers |
| Weather | NASA POWER (county-scale) | Per-field CSV (daily) | 2021–2025; season focus May–Sep |
| Soil | SSURGO (USDA NRCS) | Per-field CSV summary | pH, OM, CEC, drainage class, AWS |
| NDVI | Sentinel-2 / Landsat | Annual composite GeoTIFF | 2021–2025; 2025 used for scoring |
| Cropland | NASS CDL | Per-field CSV composition | 2021–2025; Nebraska was retried successfully |

**Nebraska CDL gap:** During Assignment 2, NASS server returned 503 for Nebraska
cropland rasters. A targeted retry via `download_cdl.py` succeeded, so Nebraska
now has full CDL tables. The dashboard code handles missing CDL gracefully by
setting dominant crop to "Unknown".

## 3. Dashboard Explanation

The dashboard is a single-page **offline** HTML file. Plotly.js is embedded fully inline (~4.7 MB) so the file renders with Wi-Fi off. No external network requests are made.

- **Header:** Grower name, county/state, generation timestamp, and one-line purpose.
- **KPI Row:** Average FIS (first), total fields, total acreage, average NDVI, total season rainfall.
- **Exploratory Charts:** Horizontal bar ranking by FIS; grouped bar for pH and OM; scatter of NDVI vs soil organic matter.
- **Geospatial Map:** Tile-free polygon traces on equal-aspect lat/lon axes (no basemap tiles, no network fetches). Boundaries are filled and colored by FIS with a fixed 0–100 colorbar. Hover shows friendly label, acres, dominant crop, and FIS. CRS caption: WGS 84 (EPSG:4326).
- **Weather/Climate:** Stacked subplots — top panel TMAX/TMIN lines with cumulative GDD; bottom panel precipitation bars. Year toggle (2024/2025) via Plotly updatemenus. GDD base temperature is explicitly stated as 10°C (50°F).
- **Methodology & Narrative:** The formula, weights, per-field component table, and written interpretation of actual computed patterns.

## 4. Field Intelligence Score (FIS)

**Formula:** `FIS = 0.40 × V + 0.35 × S + 0.25 × W`

### V — Vegetation Health (40%)
- 2025 NDVI mean per field, normalized to the grower’s maximum NDVI.
- `V = (field_NDVI / grower_max_NDVI) × 100`, clamped [0, 100].

### S — Soil Quality (35%)
Three sub-scores (points version, max 100 total):
- **pH suitability:** 40 pts maximum. `max(0, 40 − |pH − 6.5| × 20)`.
- **Organic matter:** 30 pts maximum. `min(30, OM% × 10)`.
- **Drainage class:** 30 pts maximum. Well drained = 30; moderately well = 22; somewhat poorly = 12; poorly = 0; unknown = 15.

### W — Weather Stress (25%)
- **Precipitation deficit (50 pts):** Target 20 inches May–Sep. `max(0, 50 − (deficit/20) × 50)`.
- **Heat stress (50 pts):** Days with TMAX > 32°C. Linear scale from 50 pts at 0 days down to 0 pts at 60 days: `max(0, 50 × (1 − days/60))`. This global scale spreads scores across the full dataset (Iowa ~6 days → ~45 pts, Illinois ~30 → ~25 pts, Nebraska ~48 → ~10 pts).

### Calibration note
Across all 30 fields, heat-day counts vary by grower (Iowa ~6 days, Illinois ~30, Nebraska ~48). Because weather is county-scale, all fields within a grower share identical W scores. The dashboard honestly states this in the methodology caveat.

## 5. Analytical Interpretation of Actual Results

### Illinois (McLean County)
- **FIS range:** 66–82 (median ~74). Top field: Field 01 / `osm-48250603` (FIS 82, NDVI 0.400). Bottom field: Field 10 / `osm-1022540658` (FIS 66, limited by lower NDVI 0.235 and drainage).
- **Pattern:** NDVI is the main differentiator. Soil scores are relatively tight (64–92), so canopy health drives rank order. Heat stress is moderate (~23–30 days >32°C), giving ~25–31 W_heat pts.
- **Action:** Fields with NDVI below 0.25 should be checked for compaction, drainage issues, or nutrient gaps.

### Iowa (Kossuth County)
- **FIS range:** 74–93 (median ~79). Top field: Field 07 / `osm-1360326397` (FIS 93, NDVI 0.350, S score 83.2). Bottom field: Field 08 / `osm-1360386524` (FIS 74, NDVI 0.255).
- **Pattern:** Iowa shows the highest average FIS. Cooler summers (~6 days >32°C, giving ~45 W_heat pts) and adequate precipitation reduce weather stress. OM is consistently high across fields.
- **Action:** Maintain current soil-building practices; the main upside is pushing NDVI on lower-performing fields through varietal or fertility adjustments.

### Nebraska (Dawson County)
- **FIS range:** 62–84 (median ~71). Top field: Field 07 / `osm-935633670` (FIS 84, NDVI 0.566, best in dataset). Bottom field: Field 04 / `osm-987492197` (FIS 62, limited by low S score 47.2 due to poor pH and drainage).
- **Pattern:** Nebraska has the highest raw NDVI values (irrigation effect) but also the widest soil-quality spread. The top field’s NDVI is exceptional; the bottom field is constrained by soil, not weather. Heat stress is high (~39–48 days >32°C, giving ~10–17 W_heat pts).
- **Action:** Soil amendments (lime for pH, drainage improvements) on low-S fields could raise FIS by 10+ points.

## 6. AI Usage

- **OpenCode/Claude** were used for:
  - Scaffolding the Python module structure and path helpers.
  - Debugging rasterio/GeoJSON coordinate handling.
  - Iterating on Plotly figure layouts and JSON serialization for the HTML template.
  - Drafting documentation (GUIDE.md, README.md, DASHBOARD_INFO.md).
- **Student verification:** All numerical outputs, FIS formulas, thresholds, and narrative interpretations were reviewed against the actual computed data. The heat-day calibration, the within-grower weather homogeneity caveat, and the Nebraska CDL retry were all executed and confirmed manually.
