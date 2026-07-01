---
name: eda-field-weather-cdl
description: Assignment 2 EDA workflow for field boundaries, weather, and CDL/cropland data across Illinois, Iowa, and Nebraska growers. Produces 10 static visualizations.
version: 1.0.0
author: Boreal Bytes
tags: [eda, boundaries, weather, cdl, assignment2, matplotlib, geopandas]
---

# Workflow: eda-field-weather-cdl

## Description

Exploratory data analysis comparing field boundaries, 5-year weather (2021–2025), and CDL cropland history across three growers: Illinois (McLean County), Iowa (Kossuth County), and Nebraska (Dawson County). Nebraska CDL is documented as unavailable due to a NASS server outage.

## When to Use This Workflow

- **Assignment 2 EDA**: produce the required 10 static figures
- **Field boundary comparison**: size, shape, compactness across growers
- **Weather climatology**: monthly and interannual patterns
- **Crop composition and rotation**: CDL-based analysis for Illinois and Iowa
- **Geospatial overview**: multi-panel static map with US inset

## Prerequisites

Dependencies are already in the runtime virtualenv:
- pandas, geopandas, matplotlib, seaborn, numpy, shapely

## Outputs

The script generates exactly 10 PNG files and 1 summary MD:

### Field Boundaries (3)
1. `field_area_distribution.png` — box or violin plot of field area by grower
2. `total_mean_area_by_grower.png` — total and mean field area per grower
3. `compactness_scatter.png` — area vs. compactness (4πA/P²) scatter by grower, annotated with Pearson r and n

### Weather (3)
4. `monthly_climatology.png` — mean monthly T2M and PRECTOTCORR by grower
5. `interannual_variability.png` — annual total precip and mean temp per year per grower
6. `growing_degree_days.png` — mean growing-season GDD (base 10°C, Apr–Oct) per grower with min–max whiskers

### CDL / Cropland (3)
7. `crop_composition_2025.png` — % area by crop class, Illinois vs. Iowa
8. `crop_rotation_heatmap.png` — field × year heatmap colored by crop, grouped by grower
9. `area_vs_crop_diversity.png` — field area vs. distinct crop count (2021–2025), annotated with Pearson r and n

### Geospatial (1)
10. `multi_panel_field_map.png` — 3-panel map in EPSG:5070 (US Albers), fields colored by 2025 crop (IL/IA) or by area (NE), plus US inset

### Summary
11. `eda_summary.md` — key stats, data notes, and Nebraska CDL limitation

## Running the Script

```bash
export DATA_PIPELINE_DATA_ROOT=/absolute/path/to/my-farm-advisor-runtime
cd my-farm-advisor/eda/eda-field-weather-cdl
${DATA_PIPELINE_DATA_ROOT}/data-pipeline/.venv/bin/python scripts/run_assignment2_eda.py
```

Working outputs land in `${DATA_PIPELINE_DATA_ROOT}/data-pipeline/eda/field-weather-cdl/output/`.

## Input Paths

- Boundaries: `growers/<grower>/farms/<farm>/boundary/field_boundaries.geojson`
- Weather: `growers/<grower>/farms/<farm>/derived/tables/<grower>_weather_2021_2025.csv`
- CDL: `growers/<grower>/farms/<farm>/derived/tables/<grower>_YYYY_cdl.csv`
- Full composition: `growers/<grower>/farms/<farm>/derived/tables/<grower>_cdl_2021_2025_full_composition.csv`

## Output Standards

- All figures are 300 DPI PNGs.
- Geospatial map uses EPSG:5070 (US Albers Equal Area) for honest size comparison.
- Nebraska fields are colored by area on the map due to missing CDL.
- Scatter correlation plots annotate Pearson r and sample size n.
- GDD is accumulated per growing season (Apr 1 – Oct 31), then mean + min–max across 2021–2025.

## Resources

- [My Farm Advisor EDA Index](../INDEX.md)
- [Matplotlib Documentation](https://matplotlib.org/)
- [GeoPandas Documentation](https://geopandas.org/)
