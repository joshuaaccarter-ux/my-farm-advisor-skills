# Data Pipeline Runtime Setup

This subskill ships the scripts that build the data-pipeline reports and
posters. Each runtime host creates its own virtualenv inside the data tree on
first run; the scripts auto-bootstrap that environment before continuing.

## Quick start

```bash
export DATA_PIPELINE_DATA_ROOT=/absolute/path/to/my-farm-advisor-runtime
cd my-farm-advisor/data-pipeline
./scripts/install.sh
cd "${DATA_PIPELINE_DATA_ROOT}/data-pipeline/src"
"${DATA_PIPELINE_DATA_ROOT}/data-pipeline/.venv/bin/python" \
  scripts/ingest/bootstrap_farm_from_county.py \
  --state-fips 17 \
  --county-name DeKalb \
  --count 5 \
  --seed 77 \
  --grower-slug il-dekalb-grower \
  --farm-slug dekalb-demo-farm \
  --farm-name "DeKalb Demo Farm" \
  --run-pipeline \
  --force
```

For a first run that also initializes shared data and seeds fields for a grower in a state, use the installer directly from the checkout:

```bash
export DATA_PIPELINE_DATA_ROOT=/absolute/path/to/my-farm-advisor-runtime
cd my-farm-advisor/data-pipeline
./scripts/install.sh \
  --prepare-shared-data \
  --seed-grower-slug acme-grower \
  --seed-state Illinois \
  --seed-field-count 12 \
  --seed-farm-name "Acme Illinois Farm"
```

That command installs the runtime source and venv, builds shared geoadmin L0/L1/L2 payloads, shared NASA POWER county weather, GDD, annual corn RM, annual soybean MG, five-year FIPS-average corn RM and soybean MG datasets, and last-five-year CONUS CDL rasters. It then selects a top-crop county in the requested state, samples the requested number of OSM fields, and runs the full farm pipeline so derived tables, field weather, soil outputs, CDL history, satellite/NDVI products, reports, cards, posters, and HTML/Markdown farm reports are generated automatically.

If the runtime is already installed, run the equivalent from the runtime source copy:

```bash
cd "${DATA_PIPELINE_DATA_ROOT}/data-pipeline/src"
"${DATA_PIPELINE_DATA_ROOT}/data-pipeline/.venv/bin/python" \
  scripts/farm_dashboard.py create \
  --prepare-shared-data \
  --grower-slug acme-grower \
  --state Illinois \
  --field-count 12 \
  --farm-name "Acme Illinois Farm"
```

`DATA_PIPELINE_DATA_ROOT` is required. Set it to an absolute writable path outside the skill checkout before running the installer or any pipeline entrypoint. There is no implicit fallback to a platform workspace path or to a checkout-local `data/` directory.

The installer creates and refreshes the runtime tree under:

- runtime base: `${DATA_PIPELINE_DATA_ROOT}/data-pipeline`
- runtime source copy: `${DATA_PIPELINE_DATA_ROOT}/data-pipeline/src`
- default runtime venv: `${DATA_PIPELINE_DATA_ROOT}/data-pipeline/.venv`

Generated outputs, manifests, reports, logs, and downloaded payloads belong under the runtime base, for example `${DATA_PIPELINE_DATA_ROOT}/data-pipeline/growers` and `${DATA_PIPELINE_DATA_ROOT}/data-pipeline/shared`. The committed checkout remains the source for installer scripts and baseline `src/` files, but runtime execution happens from the copied source.

Farm weather now uses NASA POWER's public S3 Zarr stores by default at actual field centroids. The default farm weather controls are `--weather-backend zarr`, `--weather-start-year 2021`, `--weather-end-year 2025`, and `--weather-time-standard lst`. The output path and CSV schema stay compatible with existing reports:

```text
${DATA_PIPELINE_DATA_ROOT}/data-pipeline/growers/<grower>/farms/<farm>/derived/tables/<farm>_weather_2021_2025.csv
${DATA_PIPELINE_DATA_ROOT}/data-pipeline/growers/<grower>/farms/<farm>/fields/<field>/weather/daily_weather.csv
```

Run or override those defaults from the runtime source copy:

```bash
export DATA_PIPELINE_DATA_ROOT=/absolute/path/to/my-farm-advisor-runtime
cd "${DATA_PIPELINE_DATA_ROOT}/data-pipeline/src"
"${DATA_PIPELINE_DATA_ROOT}/data-pipeline/.venv/bin/python" \
  scripts/run_farm_pipeline.py \
  --grower-slug il-dekalb-grower \
  --farm-slug dekalb-demo-farm \
  --farm-name "DeKalb Demo Farm" \
  --weather-backend zarr \
  --weather-start-year 2021 \
  --weather-end-year 2025 \
  --weather-time-standard lst
```

