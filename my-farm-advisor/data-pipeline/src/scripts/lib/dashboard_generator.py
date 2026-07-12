"""Offline Grower Field Weather Dashboard generator.

Produces a single self-contained HTML file with no runtime external dependencies.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import math
import re
import sys
import tempfile
import textwrap
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import geopandas as gpd
import pandas as pd
import requests
from PIL import Image
from shapely.geometry import MultiPolygon, Polygon

logger = logging.getLogger(__name__)

# Colorblind-safe categorical palette
FIELD_COLORS = [
    "#1f77b4",
    "#ff7f0e",
    "#2ca02c",
    "#d62728",
    "#9467bd",
    "#8c564b",
    "#e377c2",
    "#7f7f7f",
    "#bcbd22",
    "#17becf",
]


def _resolve_color(index: int) -> str:
    return FIELD_COLORS[index % len(FIELD_COLORS)]


# ---------------------------------------------------------------------------
# Farm discovery
# ---------------------------------------------------------------------------

class FarmDiscoveryError(ValueError):
    pass


def _is_farm_dir(path: Path) -> bool:
    return (
        path.is_dir()
        and (path / "boundary" / "field_boundaries.geojson").exists()
        and (path / "fields").is_dir()
    )


def discover_farm_dir(
    farm_dir: str | Path | None = None,
    growers_dir: str | Path | None = None,
    env_root: str | None = None,
) -> Path:
    """Resolve a farm directory from explicit args, env, or auto-discovery.

    Precedence:
      1. Explicit --farm-dir
      2. Explicit --growers-dir (find single valid farm under it)
      3. DATA_PIPELINE_DATA_ROOT env var
      4. Auto-discovery under ~
    """
    if farm_dir is not None:
        p = Path(farm_dir).expanduser().resolve(strict=False)
        if not _is_farm_dir(p):
            raise FarmDiscoveryError(
                f"Provided farm-dir is not a valid farm directory: {p}"
            )
        return p

    if growers_dir is not None:
        root = Path(growers_dir).expanduser().resolve(strict=False)
        candidates = [d for d in root.rglob("farms/*") if _is_farm_dir(d)]
        if len(candidates) == 1:
            return candidates[0]
        if len(candidates) > 1:
            lines = "\n".join(f"  {c}" for c in candidates)
            raise FarmDiscoveryError(
                f"Multiple farms found under growers-dir. Use --farm-dir to select one:\n{lines}"
            )
        raise FarmDiscoveryError(f"No valid farm directories found under: {root}")

    if env_root is not None:
        root = Path(env_root).expanduser().resolve(strict=False) / "data-pipeline"
        candidates = [d for d in root.rglob("growers/*/farms/*") if _is_farm_dir(d)]
        if len(candidates) == 1:
            return candidates[0]
        if len(candidates) > 1:
            lines = "\n".join(f"  {c}" for c in candidates)
            raise FarmDiscoveryError(
                f"Multiple farms found under DATA_PIPELINE_DATA_ROOT. Use --farm-dir to select one:\n{lines}"
            )
        if candidates:
            return candidates[0]

    # Auto-discovery under home directory
    home = Path.home()
    runtime_candidates: list[Path] = []
    for candidate in home.rglob("data-pipeline"):
        if candidate.is_dir() and (candidate / "growers").is_dir():
            runtime_candidates.append(candidate)

    farm_candidates: list[Path] = []
    for rt in runtime_candidates:
        for farm_path in rt.rglob("growers/*/farms/*"):
            if _is_farm_dir(farm_path):
                farm_candidates.append(farm_path)

    if len(farm_candidates) == 1:
        return farm_candidates[0]
    if len(farm_candidates) > 1:
        lines = "\n".join(f"  {c}" for c in farm_candidates)
        raise FarmDiscoveryError(
            f"Multiple farms discovered under home directory. Use --farm-dir or --growers-dir:\n{lines}"
        )
    raise FarmDiscoveryError(
        "No valid farm directory found. Provide --farm-dir or ensure a runtime tree exists."
    )


# ---------------------------------------------------------------------------
# GeoJSON / geometry helpers
# ---------------------------------------------------------------------------

def _wgs84_to_mercator_point(lon: float, lat: float) -> tuple[float, float]:
    """Project WGS84 (EPSG:4326) to Web Mercator (EPSG:3857)."""
    x = math.radians(lon) * 6378137.0
    y = math.log(math.tan(math.pi / 4.0 + math.radians(lat) / 2.0)) * 6378137.0
    return (x, y)


def _polygon_to_mercator(poly: Polygon) -> list[list[tuple[float, float]]]:
    rings: list[list[tuple[float, float]]] = []
    coords = list(poly.exterior.coords)
    rings.append([_wgs84_to_mercator_point(lon, lat) for lon, lat in coords])
    for interior in poly.interiors:
        coords = list(interior.coords)
        rings.append([_wgs84_to_mercator_point(lon, lat) for lon, lat in coords])
    return rings


def _geometry_to_mercator_polygons(geom: Any) -> list[list[list[tuple[float, float]]]]:
    """Convert a shapely geometry to nested Mercator polygon rings."""
    if isinstance(geom, Polygon):
        return [[ring] for ring in _polygon_to_mercator(geom)]
    if isinstance(geom, MultiPolygon):
        result: list[list[list[tuple[float, float]]]] = []
        for p in geom.geoms:
            result.extend(_geometry_to_mercator_polygons(p))
        return result
    return []


def _farm_mercator_extent(
    geojson_path: Path, buffer_pct: float = 0.15
) -> tuple[float, float, float, float]:
    gdf = gpd.read_file(geojson_path)
    minx, miny, maxx, maxy = gdf.total_bounds
    p1 = _wgs84_to_mercator_point(minx, miny)
    p2 = _wgs84_to_mercator_point(maxx, maxy)
    merc_minx = min(p1[0], p2[0])
    merc_miny = min(p1[1], p2[1])
    merc_maxx = max(p1[0], p2[0])
    merc_maxy = max(p1[1], p2[1])
    dx = merc_maxx - merc_minx
    dy = merc_maxy - merc_miny
    merc_minx -= dx * buffer_pct
    merc_miny -= dy * buffer_pct
    merc_maxx += dx * buffer_pct
    merc_maxy += dy * buffer_pct
    return (merc_minx, merc_miny, merc_maxx, merc_maxy)


# ---------------------------------------------------------------------------
# Weather processing
# ---------------------------------------------------------------------------

def process_field_weather(csv_path: Path) -> list[dict[str, Any]]:
    """Read daily_weather.csv and return per-year weather records."""
    if not csv_path.exists():
        return []
    try:
        df = pd.read_csv(csv_path)
    except Exception as exc:
        logger.warning("Failed to read %s: %s", csv_path, exc)
        return []

    if df.empty or len(df.columns) <= 1:
        return []

    required = {"date", "t2m_min", "t2m_max", "prectotcorr"}
    available = set(df.columns.str.strip().str.lower())
    if not required.issubset(available):
        logger.warning("Missing required columns in %s", csv_path)
        return []

    # Normalize column names
    col_map = {c.lower(): c for c in df.columns}
    date_col = col_map.get("date", "date")
    tmin_col = col_map.get("t2m_min", "T2M_MIN")
    tmax_col = col_map.get("t2m_max", "T2M_MAX")
    rain_col = col_map.get("prectotcorr", "PRECTOTCORR")

    df[date_col] = pd.to_datetime(df[date_col], errors="coerce")
    df = df.dropna(subset=[date_col])
    if df.empty:
        return []

    df["year"] = df[date_col].dt.year
    df[tmin_col] = pd.to_numeric(df[tmin_col], errors="coerce")
    df[tmax_col] = pd.to_numeric(df[tmax_col], errors="coerce")
    df[rain_col] = pd.to_numeric(df[rain_col], errors="coerce")

    years = sorted(df["year"].dropna().unique().astype(int).tolist())
    results: list[dict[str, Any]] = []

    for year in years:
        ydf = df[df["year"] == year].copy()
        ydf = ydf.sort_values(date_col)
        ydf = ydf.dropna(subset=[tmin_col, tmax_col])
        if ydf.empty:
            continue

        # Last frost: latest day before July 1 where T2M_MIN <= 0.0
        pre_july = ydf[ydf[date_col] < pd.Timestamp(year=year, month=7, day=1)].copy()
        frosts = pre_july[pre_july[tmin_col] <= 0.0]
        if not frosts.empty:
            last_frost_row = frosts.iloc[-1]
            last_frost_date = last_frost_row[date_col]
        else:
            last_frost_date = pd.Timestamp(year=year, month=1, day=1)

        last_frost_doy = int(last_frost_date.dayofyear)
        last_frost_iso = last_frost_date.strftime("%Y-%m-%d")

        post_frost = ydf[ydf[date_col] >= last_frost_date].copy()
        if post_frost.empty:
            continue

        daily_records: list[dict[str, Any]] = []
        cum_gdd = 0.0
        cum_rain = 0.0
        for _, row in post_frost.iterrows():
            tmin = float(row[tmin_col])
            tmax = float(row[tmax_col])
            rain_mm = float(row[rain_col]) if pd.notna(row[rain_col]) else 0.0
            daily_gdd = max((tmax + tmin) / 2.0 - 10.0, 0.0)
            cum_gdd += daily_gdd
            daily_rain_in = rain_mm * 0.0393701
            cum_rain += daily_rain_in
            dt = cast(pd.Timestamp, row[date_col])
            daily_records.append(
                {
                    "date": dt.strftime("%Y-%m-%d"),
                    "dayOfYear": int(dt.dayofyear),
                    "dailyGdd": round(daily_gdd, 2),
                    "cumulativeGdd": round(cum_gdd, 2),
                    "dailyRainfallIn": round(daily_rain_in, 2),
                    "cumulativeRainfallIn": round(cum_rain, 2),
                }
            )

        results.append(
            {
                "year": year,
                "lastFrostDate": last_frost_iso,
                "lastFrostDoy": last_frost_doy,
                "daily": daily_records,
            }
        )

    return results


# ---------------------------------------------------------------------------
# Basemap tiles
# ---------------------------------------------------------------------------

TILE_URL_TEMPLATE = (
    "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
)


def _lonlat_to_tile_xy(lon: float, lat: float, zoom: int) -> tuple[float, float]:
    n = 2**zoom
    x = n * ((lon + 180.0) / 360.0)
    lat_rad = math.radians(lat)
    y = n * (1.0 - (math.log(math.tan(lat_rad) + (1.0 / math.cos(lat_rad))) / math.pi)) / 2.0
    return (x, y)


def _tile_xy_to_lonlat(tx: float, ty: float, zoom: int) -> tuple[float, float]:
    n = 2**zoom
    lon = tx / n * 360.0 - 180.0
    lat_rad = math.atan(math.sinh(math.pi * (1.0 - 2.0 * ty / n)))
    lat = math.degrees(lat_rad)
    return (lon, lat)


def _mercator_to_lonlat(mx: float, my: float) -> tuple[float, float]:
    lon = math.degrees(mx / 6378137.0)
    lat = math.degrees(2.0 * math.atan(math.exp(my / 6378137.0)) - math.pi / 2.0)
    return (lon, lat)


def _lonlat_to_mercator(lon: float, lat: float) -> tuple[float, float]:
    x = math.radians(lon) * 6378137.0
    y = math.log(math.tan(math.pi / 4.0 + math.radians(lat) / 2.0)) * 6378137.0
    return (x, y)


def _fetch_tile(x: int, y: int, z: int, timeout: int = 30, retries: int = 3) -> bytes | None:
    url = TILE_URL_TEMPLATE.format(z=z, y=y, x=x)
    for attempt in range(retries):
        try:
            resp = requests.get(url, timeout=timeout)
            resp.raise_for_status()
            return resp.content
        except Exception as exc:
            logger.warning("Tile fetch failed (attempt %d/%d): %s", attempt + 1, retries, exc)
    return None


def fetch_basemap_image(
    geojson_path: Path,
    target_width_px: int = 1500,
    max_tiles: int = 256,
    timeout: int = 30,
    retries: int = 3,
) -> tuple[bytes, tuple[float, float, float, float]] | None:
    """Fetch satellite tiles, stitch them, crop to farm bounds, return PNG bytes and Mercator bounds."""
    minx, miny, maxx, maxy = _farm_mercator_extent(geojson_path, buffer_pct=0.15)

    # Determine zoom level
    best_zoom = 1
    for z in range(1, 20):
        tl = _lonlat_to_tile_xy(*_mercator_to_lonlat(minx, maxy), z)
        br = _lonlat_to_tile_xy(*_mercator_to_lonlat(maxx, miny), z)
        tile_count_x = int(math.ceil(br[0])) - int(math.floor(tl[0])) + 1
        tile_count_y = int(math.ceil(br[1])) - int(math.floor(tl[1])) + 1
        total_tiles = tile_count_x * tile_count_y
        if total_tiles > max_tiles:
            best_zoom = max(1, z - 1)
            break
        est_width = tile_count_x * 256
        if est_width >= target_width_px:
            best_zoom = z
            break
        best_zoom = z

    z = best_zoom
    tl = _lonlat_to_tile_xy(*_mercator_to_lonlat(minx, maxy), z)
    br = _lonlat_to_tile_xy(*_mercator_to_lonlat(maxx, miny), z)
    x_min = int(math.floor(tl[0]))
    x_max = int(math.ceil(br[0]))
    y_min = int(math.floor(tl[1]))
    y_max = int(math.ceil(br[1]))

    tile_count_x = x_max - x_min + 1
    tile_count_y = y_max - y_min + 1
    if tile_count_x * tile_count_y > max_tiles:
        logger.warning(
            "Too many tiles requested (%d); skipping basemap.", tile_count_x * tile_count_y
        )
        return None

    # Stitch tiles
    stitched = Image.new("RGB", (tile_count_x * 256, tile_count_y * 256))
    for tx in range(x_min, x_max + 1):
        for ty in range(y_min, y_max + 1):
            data = _fetch_tile(tx, ty, z, timeout=timeout, retries=retries)
            if data is None:
                logger.warning("Failed to fetch tile %d/%d/%d; skipping basemap.", z, ty, tx)
                return None
            tile_img = Image.open(io.BytesIO(data))
            px = (tx - x_min) * 256
            py = (ty - y_min) * 256
            stitched.paste(tile_img, (px, py))

    # Compute crop box in pixels relative to the stitched image
    world_px = 256 * (2**z)
    origin_lon, origin_lat = _tile_xy_to_lonlat(x_min, y_min, z)
    origin_mx, origin_my = _lonlat_to_mercator(origin_lon, origin_lat)

    def mx_to_px(mx: float) -> float:
        return ((mx / (math.pi * 6378137.0) + 1.0) / 2.0 * world_px) - (
            (origin_mx / (math.pi * 6378137.0) + 1.0) / 2.0 * world_px
        )

    def my_to_px(my: float) -> float:
        return ((1.0 - (my / (math.pi * 6378137.0) + 1.0) / 2.0) * world_px) - (
            (1.0 - (origin_my / (math.pi * 6378137.0) + 1.0) / 2.0) * world_px
        )

    left = mx_to_px(minx)
    right = mx_to_px(maxx)
    top = my_to_px(maxy)
    bottom = my_to_px(miny)

    crop_box = (left, top, right, bottom)
    crop_box = tuple(max(0, v) for v in crop_box)
    crop_box = (
        crop_box[0],
        crop_box[1],
        min(stitched.width, crop_box[2]),
        min(stitched.height, crop_box[3]),
    )
    if crop_box[2] <= crop_box[0] or crop_box[3] <= crop_box[1]:
        logger.warning("Invalid crop box; skipping basemap.")
        return None

    cropped = stitched.crop(crop_box)
    buf = io.BytesIO()
    cropped.save(buf, format="PNG")
    return (buf.getvalue(), (minx, miny, maxx, maxy))


# ---------------------------------------------------------------------------
# Plotly bundle
# ---------------------------------------------------------------------------

PLOTLY_CDN = "https://cdn.plot.ly/plotly-2.35.2.min.js"
PLOTLY_CACHE_FILENAME = "plotly-2.35.2.min.js"


def _plotly_cache_path(runtime_base: Path) -> Path:
    return runtime_base / "shared" / "reference" / PLOTLY_CACHE_FILENAME


def get_plotly_bundle(runtime_base: Path) -> str:
    """Return the Plotly JS bundle as a string, downloading and caching if necessary."""
    cache = _plotly_cache_path(runtime_base)
    if cache.exists():
        return cache.read_text(encoding="utf-8")

    logger.info("Downloading Plotly bundle from %s", PLOTLY_CDN)
    try:
        resp = requests.get(PLOTLY_CDN, timeout=120)
        resp.raise_for_status()
    except Exception as exc:
        raise RuntimeError(f"Failed to download Plotly bundle: {exc}") from exc

    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(resp.text, encoding="utf-8")
    return resp.text


# ---------------------------------------------------------------------------
# Dashboard data model
# ---------------------------------------------------------------------------

def build_dashboard_data(
    farm_dir: Path,
    basemap_available: bool,
) -> dict[str, Any]:
    boundary_path = farm_dir / "boundary" / "field_boundaries.geojson"
    gdf = gpd.read_file(boundary_path)

    farm_json_path = farm_dir / "farm.json"
    farm_meta: dict[str, Any] = {}
    if farm_json_path.exists():
        try:
            farm_meta = json.loads(farm_json_path.read_text(encoding="utf-8"))
        except Exception:
            pass

    farm_id = farm_dir.name
    farm_name = farm_meta.get("display_name", farm_id.replace("-", " ").title())

    fields_dir = farm_dir / "fields"
    field_dirs = sorted([d for d in fields_dir.iterdir() if d.is_dir()])

    fields: list[dict[str, Any]] = []
    weather_by_field_year: list[dict[str, Any]] = []

    for idx, fdir in enumerate(field_dirs):
        field_slug = fdir.name
        field_json_path = fdir / "field.json"
        field_meta: dict[str, Any] = {}
        if field_json_path.exists():
            try:
                field_meta = json.loads(field_json_path.read_text(encoding="utf-8"))
            except Exception:
                pass

        display_name = field_meta.get("display_name", field_slug)

        # Find matching boundary feature
        feat = gdf[gdf["field_id"] == field_slug]
        if feat.empty:
            feat = gdf[gdf["field_id"] == field_slug.replace("osm-", "OSM_")]
        if feat.empty:
            feat = gdf[gdf["field_id"].astype(str).str.lower() == field_slug.lower()]

        acres: float | None = None
        mercator_polygons: list[list[list[tuple[float, float]]]] = []
        if not feat.empty:
            geom = feat.iloc[0].geometry
            acres = float(feat.iloc[0].get("area_acres", math.nan))
            if math.isnan(acres):
                acres = None
            mercator_polygons = _geometry_to_mercator_polygons(geom)
        else:
            logger.warning("No boundary geometry found for field %s", field_slug)

        weather_records = process_field_weather(fdir / "weather" / "daily_weather.csv")
        available_years = [r["year"] for r in weather_records]
        has_weather = bool(available_years)

        color = _resolve_color(idx)
        fields.append(
            {
                "fieldId": field_slug,
                "fieldName": display_name,
                "acres": acres,
                "color": color,
                "mercatorPolygons": mercator_polygons,
                "hasWeatherData": has_weather,
                "availableYears": available_years,
            }
        )

        for rec in weather_records:
            weather_by_field_year.append(
                {
                    "fieldId": field_slug,
                    "year": rec["year"],
                    "lastFrostDate": rec["lastFrostDate"],
                    "lastFrostDoy": rec["lastFrostDoy"],
                    "daily": rec["daily"],
                    "color": color,
                }
            )

    return {
        "farm": {
            "farmId": farm_id,
            "farmName": farm_name,
            "generatedAt": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "basemapAvailable": basemap_available,
        },
        "fields": fields,
        "weatherByFieldYear": weather_by_field_year,
    }


# ---------------------------------------------------------------------------
# HTML rendering
# ---------------------------------------------------------------------------

def _render_html(
    dashboard_data: dict[str, Any],
    plotly_bundle: str,
    basemap_png_b64: str | None,
    basemap_bounds: tuple[float, float, float, float] | None,
) -> str:
    data_json = json.dumps(dashboard_data, indent=2)
    basemap_js = "null"
    if basemap_png_b64 and basemap_bounds:
        basemap_js = json.dumps(
            {
                "image": f"data:image/png;base64,{basemap_png_b64}",
                "bounds": {
                    "x0": basemap_bounds[0],
                    "y0": basemap_bounds[1],
                    "x1": basemap_bounds[2],
                    "y1": basemap_bounds[3],
                },
            }
        )

    html = textwrap.dedent(f"""\
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Grower Field Weather Dashboard</title>
<style>
html, body {{
  margin: 0; padding: 0; height: 100%;
  background: #f4f5f7; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  color: #222;
}}
header {{
  background: #fff; border-bottom: 1px solid #ddd; padding: 12px 18px;
  display: flex; align-items: center; gap: 16px; flex-wrap: wrap;
}}
header h1 {{
  margin: 0; font-size: 18px; font-weight: 600; letter-spacing: 0.2px;
}}
header .subtitle {{
  margin: 0; font-size: 13px; color: #555; flex: 1 1 auto;
}}
.controls {{
  display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
}}
.dropdown {{
  position: relative; display: inline-block;
}}
.dropdown-toggle {{
  background: #fff; border: 1px solid #ccc; border-radius: 4px;
  padding: 6px 10px; font-size: 13px; cursor: pointer; min-width: 140px;
  display: flex; align-items: center; justify-content: space-between;
}}
.dropdown-toggle:focus {{
  outline: 2px solid #1f77b4; outline-offset: 1px;
}}
.dropdown-menu {{
  display: none; position: absolute; top: 100%; left: 0; z-index: 1000;
  background: #fff; border: 1px solid #ccc; border-radius: 4px;
  min-width: 220px; max-height: 300px; overflow-y: auto;
  box-shadow: 0 4px 8px rgba(0,0,0,0.08);
}}
.dropdown.open .dropdown-menu {{ display: block; }}
.dropdown-item {{
  padding: 6px 10px; font-size: 13px; cursor: pointer;
  display: flex; align-items: center; gap: 6px;
}}
.dropdown-item:hover {{ background: #f0f0f0; }}
.dropdown-item input[type="checkbox"] {{
  margin: 0; cursor: pointer;
}}
.dropdown-actions {{
  padding: 6px 10px; border-top: 1px solid #eee;
  display: flex; gap: 8px; font-size: 12px;
}}
.dropdown-actions button {{
  background: none; border: none; color: #1f77b4; cursor: pointer; padding: 2px 4px;
}}
.dropdown-actions button:hover {{ text-decoration: underline; }}
.summary {{
  font-size: 12px; color: #666;
}}
.reset-btn {{
  background: #fff; border: 1px solid #ccc; border-radius: 4px;
  padding: 6px 10px; font-size: 13px; cursor: pointer;
}}
.reset-btn:hover {{ background: #f8f8f8; }}
.main {{
  display: flex; height: calc(100% - 60px);
}}
@media (max-width: 900px) {{
  .main {{ flex-direction: column; height: auto; }}
}}
.panel {{
  flex: 1 1 50%; background: #fff; border: 1px solid #ddd;
  margin: 8px; border-radius: 6px; overflow: hidden;
  display: flex; flex-direction: column;
}}
.panel-header {{
  padding: 8px 12px; border-bottom: 1px solid #eee;
  font-size: 14px; font-weight: 600;
}}
.plot-container {{
  flex: 1 1 auto; min-height: 300px;
}}
.basemap-note {{
  padding: 6px 12px; font-size: 12px; color: #666; background: #fafafa;
  border-bottom: 1px solid #eee;
}}
.empty-state {{
  display: flex; align-items: center; justify-content: center;
  height: 100%; color: #888; font-size: 14px;
}}
</style>
</head>
<body>
<header>
  <div>
    <h1>Grower Field Weather Dashboard</h1>
    <div class="subtitle" id="subtitle"></div>
  </div>
  <div class="controls">
    <div class="dropdown" id="field-dropdown">
      <button class="dropdown-toggle" id="field-toggle" aria-haspopup="true" aria-expanded="false">Fields</button>
      <div class="dropdown-menu" id="field-menu"></div>
    </div>
    <div class="dropdown" id="year-dropdown">
      <button class="dropdown-toggle" id="year-toggle" aria-haspopup="true" aria-expanded="false">Years</button>
      <div class="dropdown-menu" id="year-menu"></div>
    </div>
    <div class="summary" id="summary"></div>
    <button class="reset-btn" id="reset-btn">Reset view</button>
  </div>
</header>
<div class="main">
  <div class="panel">
    <div class="panel-header">Field Map</div>
    <div class="basemap-note" id="basemap-note" style="display:none;">Satellite imagery unavailable — showing neutral map background.</div>
    <div class="plot-container" id="map"></div>
  </div>
  <div class="panel" style="display:flex; flex-direction:column;">
    <div class="panel-header">Growing Degree Days</div>
    <div class="plot-container" id="gdd-chart"></div>
    <div class="panel-header">Rainfall</div>
    <div class="plot-container" id="rain-chart"></div>
  </div>
</div>
<script>
{plotly_bundle}
</script>
<script>
(function() {{
  var DASHBOARD_DATA = {data_json};
  var BASEMAP = {basemap_js};

  var fields = DASHBOARD_DATA.fields;
  var weather = DASHBOARD_DATA.weatherByFieldYear;
  var farm = DASHBOARD_DATA.farm;

  var colorMap = {{}};
  fields.forEach(function(f) {{ colorMap[f.fieldId] = f.color; }});

  var allFieldIds = fields.map(function(f) {{ return f.fieldId; }});
  var allYears = Array.from(new Set(weather.map(function(w) {{ return w.year; }}))).sort(function(a,b){{return a-b;}});

  var defaultYear = allYears.indexOf(2025) >= 0 ? 2025 : (allYears.length ? allYears[allYears.length - 1] : null);

  var selectedFields = allFieldIds.slice();
  var selectedYears = defaultYear !== null ? [defaultYear] : [];
  var sharedXRange = [80, 320];

  function updateSubtitle() {{
    var el = document.getElementById('subtitle');
    el.textContent = farm.farmName + ' — generated ' + farm.generatedAt;
  }}

  function updateSummary() {{
    var el = document.getElementById('summary');
    var fCount = selectedFields.length;
    var yCount = selectedYears.length;
    var combos = weather.filter(function(w) {{
      return selectedFields.indexOf(w.fieldId) >= 0 && selectedYears.indexOf(w.year) >= 0;
    }}).length;
    el.textContent = fCount + ' field' + (fCount !== 1 ? 's' : '') + ', ' + yCount + ' year' + (yCount !== 1 ? 's' : '') + ', ' + combos + ' series';
  }}

  function buildDropdownMenu(menuId, items, selectedSet, onChange) {{
    var menu = document.getElementById(menuId);
    menu.innerHTML = '';
    var actions = document.createElement('div');
    actions.className = 'dropdown-actions';
    var selectAll = document.createElement('button');
    selectAll.textContent = 'Select all';
    selectAll.onclick = function() {{
      items.forEach(function(it) {{ selectedSet.add(it.id); }});
      onChange();
      buildDropdownMenu(menuId, items, selectedSet, onChange);
    }};
    var clearAll = document.createElement('button');
    clearAll.textContent = 'Clear all';
    clearAll.onclick = function() {{
      items.forEach(function(it) {{ selectedSet.delete(it.id); }});
      onChange();
      buildDropdownMenu(menuId, items, selectedSet, onChange);
    }};
    actions.appendChild(selectAll);
    actions.appendChild(clearAll);
    menu.appendChild(actions);

    items.forEach(function(it) {{
      var row = document.createElement('div');
      row.className = 'dropdown-item';
      var cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = selectedSet.has(it.id);
      cb.onchange = function() {{
        if (cb.checked) selectedSet.add(it.id); else selectedSet.delete(it.id);
        onChange();
        buildDropdownMenu(menuId, items, selectedSet, onChange);
      }};
      var label = document.createElement('span');
      label.textContent = it.label;
      row.appendChild(cb);
      row.appendChild(label);
      menu.appendChild(row);
    }});
  }}

  var fieldSet = new Set(selectedFields);
  var yearSet = new Set(selectedYears);

  function syncSets() {{
    selectedFields = Array.from(fieldSet);
    selectedYears = Array.from(yearSet);
  }}

  function renderControls() {{
    var fieldItems = fields.map(function(f) {{
      return {{ id: f.fieldId, label: f.fieldName + (f.hasWeatherData ? '' : ' (no data)') }};
    }});
    buildDropdownMenu('field-menu', fieldItems, fieldSet, function() {{
      syncSets();
      renderAll();
    }});

    var yearItems = allYears.map(function(y) {{
      return {{ id: y, label: String(y) }};
    }});
    buildDropdownMenu('year-menu', yearItems, yearSet, function() {{
      syncSets();
      renderAll();
    }});

    document.getElementById('field-toggle').textContent = 'Fields (' + selectedFields.length + ')';
    document.getElementById('year-toggle').textContent = 'Years (' + selectedYears.length + ')';
  }}

  function setupDropdown(id, toggleId) {{
    var dd = document.getElementById(id);
    var toggle = document.getElementById(toggleId);
    toggle.addEventListener('click', function(e) {{
      e.stopPropagation();
      dd.classList.toggle('open');
    }});
    document.addEventListener('click', function() {{ dd.classList.remove('open'); }});
    dd.addEventListener('click', function(e) {{ e.stopPropagation(); }});
  }}

  setupDropdown('field-dropdown', 'field-toggle');
  setupDropdown('year-dropdown', 'year-toggle');

  function mercatorExtentForSelection() {{
    var active = fields.filter(function(f) {{ return selectedFields.indexOf(f.fieldId) >= 0; }});
    if (!active.length) return null;
    var minx = Infinity, miny = Infinity, maxx = -Infinity, maxy = -Infinity;
    active.forEach(function(f) {{
      f.mercatorPolygons.forEach(function(poly) {{
        poly.forEach(function(ring) {{
          ring.forEach(function(pt) {{
            minx = Math.min(minx, pt[0]);
            miny = Math.min(miny, pt[1]);
            maxx = Math.max(maxx, pt[0]);
            maxy = Math.max(maxy, pt[1]);
          }});
        }});
      }});
    }});
    var dx = maxx - minx;
    var dy = maxy - miny;
    return [minx - dx * 0.2, miny - dy * 0.2, maxx + dx * 0.2, maxy + dy * 0.2];
  }}

  function renderMap() {{
    var traces = [];
    fields.forEach(function(f) {{
      var isSelected = selectedFields.indexOf(f.fieldId) >= 0;
      var alpha = isSelected ? '99' : '22';
      var lineWidth = isSelected ? 2.5 : 1;
      var fillColor = f.color + alpha;
      f.mercatorPolygons.forEach(function(poly, pi) {{
        var xs = [];
        var ys = [];
        poly.forEach(function(ring) {{
          ring.forEach(function(pt) {{
            xs.push(pt[0]);
            ys.push(pt[1]);
          }});
          xs.push(null);
          ys.push(null);
        }});
        traces.push({{
          x: xs,
          y: ys,
          mode: 'lines',
          fill: 'toself',
          fillcolor: fillColor,
          line: {{ color: f.color, width: lineWidth }},
          name: f.fieldName,
          hoverinfo: 'text',
          text: f.fieldName + (f.acres ? ' — ' + f.acres.toFixed(1) + ' ac' : ''),
          customdata: [f.fieldId],
          showlegend: false,
        }});
      }});
    }});

    var images = [];
    if (BASEMAP) {{
      images.push({{
        source: BASEMAP.image,
        xref: 'x',
        yref: 'y',
        x: BASEMAP.bounds.x0,
        y: BASEMAP.bounds.y1,
        sizex: BASEMAP.bounds.x1 - BASEMAP.bounds.x0,
        sizey: BASEMAP.bounds.y1 - BASEMAP.bounds.y0,
        sizing: 'stretch',
        layer: 'below',
        opacity: 1,
      }});
      document.getElementById('basemap-note').style.display = 'none';
    }} else {{
      document.getElementById('basemap-note').style.display = 'block';
    }}

    var ext = mercatorExtentForSelection();
    if (!ext) {{
      ext = [0, 0, 1, 1];
    }}

    var layout = {{
      margin: {{ t: 10, b: 10, l: 10, r: 10 }},
      xaxis: {{ visible: false, range: [ext[0], ext[2]], scaleanchor: 'y', scaleratio: 1 }},
      yaxis: {{ visible: false, range: [ext[1], ext[3]] }},
      images: images,
      paper_bgcolor: '#fff',
      plot_bgcolor: BASEMAP ? '#fff' : '#e8e8e8',
      hovermode: 'closest',
      dragmode: 'pan',
    }};

    var config = {{ displayModeBar: false, responsive: true }};
    Plotly.newPlot('map', traces, layout, config).then(function(gd) {{
      gd.on('plotly_click', function(data) {{
        if (data.points && data.points.length) {{
          var fid = data.points[0].customdata;
          if (fid) {{
            if (fieldSet.has(fid)) fieldSet.delete(fid); else fieldSet.add(fid);
            syncSets();
            renderAll();
          }}
        }}
      }});
    }});
  }}

  function activeWeather() {{
    return weather.filter(function(w) {{
      return selectedFields.indexOf(w.fieldId) >= 0 && selectedYears.indexOf(w.year) >= 0 && w.daily.length;
    }});
  }}

  function renderGddChart() {{
    var active = activeWeather();
    var container = document.getElementById('gdd-chart');
    if (!active.length) {{
      container.innerHTML = '<div class="empty-state">Select fields and years with weather data to view GDD.</div>';
      return;
    }}

    var traces = [];
    var shapes = [];
    active.forEach(function(w) {{
      var xs = w.daily.map(function(d) {{ return d.dayOfYear; }});
      var ys = w.daily.map(function(d) {{ return d.cumulativeGdd; }});
      var dates = w.daily.map(function(d) {{ return d.date; }});
      traces.push({{
        x: xs,
        y: ys,
        mode: 'lines',
        name: w.fieldId + ' ' + w.year,
        line: {{ color: colorMap[w.fieldId], width: 2 }},
        customdata: dates,
        hovertemplate: '<b>%{{fullData.name}}</b><br>Date: %{{customdata}}<br>DOY: %{{x}}<br>Cumulative GDD: %{{y:.1f}}<extra></extra>',
      }});
      shapes.push({{
        type: 'line',
        x0: w.lastFrostDoy,
        x1: w.lastFrostDoy,
        y0: 0,
        y1: 1,
        yref: 'paper',
        line: {{ color: colorMap[w.fieldId], width: 1, dash: 'dot' }},
        opacity: 0.6,
      }});
    }});

    var layout = {{
      margin: {{ t: 30, b: 40, l: 50, r: 20 }},
      xaxis: {{ title: 'Day of Year', dtick: 30, range: sharedXRange.slice(), fixedrange: false }},
      yaxis: {{ title: 'Cumulative GDD (base 10°C)' }},
      legend: {{ orientation: 'h', y: 1.1, x: 1, xanchor: 'right' }},
      shapes: shapes,
      paper_bgcolor: '#fff',
      plot_bgcolor: '#fff',
    }};

    var config = {{ displayModeBar: false, responsive: true }};
    Plotly.newPlot('gdd-chart', traces, layout, config).then(function(gd) {{
      gd.on('plotly_relayout', function(eventData) {{
        if (eventData['xaxis.range[0]'] !== undefined) {{
          sharedXRange[0] = eventData['xaxis.range[0]'];
          sharedXRange[1] = eventData['xaxis.range[1]'];
          syncOtherCharts('gdd-chart');
        }}
      }});
    }});
  }}

  function renderRainChart() {{
    var active = activeWeather();
    var container = document.getElementById('rain-chart');
    if (!active.length) {{
      container.innerHTML = '<div class="empty-state">Select fields and years with weather data to view rainfall.</div>';
      return;
    }}

    var barTraces = [];
    var lineTraces = [];
    active.forEach(function(w) {{
      var xs = w.daily.map(function(d) {{ return d.dayOfYear; }});
      var dailyRain = w.daily.map(function(d) {{ return d.dailyRainfallIn; }});
      var cumRain = w.daily.map(function(d) {{ return d.cumulativeRainfallIn; }});
      var dates = w.daily.map(function(d) {{ return d.date; }});
      var color = colorMap[w.fieldId];

      barTraces.push({{
        x: xs,
        y: dailyRain,
        type: 'bar',
        name: w.fieldId + ' ' + w.year + ' daily',
        marker: {{ color: color, opacity: 0.25 }},
        customdata: dates,
        hovertemplate: '<b>%{{fullData.name}}</b><br>Date: %{{customdata}}<br>DOY: %{{x}}<br>Daily: %{{y:.2f}} in<extra></extra>',
        yaxis: 'y',
        showlegend: false,
      }});

      lineTraces.push({{
        x: xs,
        y: cumRain,
        mode: 'lines',
        name: w.fieldId + ' ' + w.year,
        line: {{ color: color, width: 2 }},
        customdata: dates,
        hovertemplate: '<b>%{{fullData.name}}</b><br>Date: %{{customdata}}<br>DOY: %{{x}}<br>Cumulative: %{{y:.2f}} in<extra></extra>',
        yaxis: 'y2',
      }});
    }});

    var layout = {{
      margin: {{ t: 30, b: 40, l: 50, r: 50 }},
      xaxis: {{ title: 'Day of Year', dtick: 30, range: sharedXRange.slice(), fixedrange: false }},
      yaxis: {{ title: 'Daily rainfall (in)', side: 'left', showgrid: false }},
      yaxis2: {{ title: 'Cumulative rainfall (in)', overlaying: 'y', side: 'right', showgrid: true }},
      legend: {{ orientation: 'h', y: 1.1, x: 1, xanchor: 'right' }},
      barmode: 'group',
      paper_bgcolor: '#fff',
      plot_bgcolor: '#fff',
    }};

    var config = {{ displayModeBar: false, responsive: true }};
    Plotly.newPlot('rain-chart', barTraces.concat(lineTraces), layout, config).then(function(gd) {{
      gd.on('plotly_relayout', function(eventData) {{
        if (eventData['xaxis.range[0]'] !== undefined) {{
          sharedXRange[0] = eventData['xaxis.range[0]'];
          sharedXRange[1] = eventData['xaxis.range[1]'];
          syncOtherCharts('rain-chart');
        }}
      }});
    }});
  }}

  var syncing = false;
  function syncOtherCharts(sourceId) {{
    if (syncing) return;
    syncing = true;
    var ids = ['gdd-chart', 'rain-chart'];
    ids.forEach(function(id) {{
      if (id === sourceId) return;
      var el = document.getElementById(id);
      if (el && el.data) {{
        Plotly.relayout(el, {{ 'xaxis.range': sharedXRange.slice() }});
      }}
    }});
    setTimeout(function() {{ syncing = false; }}, 50);
  }}

  function renderAll() {{
    updateSubtitle();
    updateSummary();
    renderControls();
    renderMap();
    renderGddChart();
    renderRainChart();
  }}

  document.getElementById('reset-btn').addEventListener('click', function() {{
    fieldSet = new Set(allFieldIds);
    yearSet = new Set(defaultYear !== null ? [defaultYear] : []);
    syncSets();
    sharedXRange = [80, 320];
    renderAll();
  }});

  updateSubtitle();
  updateSummary();
  renderControls();
  renderMap();
  renderGddChart();
  renderRainChart();
}})();
</script>
</body>
</html>
""")
    return html


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def generate_dashboard(
    farm_dir: Path,
    output_path: Path | None = None,
    no_basemap: bool = False,
    runtime_base: Path | None = None,
) -> Path:
    """Generate a self-contained weather dashboard HTML file.

    Args:
        farm_dir: Validated farm directory path.
        output_path: Explicit output path; defaults to farm dashboards dir.
        no_basemap: Skip satellite basemap acquisition.
        runtime_base: Runtime base for caching Plotly bundle.

    Returns:
        Path to the generated HTML file.
    """
    farm_dir = farm_dir.resolve(strict=False)
    if not _is_farm_dir(farm_dir):
        raise FarmDiscoveryError(f"Invalid farm directory: {farm_dir}")

    farm_id = farm_dir.name
    if output_path is None:
        # Use project convention: farm_dir / derived / dashboards / <farm-id>_dashboard.html
        dashboards_dir = farm_dir / "derived" / "dashboards"
        dashboards_dir.mkdir(parents=True, exist_ok=True)
        output_path = dashboards_dir / f"{farm_id}_dashboard.html"
    else:
        output_path = Path(output_path).expanduser().resolve(strict=False)
        output_path.parent.mkdir(parents=True, exist_ok=True)

    if runtime_base is None:
        # Infer runtime base from farm_dir: growers/<grower>/farms/<farm>
        # Walk up to find data-pipeline root
        parts = farm_dir.parts
        if "growers" in parts:
            idx = parts.index("growers")
            runtime_base = Path(*parts[: idx - 1]) if idx > 0 else farm_dir
        else:
            runtime_base = farm_dir

    # Determine basemap
    basemap_b64: str | None = None
    basemap_bounds: tuple[float, float, float, float] | None = None
    basemap_available = False
    if not no_basemap:
        boundary_path = farm_dir / "boundary" / "field_boundaries.geojson"
        result = fetch_basemap_image(boundary_path)
        if result is not None:
            png_bytes, bounds = result
            basemap_b64 = base64.b64encode(png_bytes).decode("ascii")
            basemap_bounds = bounds
            basemap_available = True
            logger.info("Basemap acquired successfully.")
        else:
            logger.warning("Basemap acquisition failed; dashboard will use neutral background.")
    else:
        logger.info("Basemap skipped per --no-basemap.")

    # Build data model
    dashboard_data = build_dashboard_data(farm_dir, basemap_available=basemap_available)
    field_count = len(dashboard_data["fields"])
    weather_records = len(dashboard_data["weatherByFieldYear"])
    logger.info(
        "Farm %s: %d fields, %d field-year weather records",
        farm_id,
        field_count,
        weather_records,
    )

    # Get Plotly bundle
    plotly_bundle = get_plotly_bundle(runtime_base)

    # Render HTML
    html = _render_html(dashboard_data, plotly_bundle, basemap_b64, basemap_bounds)

    # Atomic write
    tmp_path = output_path.with_suffix(output_path.suffix + ".tmp")
    tmp_path.write_text(html, encoding="utf-8")
    tmp_path.replace(output_path)
    logger.info("Dashboard written to %s", output_path)
    return output_path
