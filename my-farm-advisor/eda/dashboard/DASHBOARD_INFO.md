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

The dashboard is a single-page **offline** HTML file. Plotly.js is embedded fully inline (~4.8 MB) so the file renders with Wi-Fi off. No external network requests are made.

### Visual Identity
- **Page plane:** warm off-white `#F7F5F0`.
- **Cards:** white `#FFFFFF` with 1px hairline border `rgba(0,0,0,0.08)`, soft shadow, 12 px radius.
- **Header band:** full-bleed deep green `#1E3D2B` background, off-white text, 3 px gold `#C79A3B` rule underneath.
- **Typography:** system-ui stack; header 28 px, section titles 18 px semibold with small uppercase gold kicker above, body 14 px, captions 12.5 px muted `#6B6960`. Numbers use `font-variant-numeric: tabular-nums`.
- **Section rhythm:** 24 px card padding, 20 px gaps.

### Color System
FIS is a magnitude, so it uses a **one-hue sequential amber ramp** (light → dark) that is fixed 0–100 for every chart and all three growers:
- `#F0E0B8` → `#E5CF97` → `#D4B06B` → `#C79A3B` → `#8A5A18`

The cream start is slightly deepened (`#F0E0B8` rather than `#F5E9C9`) so lowest-FIS fills remain visible on white cards. The old red→green rainbow was removed because it is colorblind-hostile and reads as noise.

"At risk" (bottom-3 FIS fields) is treated as a **status**, not a color scale: a small terracotta `#C05B3F` accent (left border on rows/bars, ⚠ badge annotation) marks them; color alone is never used for risk.

**Weather palette:** precip bars muted blue `#5B8DB8`, TMAX line warm `#C05B3F`, TMIN line steel `#7A9BB5`, GDD dark green `#2E7D32`. No other colors.

### Layout Sections
- **KPI Row:** stat tiles with label as small uppercase kicker above the number. Avg FIS is the hero tile (deep green background, off-white text, one-line delta note showing the range).
- **Ranking Bar:** horizontal bars in the amber ramp, FIS value as the only bar label, ⚠ at-risk badge on bottom-3. Axis starts at 35 to emphasize spread.
- **Soil Chart:** two side-by-side panels — pH with a dashed reference line at 6.5 labeled "optimum"; OM% with the grower median line. Same field order as the FIS ranking.
- **Scatter:** NDVI vs OM, bubble size = acreage, color = FIS via the same amber ramp.
- **Farm Map (progressive enhancement):** The primary geospatial view uses Plotly's MapLibre-based `scattermap` trace with Esri World Imagery satellite tiles (`https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}`) when internet is available. Field boundary polygons are overlaid with the same FIS amber ramp at ~65 % opacity. A toggle (Satellite / OpenStreetMap) is provided via Plotly updatemenus. Attribution: "Imagery © Esri — World Imagery". When offline, a clean fallback shows the same boundary polygons on plain cartesian axes with a muted note. Both figures are embedded in the HTML; connectivity is tested on page load by fetching a known tile with a 2.5 s timeout wrapped in try/catch.
- **Field Gallery:** A **small-multiples grid** (2 rows × 5 cols) that is always visible regardless of connectivity. Each mini-panel shows one field zoomed to its own extent, filled by the FIS ramp, with title "Field NN — FIS XX" and caption showing acres, dominant crop, and NDVI. CRS: WGS 84 (EPSG:4326).
- **Weather/Climate:** three stacked panels sharing the x-axis — (a) TMAX/TMIN lines with direct right-end labels in their own colors, (b) cumulative GDD, (c) daily precip bars. No dual axis, no global legend. Year toggle (2024/2025) anchored above the figure in paper coordinates, sharing a row with the title — never overlapping any panel or trace. Title and toggle both live in the reserved top margin (90 px). Vertical spacing (0.12) ensures each panel title clears the axis ticks of the panel above.
- **Captions:** one styled muted caption directly under each figure. Narrative callout boxes (insight boxes) are kept only where they add interpretation the caption does not; they use a gold left border and cream `#FBF8F1` background.
- **Methodology & Narrative:** formula, weights, per-field component table (at-risk rows highlighted), and written interpretation of actual computed patterns.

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

## 6. Changelog