Use `--weather-backend api` only when explicitly debugging the legacy NASA POWER point API path for small field sets.

Shared county weather for maturity-by-FIPS uses NASA POWER's public S3 Zarr stores by default instead of issuing one `power.larc.nasa.gov` point API request per county grid cell. This avoids API rate-limit failures for L2 geoadmin scopes while preserving the existing output path and schema:

```text
${DATA_PIPELINE_DATA_ROOT}/data-pipeline/shared/weather/nasa-power/<year>/daily_weather_by_fips.parquet
```

For the full shared lower48 baseline, initialize the runtime with multi-year county weather, GDD, corn RM, soybean MG, corn/soybean five-year FIPS averages, and CDL raster outputs. The default shared maturity range is 2021-2025 to match the farm weather and CDL helper defaults; CDL initialization fetches the last five available CONUS rasters by default:

```bash
export DATA_PIPELINE_DATA_ROOT=/absolute/path/to/my-farm-advisor-runtime
cd my-farm-advisor/data-pipeline
./scripts/install.sh --prepare-shared-data
```

That install flag runs the equivalent of:

```bash
python scripts/run_maturity_years_by_fips.py \
  --start-year 2021 \
  --end-year 2025 \
  --coverage lower48 \
  --weather-backend zarr \
  --weather-time-standard lst
python scripts/ingest/download_cdl.py \
  --raster-only \
  --cdl-scope conus \
  --cdl-latest-year 2025 \
  --cdl-window-years 5
```

`--prepare-shared-maturity` remains available for weather/GDD/corn/soy maturity only, but it does not prepare CDL rasters.

The maturity runner writes annual files like `shared/corn_maturity/tables/rm_by_fips_2025.parquet` and final five-year average files like `shared/corn_maturity/tables/rm_by_fips_2021_2025_average.parquet` and `shared/soybean_maturity/tables/mg_by_fips_2021_2025_average.parquet`.

For a single annual refresh, run:

```bash
python scripts/run_maturity_by_fips.py \
  --year 2025 \
  --coverage lower48 \
  --weather-backend zarr \
  --weather-time-standard lst
```

Use `--weather-backend api` only when explicitly debugging the legacy NASA POWER point API path for county weather.

To persist the default data root for future login sessions, write the user environment file and still export the variable in the current shell before running commands:

```bash
mkdir -p "${XDG_CONFIG_HOME:-$HOME/.config}/environment.d"
cat > "${XDG_CONFIG_HOME:-$HOME/.config}/environment.d/60-my-farm-advisor.conf" <<'EOF'
DATA_PIPELINE_DATA_ROOT=/absolute/path/to/my-farm-advisor-runtime
EOF
export DATA_PIPELINE_DATA_ROOT=/absolute/path/to/my-farm-advisor-runtime
```

The `environment.d` file applies to future sessions only. It does not update an already-running shell.

## Running inside OpenClaw CLI

When invoking the pipeline from the control UI or `openclaw-cli`, you can still
activate the environment explicitly, but the entrypoints will install and re-exec
themselves if the runtime venv is missing.

```bash
bash -lc 'export DATA_PIPELINE_DATA_ROOT=/absolute/path/to/my-farm-advisor-runtime && \
  cd "${DATA_PIPELINE_DATA_ROOT}/data-pipeline/src" && \
  "${DATA_PIPELINE_DATA_ROOT}/data-pipeline/.venv/bin/python" \
    scripts/run_farm_pipeline.py --grower-slug ... --farm-slug ...'
```

This ensures every pipeline step (including geopandas/rasterio operations) uses
the shared environment that lives alongside the replicated scripts.

## Grower Field Weather Dashboard

The data-pipeline can generate a production-quality, fully offline, single-file HTML weather dashboard for any farm that already has field boundaries and per-field weather data.

### What the dashboard produces

- A single self-contained `.html` file with **zero runtime external dependencies**.
- No CDN references, no API calls, no externally loaded fonts, CSS, or images.
- Works when opened directly from disk via `file://` without a local web server.
- An interactive Plotly-based field map with selectable field polygons.
- Growing Degree Days (GDD) and Rainfall charts synchronized by day-of-year.
- Multi-select field and year dropdowns with keyboard accessibility.
- Optional embedded satellite basemap acquired at build time only.

### Full-pipeline versus standalone

**Full pipeline** — add `--generate-dashboard` to `run_farm_pipeline.py` to produce the dashboard as an optional final stage after all other pipeline outputs are complete:

```bash
cd "${DATA_PIPELINE_DATA_ROOT}/data-pipeline/src"
"${DATA_PIPELINE_DATA_ROOT}/data-pipeline/.venv/bin/python" \
  scripts/run_farm_pipeline.py \
  --grower-slug <grower> \
  --farm-slug <farm> \
  --farm-name "<name>" \
  --generate-dashboard
```

To skip satellite imagery when running inside the pipeline:

```bash
.../run_farm_pipeline.py ... --generate-dashboard --no-dashboard-basemap
```

**Standalone** — generate a dashboard directly for an existing farm without rerunning data acquisition, boundary processing, weather retrieval, or other pipeline stages:

```bash
cd "${DATA_PIPELINE_DATA_ROOT}/data-pipeline/src"
"${DATA_PIPELINE_DATA_ROOT}/data-pipeline/.venv/bin/python" \
  scripts/generate_weather_dashboard.py \
  --farm-dir "${DATA_PIPELINE_DATA_ROOT}/data-pipeline/growers/<grower>/farms/<farm>"
```

Or via the `farm_dashboard.py` orchestrator:

```bash
"${DATA_PIPELINE_DATA_ROOT}/data-pipeline/.venv/bin/python" \
  scripts/farm_dashboard.py dashboard generate \
  --farm-dir "${DATA_PIPELINE_DATA_ROOT}/data-pipeline/growers/<grower>/farms/<farm>"
```

### Required and optional inputs

Required farm-directory structure:

```text
<farm-dir>/
├── boundary/
│   └── field_boundaries.geojson
├── fields/
│   └── <field-id>/
│       ├── field.json
│       └── weather/
│           └── daily_weather.csv
└── derived/
    └── tables/
        └── <farm-specific-weather-aggregate>.csv
```

- `boundary/field_boundaries.geojson` — GeoJSON FeatureCollection with WGS84 polygons and `field_id` properties.
- `fields/<field-id>/field.json` — optional metadata; `display_name` is used when present.
- `fields/<field-id>/weather/daily_weather.csv` — daily weather with `date`, `T2M_MIN`, `T2M_MAX`, `PRECTOTCORR`. Header-only or missing files are tolerated; the field is labeled `(no data)`.

### CLI options

```bash
# Explicit farm directory
python scripts/generate_weather_dashboard.py --farm-dir <path>

# Discover a single farm under a growers root
python scripts/generate_weather_dashboard.py --growers-dir <path>

# Auto-discover from DATA_PIPELINE_DATA_ROOT or home directory
python scripts/generate_weather_dashboard.py

# Custom output path
python scripts/generate_weather_dashboard.py --farm-dir <path> --output <path>

# Skip satellite basemap (offline-friendly)
python scripts/generate_weather_dashboard.py --farm-dir <path> --no-basemap
```

### Runtime discovery behavior

The standalone command resolves the farm directory in this order:

1. `--farm-dir` (explicit)
2. `--growers-dir` (single valid farm under the directory)
3. `DATA_PIPELINE_DATA_ROOT` environment variable
4. Auto-discovery beneath the user's home directory

Auto-discovery searches for directories matching `**/growers/<grower>/farms/<farm>/` that contain both `boundary/field_boundaries.geojson` and `fields/`. If exactly one valid farm is found, it is used automatically. If multiple are found, the command fails with a clear error listing candidate paths.

### Weather calculations

For each field-year with usable data:

- **Last frost date** — latest day before July 1 where `T2M_MIN <= 0.0`. If none, January 1 is used.
- **Daily GDD** — `max((T2M_MAX + T2M_MIN) / 2 - 10.0, 0)`
- **Cumulative GDD** — running total from the last frost date.
- **Daily rainfall** — `PRECTOTCORR * 0.0393701` (mm to inches).
- **Cumulative rainfall** — running total from the last frost date.

Missing daily observations are skipped; cumulative totals span only valid observations.

### Offline / runtime dependency guarantee

The generated HTML contains:

- A vendored, pinned Plotly.js bundle inlined as a `<script>` block.
- All farm, field, and weather data serialized as a JavaScript constant.
- An optional satellite basemap inlined as a base64-encoded PNG.
- All CSS embedded in the HTML `<head>`.

No network requests occur when the file is opened.

### Build-time satellite imagery

By default, the generator fetches Esri World Imagery tiles at build time, stitches them with Pillow, crops to the farm extent, and inlines the result. Use `--no-basemap` to skip this and produce a neutral gray background with a non-alarming note. If tile downloads fail, the generator falls back automatically to the neutral background.

### Troubleshooting