- **Bug fix (Jul 2026):** The "Season Rainfall" KPI previously summed precipitation across all fields (168.2 in) because county-scale weather is identical per field. It now correctly shows the grower-average season precipitation (~16.8 in). Other KPIs were audited: Total Acreage correctly uses sum; Avg FIS, Avg NDVI, and Total Fields were already correct.
- **Design overhaul (Jul 2026):** Complete visual identity refresh — warm off-white page plane, deep-green header band with gold rule, one-hue sequential amber FIS ramp replacing the red→green rainbow, terracotta at-risk badges for bottom-3 fields, stat-tile KPI row with hero Avg FIS tile, small-multiples map grid, three-panel weather stack (no dual axis), split soil chart with reference lines, deduplicated captions, and responsive breakpoints.
- **Geospatial progressive enhancement (Jul 2026):** Offline-first guarantee preserved — the dashboard still renders with zero errors when Wi-Fi is off. When online, the Farm Map upgrades to a satellite view via Plotly `scattermap` (MapLibre) with Esri World Imagery tiles, auto-fit bounds, and a Satellite/OpenStreetMap layer toggle. Both the online map figure and the offline fallback are embedded in the HTML; a runtime tile-reachability test with 2.5 s timeout decides which to display. The Field Gallery (small-multiples per-field grid) is always visible. This addresses the "multiple map layers / advanced geospatial controls" stretch goal.
- **Color consistency (Jul 2026):** FIS is now encoded with a single one-hue amber sequential ramp everywhere — ranking bars, scatter color, field gallery fills, farm map fills (online and offline), and breakdown table accents. The green ramp is retired entirely for FIS encoding. The cream start (`#F0E0B8`) is slightly deepened for legibility on white cards; all fills carry dark outlines. At-risk terracotta (`#C05B3F`) accent remains distinguishable from the gold midpoint (`#C79A3B`) through hue separation and the mandatory ⚠ icon + label.
- **Geospatial polish (Jul 2026):** 
  - Ranking chart: at-risk badges moved from floating annotations (which overlapped axis labels) to inline encoding — ⚠ prefix on y-axis tick labels and terracotta "· at risk" suffix on bar value labels.
  - Soil panels: converted from vertical bars with rotated x labels to horizontal bars with unrotated field labels, matching the FIS ranking order. Reference lines converted to vertical (vline).
  - Farm Map: added centroid marker dots + number labels alongside polygon fills so fields are visible at any zoom level. White polygon casings for contrast against satellite tiles. scrollZoom disabled to prevent map scroll-capture trapping page scrolling; zoom remains available via double-click and focus interaction.
  - Layer toggle: buttons restyled with border, background, and proper spacing so they don't overlap each other or the title.
  - Weather toggle: similarly restyled with border and background, positioned to avoid collision with the title.
  - Collision sweep verified at ~1400px and ~800px widths: no text overlapping chart elements.
- **Weather figure structural fix (Jul 2026):**
  - Removed global horizontal legend (was overprinting the "Temperature" subplot title). TMAX and TMIN are now direct-labeled at their right ends in their own colors.
  - Year toggle moved fully outside the plot area — anchored at paper y=1.10, top-right, on the same row as the figure title annotation. Never overlaps any panel, title, or trace.
  - Top margin increased to 90 px to reserve space for title + toggle row. Vertical spacing increased to 0.12 so each panel title clears the axis ticks above.
  - Added `automargin=True` and `ticklabelstandoff=4` on axes to eliminate residual corner overlaps.
  - Headless-browser screenshot verification at 1400px and 800px (both years toggled): zero text-on-text or text-on-trace overlap confirmed before committing.
- **Weather toggle functional fix (Jul 2026):**
  - Root cause: updatemenu used `method="restyle"` which only toggled trace visibility, leaving x-axis range and annotations unchanged. When switching to 2024, the axis still spanned May–Sep 2025 (compressing 2024 data left), and the TMAX/TMIN direct-label annotations stayed pinned at their 2025 positions, appearing orphaned.
  - Fix: switched to `method="update"` so each button now applies BOTH a full trace-visibility array (enumerate every trace — 2025 traces on, 2024 off; vice-versa) AND a layout update that sets the shared x-axis range to the selected year's season (`xaxis3.range`: May 1 – Sep 30) and replaces the annotations list with that year's TMAX/TMIN labels at that year's line ends.
  - Removed stray "X" glyph (was from `showactive: True` default styling on inactive updatemenu buttons).
  - Verified with headless-browser screenshots: correct axis span for each year, only one year's data drawn, labels attached to line ends, no orphaned annotations, toggle works bidirectionally (2025→2024→2025).

## 7. AI Usage

- **OpenCode/Claude** were used for:
  - Scaffolding the Python module structure and path helpers.
  - Debugging rasterio/GeoJSON coordinate handling.
  - Iterating on Plotly figure layouts and JSON serialization for the HTML template.
  - Drafting documentation (GUIDE.md, README.md, DASHBOARD_INFO.md).
- **Student verification:** All numerical outputs, FIS formulas, thresholds, and narrative interpretations were reviewed against the actual computed data. The heat-day calibration, the within-grower weather homogeneity caveat, and the Nebraska CDL retry were all executed and confirmed manually.