| Symptom | Likely cause | Remedy |
|---|---|---|
| No farm found | Farm directory missing required files | Verify `boundary/field_boundaries.geojson` and `fields/` exist |
| More than one farm found | Ambiguous auto-discovery | Use `--farm-dir` or `--growers-dir` |
| Missing GeoJSON | Boundary file absent or misnamed | Check `boundary/field_boundaries.geojson` |
| Empty weather data | Header-only CSV or missing columns | Ensure CSV has `date,T2M_MIN,T2M_MAX,PRECTOTCORR` |
| Tile download failure | Network or Esri service issue | Retry or use `--no-basemap` |
| Missing Plotly bundle | Build-time network unavailable | Ensure first run has network; bundle is cached under `shared/reference/` |

## Assignment 3 — Field-Season Weather & NDVI Storylines

### Skill name
`field-season-storyline` (`src/scripts/reporting/field_season_storyline.py`)

### Selected field / years / CDL crop
- **Field:** `osm-1207048669`
- **Grower / Farm:** `illinois-grower` / `illinois-grower-farm`
- **Years:** 2021, 2022, 2023, 2024, 2025
- **CDL crops:**
  - 2021 — Soybeans
  - 2022 — Corn
  - 2023 — Soybeans
  - 2024 — Corn
  - 2025 — Soybeans

### Input files used
- `growers/illinois-grower/farms/illinois-grower-farm/fields/osm-1207048669/satellite/sentinel/manifest.json` — Sentinel scene inventory and NDVI `.tif` paths
- `growers/illinois-grower/farms/illinois-grower-farm/fields/osm-1207048669/weather/daily_weather.csv` — daily NASA POWER weather (`date`, `T2M_MIN`, `T2M_MAX`, `PRECTOTCORR`)
- `growers/illinois-grower/farms/illinois-grower-farm/derived/tables/illinois_grower_<year>_cdl.csv` — CDL dominant crop per field-year
- `growers/illinois-grower/farms/illinois-grower-farm/fields/osm-1207048669/boundary/field_boundary.geojson` — field polygon for raster masking

### Weather metrics calculated
- **Daily precipitation** — `PRECTOTCORR` (mm)
- **Temperature max / min** — `T2M_MAX`, `T2M_MIN` (°C)
- **Temp-extreme flags** — days with `TMAX ≥ 32°C` (heat-stress marker) and days with `TMAX ≤ 10°C`
- **Cumulative GDD** — daily `max((TMAX + TMIN)/2 − base_temp, 0)` summed from DOY 60; base temp looked up by CDL crop (10°C for Corn / Soybeans)

### Event detection thresholds
| Event | Threshold |
|---|---|
| Heavy rain | ≥ 25 mm in one day |
| Heat run | ≥ 3 consecutive days with `TMAX ≥ 32°C` |
| Cool period | ≥ 3 consecutive days with `TMAX ≤ 10°C` |
| NDVI dip / surge | `|ΔNDVI| ≥ 0.15` between consecutive scenes |

### Image output paths
Relative to `data-pipeline/` checkout:

```text
outputs/assignment-3/osm-1207048669_2021_storyline.png
outputs/assignment-3/osm-1207048669_2022_storyline.png
outputs/assignment-3/osm-1207048669_2023_storyline.png
outputs/assignment-3/osm-1207048669_2024_storyline.png
outputs/assignment-3/osm-1207048669_2025_storyline.png
```

Machine-readable event summaries (JSON) are saved next to each image:

```text
outputs/assignment-3/osm-1207048669_2021_events.json
outputs/assignment-3/osm-1207048669_2022_events.json
...
```

### Exact rerun command
```bash
export DATA_PIPELINE_DATA_ROOT=/home/coder/my-farm-advisor-runtime
cd my-farm-advisor/data-pipeline
PYTHONPATH="${DATA_PIPELINE_DATA_ROOT}/data-pipeline/.venv/lib/python3.12/site-packages:${PYTHONPATH}" \
  python3 src/scripts/reporting/field_season_storyline.py \
    --grower-slug illinois-grower \
    --farm-slug illinois-grower-farm \
    --field-id osm-1207048669 \
    --year 2021 \
    --output-dir outputs/assignment-3
```
Repeat with `--year 2022`, `2023`, `2024`, `2025` to regenerate all figures.

### Known data limitations
- **Missing November 2021 Sentinel scenes:** the 2021 manifest lists no scenes in November. This gap is outside the Illinois growing season (harvest is typically October) and has no impact on the NDVI storyline.
- **CDL crop assignment resolution:** the dominant crop is determined by the highest pixel count (or percent) in the farm-level CDL CSV. Mixed pixels (e.g., field edges) are not modeled separately.
- **GDD start date:** cumulative GDD is computed from DOY 60 (≈ March 1) rather than from planting date or last frost, because planting dates are not available in the pipeline. This is noted in each figure title.
- **Missing / sparse weather:** the selected field has complete 365-day weather for all five years. The script explicitly checks for missing daily rows and prints a note if any are found.
