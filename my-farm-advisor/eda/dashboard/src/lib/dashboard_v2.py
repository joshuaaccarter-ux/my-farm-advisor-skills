"""
Row Crop Intelligence Data Dashboard — integration, scoring, and HTML generation.

Produces one self-contained interactive HTML file per grower using inline Plotly.
"""
from __future__ import annotations

import json
import logging
import math
import os
import sys
import textwrap
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.mask import mask
from shapely.geometry import mapping

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Path helpers (runtime import)
# ---------------------------------------------------------------------------
_RUNTIME_SCRIPTS = Path(os.environ.get("DATA_PIPELINE_DATA_ROOT", "/home/coder/my-farm-advisor-runtime")) / "data-pipeline" / "src" / "scripts"
sys.path.insert(0, str(_RUNTIME_SCRIPTS))
sys.path.insert(0, str(_RUNTIME_SCRIPTS / "lib"))

from paths import (  # noqa: E402
    farm_boundary_path,
    farm_cdl_preferred_full_composition_path,
    farm_dir,
    field_boundary_path,
    field_dir,
    field_soil_summary_path,
    field_weather_path,
    grower_dir,
)

# ---------------------------------------------------------------------------
# Season constants
# ---------------------------------------------------------------------------
SEASON_START_MONTH, SEASON_START_DAY = 5, 1
SEASON_END_MONTH, SEASON_END_DAY = 9, 30
GDD_BASE_C = 10.0
GDD_BASE_F = 50.0
PRECIP_TARGET_IN = 20.0
HEAT_SCALE_DAYS = 60.0  # global linear scale denominator

# Path to locally installed Plotly for offline embedding
_PLOTLY_JS_PATH = Path(os.environ.get("DATA_PIPELINE_DATA_ROOT", "/home/coder/my-farm-advisor-runtime")) / "data-pipeline" / ".venv" / "lib" / "python3.12" / "site-packages" / "plotly" / "package_data" / "plotly.min.js"

def _get_plotly_js() -> str:
    if _PLOTLY_JS_PATH.exists():
        return _PLOTLY_JS_PATH.read_text(encoding="utf-8")
    logger.warning("plotly.min.js not found at %s; falling back to CDN placeholder (broken offline).", _PLOTLY_JS_PATH)
    return ""

DRAINAGE_SCORES: dict[str, int] = {
    "Well drained": 30,
    "Moderately well drained": 22,
    "Somewhat poorly drained": 12,
    "Poorly drained": 0,
}


def _season_mask(df: pd.DataFrame, year: int) -> pd.Series:
    start = pd.Timestamp(year=year, month=SEASON_START_MONTH, day=SEASON_START_DAY)
    end = pd.Timestamp(year=year, month=SEASON_END_MONTH, day=SEASON_END_DAY)
    return (df["date"] >= start) & (df["date"] <= end)


def _compute_ndvi_mean(field_slug: str, grower_slug: str, farm_slug: str, year: int = 2025) -> float | None:
    boundary_path = field_boundary_path(grower_slug, farm_slug, field_slug)
    if not boundary_path.exists():
        return None
    features_dir = field_dir(grower_slug, farm_slug, field_slug) / "derived" / "features"
    candidates = list(features_dir.glob(f"ndvi_year_{year}_composite.tif"))
    if not candidates:
        candidates = list(features_dir.glob("ndvi_year_*_composite.tif"))
    if not candidates:
        return None
    try:
        gdf = gpd.read_file(boundary_path)
        geom = [mapping(gdf.iloc[0].geometry)]
        with rasterio.open(candidates[0]) as src:
            out_image, _ = mask(src, geom, crop=True, nodata=src.nodata)
            arr = out_image[0]
            valid = arr[(arr != src.nodata) & (~np.isnan(arr))]
            if len(valid) == 0:
                return None
            return float(np.mean(valid))
    except Exception as exc:
        logger.warning("NDVI read failed for %s: %s", field_slug, exc)
        return None


def _load_weather_stats(field_slug: str, grower_slug: str, farm_slug: str, year: int = 2025) -> dict[str, Any]:
    csv_path = field_weather_path(grower_slug, farm_slug, field_slug)
    if not csv_path.exists():
        return {}
    df = pd.read_csv(csv_path)
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna(subset=["date"])
    mask_ = _season_mask(df, year)
    season = df.loc[mask_].copy()
    if season.empty:
        return {}
    season["gdd"] = ((season["T2M_MAX"] + season["T2M_MIN"]) / 2.0 - GDD_BASE_C).clip(lower=0.0)
    total_gdd = float(season["gdd"].sum())
    precip_mm = float(season["PRECTOTCORR"].sum())
    precip_in = precip_mm * 0.0393701
    tmax_mean = float(season["T2M_MAX"].mean())
    tmin_mean = float(season["T2M_MIN"].mean())
    tmean_mean = float(season["T2M"].mean())
    heat_days = int((season["T2M_MAX"] > 32.0).sum())
    return {
        "season_gdd": round(total_gdd, 1),
        "season_precip_in": round(precip_in, 2),
        "season_precip_mm": round(precip_mm, 1),
        "season_tmax_mean_c": round(tmax_mean, 2),
        "season_tmin_mean_c": round(tmin_mean, 2),
        "season_tmean_mean_c": round(tmean_mean, 2),
        "season_heat_days_32c": heat_days,
    }


def _load_soil(field_slug: str, grower_slug: str, farm_slug: str) -> dict[str, Any]:
    csv_path = field_soil_summary_path(grower_slug, farm_slug, field_slug)
    if not csv_path.exists():
        return {}
    df = pd.read_csv(csv_path)
    if df.empty:
        return {}
    row = df.iloc[0]
    return {
        "soil_ph": float(row.get("avg_ph", math.nan)) if pd.notna(row.get("avg_ph")) else None,
        "soil_om_pct": float(row.get("avg_om_pct", math.nan)) if pd.notna(row.get("avg_om_pct")) else None,
        "soil_cec": float(row.get("avg_cec", math.nan)) if pd.notna(row.get("avg_cec")) else None,
        "soil_aws_in": float(row.get("total_aws_inches", math.nan)) if pd.notna(row.get("total_aws_inches")) else None,
        "soil_dominant": str(row.get("dominant_soil", "")),
        "soil_drainage_class": str(row.get("drainage_class", "")),
        "soil_erosion_risk": str(row.get("erosion_risk", "")),
    }


def _load_dominant_crop(field_slug: str, grower_slug: str, farm_slug: str, year: int = 2025) -> str:
    comp_path = farm_cdl_preferred_full_composition_path(grower_slug, farm_slug)
    if not comp_path.exists():
        return "Unknown"
    df = pd.read_csv(comp_path)
    if df.empty or "field_id" not in df.columns:
        return "Unknown"
    sub = df[(df["field_id"].astype(str) == field_slug) & (df["year"].astype(int) == year)]
    if sub.empty:
        return "Unknown"
    dominant = sub.loc[sub["pct"].idxmax()]
    return str(dominant.get("crop_name", "Unknown"))


def build_field_summary(grower_slug: str, farm_slug: str, year: int = 2025) -> pd.DataFrame:
    boundary_path = farm_boundary_path(grower_slug, farm_slug)
    gdf = gpd.read_file(boundary_path)
    records: list[dict[str, Any]] = []
    for _, feat in gdf.iterrows():
        field_slug = str(feat["field_id"])
        geom = feat.geometry
        acres = float(feat.get("area_acres", math.nan)) if pd.notna(feat.get("area_acres")) else None
        centroid = geom.centroid
        lat, lon = centroid.y, centroid.x
        ndvi = _compute_ndvi_mean(field_slug, grower_slug, farm_slug, year=year)
        weather = _load_weather_stats(field_slug, grower_slug, farm_slug, year=year)
        soil = _load_soil(field_slug, grower_slug, farm_slug)
        crop = _load_dominant_crop(field_slug, grower_slug, farm_slug, year=year)
        records.append({
            "field_id": field_slug,
            "field_name": field_slug,
            "acreage": round(acres, 2) if acres is not None else None,
            "centroid_lat": round(lat, 6),
            "centroid_lon": round(lon, 6),
            "dominant_crop": crop,
            "ndvi_2025_mean": round(ndvi, 4) if ndvi is not None else None,
            **weather,
            **soil,
        })
    return pd.DataFrame(records)


def _ph_score(ph: float | None) -> float:
    if ph is None or math.isnan(ph):
        return 0.0
    return max(0.0, 40.0 - abs(ph - 6.5) * 20.0)


def _om_score(om: float | None) -> float:
    if om is None or math.isnan(om):
        return 0.0
    return min(30.0, om * 10.0)


def _drainage_score(drainage: str | None) -> float:
    if not drainage:
        return 15.0
    return float(DRAINAGE_SCORES.get(str(drainage).strip(), 15))


def _precip_score(precip_in: float | None) -> float:
    if precip_in is None or math.isnan(precip_in):
        return 0.0
    deficit = max(0.0, PRECIP_TARGET_IN - precip_in)
    return max(0.0, 50.0 - (deficit / PRECIP_TARGET_IN) * 50.0)


def _heat_score(heat_days: int) -> float:
    """Global linear heat stress score: 50 pts at 0 days, 0 pts at 60 days."""
    return max(0.0, 50.0 * (1.0 - heat_days / HEAT_SCALE_DAYS))


def _add_field_labels(df: pd.DataFrame) -> pd.DataFrame:
    """Add stable friendly labels (Field 01...Field 10) ordered by acreage descending."""
    df = df.copy()
    df["acreage_rank"] = df["acreage"].rank(method="first", ascending=False).astype(int)
    df["field_label"] = df["acreage_rank"].apply(lambda r: f"Field {r:02d}")
    return df


def compute_fis(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    grower_max_ndvi = df["ndvi_2025_mean"].max()
    if pd.isna(grower_max_ndvi) or grower_max_ndvi <= 0:
        df["V_raw_ndvi"] = 0.0
        df["V_score"] = 0.0
    else:
        df["V_raw_ndvi"] = df["ndvi_2025_mean"]
        df["V_score"] = (df["ndvi_2025_mean"] / grower_max_ndvi * 100.0).clip(0, 100)
    df["S_pH_raw"] = df["soil_ph"]
    df["S_pH_score"] = df["soil_ph"].apply(_ph_score)
    df["S_OM_raw"] = df["soil_om_pct"]
    df["S_OM_score"] = df["soil_om_pct"].apply(_om_score)
    df["S_drainage_raw"] = df["soil_drainage_class"]
    df["S_drainage_score"] = df["soil_drainage_class"].apply(_drainage_score)
    df["S_score"] = df["S_pH_score"] + df["S_OM_score"] + df["S_drainage_score"]
    df["W_precip_in"] = df["season_precip_in"]
    df["W_precip_score"] = df["season_precip_in"].apply(_precip_score)
    df["W_heat_days"] = df["season_heat_days_32c"]
    df["W_heat_score"] = df["season_heat_days_32c"].apply(lambda x: _heat_score(int(x) if pd.notna(x) else 0))
    df["W_score"] = df["W_precip_score"] + df["W_heat_score"]
    df["FIS"] = (0.40 * df["V_score"] + 0.35 * df["S_score"] + 0.25 * df["W_score"]).round(0).astype(int)
    df["FIS"] = df["FIS"].clip(0, 100)
    return df


# ---------------------------------------------------------------------------
# Design system
# ---------------------------------------------------------------------------
THEME = {
    "font_family": "system-ui,-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif",
    "title_color": "#1E3D2B",
    "accent": "#2E7D32",
    "text_color": "#333333",
    "grid_color": "#E8E8E8",
    "paper_bgcolor": "rgba(0,0,0,0)",
    "plot_bgcolor": "#FAFAFA",
}

# Weather palette
PRECIP_COLOR = "#5B8DB8"
TMAX_COLOR = "#C05B3F"
TMIN_COLOR = "#7A9BB5"
GDD_COLOR = "#2E7D32"
TERRACOTTA = "#C05B3F"
GOLD = "#C79A3B"


def _apply_theme(fig_dict: dict[str, Any]) -> dict[str, Any]:
    if not fig_dict or not fig_dict.get("layout"):
        return fig_dict
    layout = fig_dict["layout"].copy()
    layout["font"] = {"family": THEME["font_family"], "color": THEME["text_color"]}
    layout["title"] = layout.get("title", {})
    if isinstance(layout["title"], dict):
        layout["title"]["font"] = {"color": THEME["title_color"], "size": 16}
    layout["paper_bgcolor"] = THEME["paper_bgcolor"]
    layout["plot_bgcolor"] = THEME["plot_bgcolor"]
    for axis_key in ["xaxis", "yaxis", "yaxis2", "yaxis3", "xaxis2", "xaxis3"]:
        if axis_key in layout:
            ax = layout[axis_key]
            ax["gridcolor"] = THEME["grid_color"]
            ax["linecolor"] = THEME["grid_color"]
            ax["zerolinecolor"] = THEME["grid_color"]
    fig_dict["layout"] = layout
    return fig_dict


# ---------------------------------------------------------------------------
# Color system — one-hue sequential amber ramp (fixed 0–100, all growers)
# ---------------------------------------------------------------------------
def _fis_color(fis: int, alpha: float = 0.92) -> str:
    """One-hue sequential amber ramp. Cream start is slightly deepened for visibility on white cards."""
    if fis < 20:    return f"rgba(240,224,184,{alpha})"   # #F0E0B8
    elif fis < 40:  return f"rgba(229,207,151,{alpha})"   # #E5CF97
    elif fis < 60:  return f"rgba(212,176,107,{alpha})"   # #D4B06B
    elif fis < 80:  return f"rgba(199,154,59,{alpha})"    # #C79A3B
    else:           return f"rgba(138,90,24,{alpha})"     # #8A5A18


def _fis_color_solid(fis: int) -> str:
    if fis < 20:    return "#F0E0B8"
    elif fis < 40:  return "#E5CF97"
    elif fis < 60:  return "#D4B06B"
    elif fis < 80:  return "#C79A3B"
    else:           return "#8A5A18"


def _fis_colorscale() -> list[list[Any]]:
    return [[0.0, "#F0E0B8"], [0.2, "#E5CF97"], [0.4, "#D4B06B"], [0.6, "#C79A3B"], [0.8, "#8A5A18"], [1.0, "#8A5A18"]]


def _at_risk_threshold(df: pd.DataFrame) -> int:
    """Return the FIS threshold for bottom-3 at-risk fields."""
    if len(df) <= 3:
        return int(df["FIS"].min())
    return int(df["FIS"].nsmallest(3).iloc[-1])


def _is_at_risk(fis: int, threshold: int) -> bool:
    return fis <= threshold


# ---------------------------------------------------------------------------
# Chart builders
# ---------------------------------------------------------------------------
def _build_offline_map(df: pd.DataFrame, gdf: gpd.GeoDataFrame) -> dict[str, Any]:
    """Offline fallback: unified field boundary map on plain cartesian axes (no tiles).
    White polygon casings + centroid dots/labels for visibility at any zoom."""
    traces: list[dict[str, Any]] = []
    all_lats: list[float] = []
    all_lons: list[float] = []
    for _, feat in gdf.iterrows():
        field_id = str(feat["field_id"])
        row = df[df["field_id"] == field_id]
        if row.empty:
            continue
        row = row.iloc[0]
        fis = int(row["FIS"])
        geom = feat.geometry
        if geom.geom_type == "Polygon":
            geoms = [geom]
        elif geom.geom_type == "MultiPolygon":
            geoms = list(geom.geoms)
        else:
            continue
        centroid = geom.centroid
        cent_lat, cent_lon = centroid.y, centroid.x
        label = str(row["field_label"])
        ndvi = round(float(row["ndvi_2025_mean"]), 3) if pd.notna(row.get("ndvi_2025_mean")) else "N/A"
        acres = round(float(row["acreage"]), 1) if pd.notna(row.get("acreage")) else "N/A"
        crop = str(row["dominant_crop"])
        for poly in geoms:
            lons = [c[0] for c in poly.exterior.coords]
            lats = [c[1] for c in poly.exterior.coords]
            all_lats.extend(lats)
            all_lons.extend(lons)
            traces.append({
                "type": "scatter",
                "x": lons,
                "y": lats,
                "mode": "lines",
                "fill": "toself",
                "fillcolor": _fis_color(fis),
                "line": {"width": 2, "color": "#FFFFFF"},
                "name": label,
                "text": f"{label}<br>FIS: {fis}<br>NDVI: {ndvi}<br>Acres: {acres}<br>Crop: {crop}",
                "hoverinfo": "text",
                "showlegend": False,
            })
        # Centroid marker with label
        traces.append({
            "type": "scatter",
            "x": [cent_lon],
            "y": [cent_lat],
            "mode": "markers+text",
            "marker": {
                "size": 14,
                "color": _fis_color_solid(fis),
                "line": {"width": 1.5, "color": "#FFFFFF"},
            },
            "text": [label],
            "textposition": "top center",
            "textfont": {"size": 10, "color": "#1E3D2B", "family": "system-ui, sans-serif"},
            "hoverinfo": "skip",
            "showlegend": False,
        })
    if not traces or not all_lats:
        return {}
    pad = 0.15
    lat_range = max(all_lats) - min(all_lats) if len(all_lats) > 1 else 0.01
    lon_range = max(all_lons) - min(all_lons) if len(all_lons) > 1 else 0.01
    center_lat = (min(all_lats) + max(all_lats)) / 2
    layout = {
        "title": {"text": "Field Boundaries (offline view — no basemap tiles)"},
        "xaxis": {
            "title": "Longitude",
            "range": [min(all_lons) - lon_range * pad, max(all_lons) + lon_range * pad],
            "scaleanchor": "y",
            "scaleratio": math.cos(math.radians(center_lat)) if abs(center_lat) < 89 else 1.0,
            "gridcolor": THEME["grid_color"],
            "linecolor": THEME["grid_color"],
        },
        "yaxis": {
            "title": "Latitude",
            "range": [min(all_lats) - lat_range * pad, max(all_lats) + lat_range * pad],
            "gridcolor": THEME["grid_color"],
            "linecolor": THEME["grid_color"],
        },
        "margin": {"r": 60, "t": 40, "l": 60, "b": 40},
        "showlegend": False,
    }
    return _apply_theme({"data": traces, "layout": layout})


def _build_online_map(df: pd.DataFrame, gdf: gpd.GeoDataFrame) -> dict[str, Any]:
    """Online map using Plotly scattermap (MapLibre) with Esri satellite tiles.
    Polygon fills + centroid markers + labels so fields are visible at any zoom."""
    traces: list[dict[str, Any]] = []
    all_lats: list[float] = []
    all_lons: list[float] = []
    for _, feat in gdf.iterrows():
        field_id = str(feat["field_id"])
        row = df[df["field_id"] == field_id]
        if row.empty:
            continue
        row = row.iloc[0]
        fis = int(row["FIS"])
        geom = feat.geometry
        if geom.geom_type == "Polygon":
            geoms = [geom]
        elif geom.geom_type == "MultiPolygon":
            geoms = list(geom.geoms)
        else:
            continue
        centroid = geom.centroid
        cent_lat, cent_lon = centroid.y, centroid.x
        label = str(row["field_label"])
        ndvi = round(float(row["ndvi_2025_mean"]), 3) if pd.notna(row.get("ndvi_2025_mean")) else "N/A"
        acres = round(float(row["acreage"]), 1) if pd.notna(row.get("acreage")) else "N/A"
        crop = str(row["dominant_crop"])
        for poly in geoms:
            lons = [c[0] for c in poly.exterior.coords]
            lats = [c[1] for c in poly.exterior.coords]
            all_lats.extend(lats)
            all_lons.extend(lons)
            traces.append({
                "type": "scattermap",
                "lat": lats,
                "lon": lons,
                "mode": "lines",
                "fill": "toself",
                "fillcolor": _fis_color(fis, alpha=0.65),
                "line": {"width": 2, "color": "#FFFFFF"},
                "name": label,
                "text": f"{label}<br>FIS: {fis}<br>NDVI: {ndvi}<br>Acres: {acres}<br>Crop: {crop}",
                "hoverinfo": "text",
                "showlegend": False,
                "below": "",  # draw below any labels but above the raster base
            })
        # Centroid marker + number label — always visible regardless of zoom
        traces.append({
            "type": "scattermap",
            "lat": [cent_lat],
            "lon": [cent_lon],
            "mode": "markers+text",
            "marker": {
                "size": 16,
                "color": _fis_color_solid(fis),
                "opacity": 0.95,
            },
            "text": [label.replace("Field ", "")],
            "textposition": "middle center",
            "textfont": {"size": 9, "color": "#1E3D2B", "family": "system-ui, sans-serif"},
            "hoverinfo": "skip",
            "showlegend": False,
        })
    if not traces or not all_lats:
        return {}

    pad = 0.15
    lat_range = max(all_lats) - min(all_lats) if len(all_lats) > 1 else 0.01
    lon_range = max(all_lons) - min(all_lons) if len(all_lons) > 1 else 0.01
    center_lat = (min(all_lats) + max(all_lats)) / 2
    center_lon = (min(all_lons) + max(all_lons)) / 2
    max_span = max(lat_range, lon_range)
    zoom = max(0, min(22, int(math.log2(360 / (max_span * (1 + pad * 2)))) + 1))

    _ESRI_STYLE = {
        "version": 8,
        "sources": {
            "esri": {
                "type": "raster",
                "tiles": ["https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"],
                "tileSize": 256,
                "attribution": "Imagery \u00a9 Esri \u2014 World Imagery",
            }
        },
        "layers": [{"id": "esri-layer", "type": "raster", "source": "esri"}],
    }

    layout = {
        "title": {"text": "Farm Map — Satellite View", "y": 0.98, "yanchor": "top"},
        "map": {
            "style": _ESRI_STYLE,
            "center": {"lat": center_lat, "lon": center_lon},
            "zoom": zoom,
        },
        "margin": {"r": 0, "t": 50, "l": 0, "b": 0},
        "showlegend": False,
        "updatemenus": [
            {
                "type": "buttons",
                "direction": "left",
                "buttons": [
                    {
                        "label": "Satellite",
                        "method": "relayout",
                        "args": [{"map.style": _ESRI_STYLE}],
                    },
                    {
                        "label": "OpenStreetMap",
                        "method": "relayout",
                        "args": [{"map.style": "open-street-map"}],
                    },
                ],
                "pad": {"r": 12, "t": 12},
                "showactive": True,
                "x": 1.0,
                "xanchor": "right",
                "y": 1.0,
                "yanchor": "top",
                "font": {"size": 11, "family": "system-ui, sans-serif"},
                "bgcolor": "rgba(255,255,255,0.92)",
                "bordercolor": "rgba(0,0,0,0.08)",
                "borderwidth": 1,
            }
        ],
    }
    return _apply_theme({"data": traces, "layout": layout})


def _build_field_mini_map(row: pd.Series, feat: Any) -> dict[str, Any]:
    """Single-field mini-map that fills its panel with the boundary polygon."""
    geom = feat.geometry
    if geom.geom_type == "Polygon":
        geoms = [geom]
    elif geom.geom_type == "MultiPolygon":
        geoms = list(geom.geoms)
    else:
        return {}
    fis = int(row["FIS"])
    label = str(row["field_label"])
    ndvi = round(float(row["ndvi_2025_mean"]), 3) if pd.notna(row.get("ndvi_2025_mean")) else "N/A"
    acres = round(float(row["acreage"]), 1) if pd.notna(row.get("acreage")) else "N/A"
    crop = str(row["dominant_crop"])
    traces: list[dict[str, Any]] = []
    all_lats: list[float] = []
    all_lons: list[float] = []
    for poly in geoms:
        lons = [c[0] for c in poly.exterior.coords]
        lats = [c[1] for c in poly.exterior.coords]
        all_lats.extend(lats)
        all_lons.extend(lons)
        traces.append({
            "type": "scatter",
            "x": lons,
            "y": lats,
            "mode": "lines",
            "fill": "toself",
            "fillcolor": _fis_color(fis),
            "line": {"width": 1.5, "color": "#1E3D2B"},
            "hoverinfo": "skip",
            "showlegend": False,
        })
    if not traces:
        return {}
    pad = 0.12
    lat_range = max(all_lats) - min(all_lats)
    lon_range = max(all_lons) - min(all_lons)
    center_lat = (min(all_lats) + max(all_lats)) / 2
    layout = {
        "title": {"text": f"{label} — FIS {fis}", "font": {"size": 12}},
        "xaxis": {
            "range": [min(all_lons) - lon_range * pad, max(all_lons) + lon_range * pad],
            "scaleanchor": "y",
            "scaleratio": math.cos(math.radians(center_lat)) if abs(center_lat) < 89 else 1.0,
            "showgrid": False,
            "showticklabels": False,
            "zeroline": False,
        },
        "yaxis": {
            "range": [min(all_lats) - lat_range * pad, max(all_lats) + lat_range * pad],
            "showgrid": False,
            "showticklabels": False,
            "zeroline": False,
        },
        "margin": {"r": 4, "t": 28, "l": 4, "b": 4},
        "showlegend": False,
        "paper_bgcolor": "#F7F5F0",
        "plot_bgcolor": "#F7F5F0",
        "annotations": [
            {
                "x": 0.5,
                "y": -0.08,
                "xref": "paper",
                "yref": "paper",
                "text": f"{acres} ac | {crop} | NDVI {ndvi}",
                "showarrow": False,
                "font": {"size": 9, "color": "#6B6960"},
            }
        ],
    }
    return {"data": traces, "layout": layout}


def _process_weather_year(wdf: pd.DataFrame, year: int) -> dict[str, Any]:
    wdf = wdf.copy()
    wdf = wdf[(wdf["date"] >= pd.Timestamp(year=year, month=5, day=1)) &
              (wdf["date"] <= pd.Timestamp(year=year, month=9, day=30))]
    if wdf.empty:
        return {}
    wdf["gdd"] = ((wdf["T2M_MAX"] + wdf["T2M_MIN"]) / 2.0 - GDD_BASE_C).clip(lower=0.0)
    wdf["cum_gdd"] = wdf["gdd"].cumsum()
    wdf["precip_in"] = wdf["PRECTOTCORR"] * 0.0393701
    return {
        "dates": wdf["date"].dt.strftime("%Y-%m-%d").tolist(),
        "tmax": wdf["T2M_MAX"].round(2).tolist(),
        "tmin": wdf["T2M_MIN"].round(2).tolist(),
        "precip": wdf["precip_in"].round(2).tolist(),
        "cum_gdd": wdf["cum_gdd"].round(1).tolist(),
    }


def _build_weather_figure(weather_2024: dict[str, Any], weather_2025: dict[str, Any]) -> dict[str, Any]:
    """Three stacked panels: temp, GDD, precip. No dual axis. No global legend.
    Year toggle uses method=update to switch visibility, x-axis range, and annotations."""
    try:
        from plotly.subplots import make_subplots
        import plotly.graph_objects as go
    except Exception as exc:
        logger.warning("Plotly subplots unavailable: %s", exc)
        return {}

    fig = make_subplots(
        rows=3, cols=1, shared_xaxes=True,
        vertical_spacing=0.12,
        row_heights=[0.4, 0.3, 0.3],
        subplot_titles=("Temperature", "Cumulative GDD", "Daily Precipitation"),
    )

    years_data = [("2025", weather_2025), ("2024", weather_2024)]
    for year_label, data in years_data:
        if not data:
            continue
        dates = data["dates"]
        visible = year_label == "2025"
        fig.add_trace(go.Scatter(x=dates, y=data["tmax"], name=f"TMAX ({year_label})", mode="lines",
            line={"color": TMAX_COLOR, "width": 2}, visible=visible, showlegend=False), row=1, col=1)
        fig.add_trace(go.Scatter(x=dates, y=data["tmin"], name=f"TMIN ({year_label})", mode="lines",
            line={"color": TMIN_COLOR, "width": 2}, visible=visible, showlegend=False), row=1, col=1)
        fig.add_trace(go.Scatter(x=dates, y=data["cum_gdd"], name=f"Cum GDD ({year_label})", mode="lines",
            line={"color": GDD_COLOR, "width": 2}, visible=visible, showlegend=False), row=2, col=1)
        fig.add_trace(go.Bar(x=dates, y=data["precip"], name=f"Precip ({year_label})", marker_color=PRECIP_COLOR, visible=visible, showlegend=False), row=3, col=1)

    # Helper to build annotations for a given year
    def _build_annotations(year_data: dict[str, Any] | None, year_label: str) -> list[dict[str, Any]]:
        anns: list[dict[str, Any]] = []
        # Title annotation (paper coords, always present)
        title_text = f"Growing Season Weather & GDD (base {GDD_BASE_C}°C / {GDD_BASE_F}°F)"
        anns.append({
            "x": 0,
            "y": 1.10,
            "xref": "paper",
            "yref": "paper",
            "text": f"<b>{title_text}</b>",
            "showarrow": False,
            "font": {"size": 14, "color": THEME["title_color"], "family": THEME["font_family"]},
            "xanchor": "left",
            "yanchor": "top",
        })
        if year_data and year_data.get("dates"):
            last_date = year_data["dates"][-1]
            last_tmax = year_data["tmax"][-1]
            last_tmin = year_data["tmin"][-1]
            anns.append({
                "x": last_date,
                "y": last_tmax,
                "xref": "x",
                "yref": "y",
                "text": "TMAX",
                "showarrow": False,
                "font": {"size": 11, "color": TMAX_COLOR, "family": "system-ui, sans-serif"},
                "xanchor": "left",
                "yanchor": "bottom",
                "xshift": 8,
            })
            anns.append({
                "x": last_date,
                "y": last_tmin,
                "xref": "x",
                "yref": "y",
                "text": "TMIN",
                "showarrow": False,
                "font": {"size": 11, "color": TMIN_COLOR, "family": "system-ui, sans-serif"},
                "xanchor": "left",
                "yanchor": "top",
                "xshift": 8,
            })
        return anns

    # Build annotations for both years
    annotations_2025 = _build_annotations(weather_2025, "2025")
    annotations_2024 = _build_annotations(weather_2024, "2024")

    # Default layout (2025 visible)
    fig.update_layout(
        margin={"t": 90, "b": 55},
        hovermode="x unified",
        showlegend=False,
        annotations=annotations_2025,
    )

    if weather_2024 and weather_2025:
        # Trace order: [TMAX_2025, TMIN_2025, GDD_2025, Precip_2025, TMAX_2024, TMIN_2024, GDD_2024, Precip_2024]
        n_traces = len(fig.data)
        visible_2025 = [i < 4 for i in range(n_traces)]
        visible_2024 = [i >= 4 for i in range(n_traces)]

        # Date range for each year
        range_2025 = ["2025-05-01", "2025-09-30"]
        range_2024 = ["2024-05-01", "2024-09-30"]

        # With shared x-axes in make_subplots, the bottom axis (xaxis3) is the master.
        # We update xaxis3.range (nested dict) to control all three panels.
        fig.update_layout(
            updatemenus=[{
                "type": "buttons",
                "direction": "left",
                "buttons": [
                    {
                        "label": "2025",
                        "method": "update",
                        "args": [
                            {"visible": visible_2025},
                            {
                                "annotations": annotations_2025,
                                "xaxis3": {"range": range_2025},
                            },
                        ],
                    },
                    {
                        "label": "2024",
                        "method": "update",
                        "args": [
                            {"visible": visible_2024},
                            {
                                "annotations": annotations_2024,
                                "xaxis3": {"range": range_2024},
                            },
                        ],
                    },
                ],
                "pad": {"r": 12, "t": 8},
                "showactive": False,
                "x": 1.0,
                "xanchor": "right",
                "y": 1.10,
                "yanchor": "top",
                "font": {"size": 11, "family": "system-ui, sans-serif"},
                "bgcolor": "rgba(255,255,255,0.92)",
                "bordercolor": "rgba(0,0,0,0.08)",
                "borderwidth": 1,
            }]
        )

    # Axis styling
    fig.update_xaxes(showgrid=False, linecolor=THEME["grid_color"], automargin=True)
    fig.update_yaxes(gridcolor=THEME["grid_color"], linecolor=THEME["grid_color"], automargin=True)
    fig.update_yaxes(title_text="°C", row=1, col=1)
    fig.update_yaxes(title_text="GDD", row=2, col=1)
    fig.update_yaxes(title_text="inches", row=3, col=1)
    fig.update_xaxes(title_text="Date", row=3, col=1)
    fig.update_xaxes(ticklabelstandoff=4, row=3, col=1)

    fig_dict = fig.to_dict()
    return _apply_theme(fig_dict)


def _build_bar_ranking(df: pd.DataFrame) -> dict[str, Any]:
    d = df.sort_values("FIS", ascending=True)
    fields = d["field_label"].tolist()
    fis = d["FIS"].tolist()
    colors = [_fis_color_solid(int(v)) for v in fis]
    threshold = _at_risk_threshold(df)
    # Inline at-risk encoding: tick labels get ⚠ prefix; bar text gets terracotta suffix
    ticktext: list[str] = []
    bartext: list[str] = []
    for _, row in d.iterrows():
        label = str(row["field_label"])
        val = int(row["FIS"])
        if _is_at_risk(val, threshold):
            ticktext.append(f"⚠ {label}")
            bartext.append(f'FIS {val}<span style="color:{TERRACOTTA}"> · at risk</span>')
        else:
            ticktext.append(label)
            bartext.append(f"FIS {val}")
    return _apply_theme({
        "data": [
            {
                "type": "bar",
                "orientation": "h",
                "y": fields,
                "x": fis,
                "marker": {"color": colors},
                "text": bartext,
                "textposition": "outside",
                "hovertemplate": "%{y}<br>FIS: %{x}<br>NDVI: %{customdata:.3f}<extra></extra>",
                "customdata": d["ndvi_2025_mean"].fillna(0).round(3).tolist(),
            }
        ],
        "layout": {
            "title": {"text": "Field Intelligence Score Ranking (2025)"},
            "xaxis": {"title": "FIS (0–100)", "range": [35, 105]},
            "yaxis": {
                "autorange": "reversed",
                "tickmode": "array",
                "tickvals": fields,
                "ticktext": ticktext,
            },
            "margin": {"l": 110, "r": 60},
        },
    })


def _build_soil_chart(df: pd.DataFrame) -> dict[str, Any]:
    """Two side-by-side horizontal-bar panels: pH with 6.5 ref line; OM% with grower median.
    Same field order as FIS ranking (low-to-high) to ease comparison."""
    try:
        from plotly.subplots import make_subplots
        import plotly.graph_objects as go
    except Exception as exc:
        logger.warning("Plotly subplots unavailable: %s", exc)
        return {}

    d = df.sort_values("FIS", ascending=True)
    labels = d["field_label"].tolist()
    ph = d["soil_ph"].fillna(0).round(2).tolist()
    om = d["soil_om_pct"].fillna(0).round(2).tolist()
    om_median = float(d["soil_om_pct"].median()) if d["soil_om_pct"].notna().any() else 0.0

    fig = make_subplots(
        rows=1, cols=2,
        subplot_titles=("Soil pH", "Soil Organic Matter (%)"),
        horizontal_spacing=0.12,
    )

    # Horizontal bars: y = field labels, x = value
    fig.add_trace(
        go.Bar(y=labels, x=ph, orientation="h", marker_color="#7A9BB5", name="pH", showlegend=False),
        row=1, col=1,
    )
    fig.add_trace(
        go.Bar(y=labels, x=om, orientation="h", marker_color="#5B8DB8", name="OM %", showlegend=False),
        row=1, col=2,
    )

    # Reference lines now vertical (x = value)
    fig.add_vline(x=6.5, line_dash="dash", line_color="#C05B3F", annotation_text="optimum", row=1, col=1)
    fig.add_vline(x=om_median, line_dash="dash", line_color="#2E7D32", annotation_text="grower median", row=1, col=2)

    fig.update_layout(
        title={"text": "Soil Properties by Field"},
        margin={"t": 60, "b": 40, "l": 80, "r": 40},
        yaxis={"autorange": "reversed"},
        yaxis2={"autorange": "reversed"},
    )
    fig.update_xaxes(gridcolor=THEME["grid_color"], linecolor=THEME["grid_color"])
    fig.update_yaxes(gridcolor=THEME["grid_color"], linecolor=THEME["grid_color"])

    fig_dict = fig.to_dict()
    return _apply_theme(fig_dict)


def _build_scatter(df: pd.DataFrame) -> dict[str, Any]:
    acreage = df["acreage"].fillna(0).tolist()
    max_acre = max(acreage) if acreage else 1
    sizeref = 2.0 * max_acre / (40.0 ** 2)
    return _apply_theme({
        "data": [
            {
                "type": "scatter",
                "mode": "markers",
                "x": df["soil_om_pct"].fillna(0).round(2).tolist(),
                "y": df["ndvi_2025_mean"].fillna(0).round(3).tolist(),
                "marker": {
                    "size": acreage,
                    "sizemode": "area",
                    "sizeref": sizeref,
                    "sizemin": 6,
                    "color": df["FIS"].tolist(),
                    "colorscale": _fis_colorscale(),
                    "cmin": 0,
                    "cmax": 100,
                    "showscale": True,
                    "colorbar": {"title": "FIS", "x": 1.02, "thickness": 12, "tickvals": [0, 20, 40, 60, 80, 100]},
                },
                "text": df["field_label"].tolist(),
                "hovertemplate": "%{text}<br>NDVI: %{y:.3f}<br>OM: %{x:.2f}%<extra></extra>",
            }
        ],
        "layout": {
            "title": {"text": "NDVI vs Soil Organic Matter (2025)"},
            "xaxis": {"title": "Organic Matter (%)"},
            "yaxis": {"title": "Mean NDVI"},
        },
    })


# ---------------------------------------------------------------------------
# HTML generation helpers
# ---------------------------------------------------------------------------
def generate_dashboard_html(
    grower_slug: str,
    farm_slug: str,
    df: pd.DataFrame,
    gdf: gpd.GeoDataFrame,
    daily_weather: dict[str, pd.DataFrame],
    output_path: Path,
) -> Path:
    total_fields = len(df)
    total_acres = df["acreage"].sum()
    avg_ndvi = df["ndvi_2025_mean"].mean()
    avg_rainfall = df["season_precip_in"].mean()
    avg_fis = df["FIS"].mean()
    fis_min = int(df["FIS"].min())
    fis_max = int(df["FIS"].max())
    county_name = str(gdf.iloc[0].get("county_name", "")) if not gdf.empty else ""
    state_fips = str(gdf.iloc[0].get("state_fips", "")) if not gdf.empty else ""
    state_name = {"31": "Nebraska", "19": "Iowa", "17": "Illinois"}.get(state_fips, "")

    # Weather JSON for both 2024 and 2025
    first_field = list(daily_weather.keys())[0] if daily_weather else None
    weather_2024: dict[str, Any] = {}
    weather_2025: dict[str, Any] = {}
    if first_field:
        wdf = daily_weather[first_field].copy()
        weather_2025 = _process_weather_year(wdf, 2025)
        weather_2024 = _process_weather_year(wdf, 2024)

    # Figures
    threshold = _at_risk_threshold(df)
    bar_ranking = _build_bar_ranking(df)
    soil_chart = _build_soil_chart(df)
    scatter = _build_scatter(df)
    online_map = _build_online_map(df, gdf)
    offline_map = _build_offline_map(df, gdf)
    field_maps: list[dict[str, Any]] = []
    for _, feat in gdf.iterrows():
        field_id = str(feat["field_id"])
        row = df[df["field_id"] == field_id]
        if row.empty:
            continue
        mini = _build_field_mini_map(row.iloc[0], feat)
        if mini:
            field_maps.append(mini)
    weather = _build_weather_figure(weather_2024, weather_2025)

    figs = {
        "bar_ranking": bar_ranking,
        "soil_distribution": soil_chart,
        "scatter": scatter,
        "online_map": online_map,
        "offline_map": offline_map,
        "field_maps": field_maps,
        "weather": weather,
    }
    fig_json = json.dumps(figs, indent=2)

    # Methodology table rows
    meth_rows = ""
    for _, row in df.iterrows():
        risk_cls = "at-risk" if _is_at_risk(int(row["FIS"]), threshold) else ""
        meth_rows += (
            f"<tr class='{risk_cls}'><td>{row['field_label']}</td><td class='mono'>{row['field_id']}</td>"
            f"<td>{row['V_raw_ndvi']:.3f}</td><td>{row['V_score']:.1f}</td>"
            f"<td>{row['S_pH_score']:.1f}</td><td>{row['S_OM_score']:.1f}</td>"
            f"<td>{row['S_drainage_score']:.1f}</td><td>{row['S_score']:.1f}</td>"
            f"<td>{row['W_precip_score']:.1f}</td><td>{row['W_heat_score']:.1f}</td>"
            f"<td>{row['W_score']:.1f}</td><td><strong>{int(row['FIS'])}</strong></td></tr>"
        )

    # Field ID lookup table
    lookup_rows = ""
    for _, row in df.iterrows():
        risk_cls = "at-risk" if _is_at_risk(int(row["FIS"]), threshold) else ""
        lookup_rows += f"<tr class='{risk_cls}'><td>{row['field_label']}</td><td class='mono'>{row['field_id']}</td><td>{row['acreage']:.1f} ac</td></tr>"

    methodology_html = textwrap.dedent(f"""\
        <div class="methodology-box">
            <h3>Field Intelligence Score Formula</h3>
            <p><strong>FIS = 0.40 × V + 0.35 × S + 0.25 × W</strong> (each term 0–100)</p>
            <ul>
                <li><strong>V — Vegetation Health (40%):</strong> 2025 NDVI mean normalized to the grower’s best field. Higher NDVI = healthier canopy.</li>
                <li><strong>S — Soil Quality (35%):</strong> pH suitability (40 pts, optimum 6.5), organic matter (30 pts, 3% = max), and drainage class (30 pts, well drained = max).</li>
                <li><strong>W — Weather Stress (25%):</strong> May–Sep precipitation deficit vs 20-inch target (50 pts) plus heat days &gt;32°C (50 pts, linear 50→0 across 0–60 days). GDD base = {GDD_BASE_C}°C ({GDD_BASE_F}°F).</li>
            </ul>
            <p class="caveat">
                <em>Caveat:</em> NASA POWER weather is ~0.5° resolution, so all fields in a county share nearly identical daily weather. Within a grower, ranking is driven by V and S; W mainly differentiates across growers.
            </p>
            <div class="table-wrap">
                <table class="component-table">
                    <thead><tr>
                        <th>Field</th><th>OSM ID</th><th>V_raw</th><th>V</th><th>S_pH</th><th>S_OM</th><th>S_drain</th><th>S</th><th>W_precip</th><th>W_heat</th><th>W</th><th>FIS</th>
                    </tr></thead>
                    <tbody>{meth_rows}</tbody>
                </table>
            </div>
            <h4>Field Label Lookup</h4>
            <div class="table-wrap">
                <table class="component-table">
                    <thead><tr><th>Label</th><th>OSM ID</th><th>Acreage</th></tr></thead>
                    <tbody>{lookup_rows}</tbody>
                </table>
            </div>
        </div>
    """)

    # Narratives
    fis_sorted = df.sort_values("FIS", ascending=False)
    top_field = fis_sorted.iloc[0]
    bottom_field = fis_sorted.iloc[-1]
    median_fis = df["FIS"].median()
    low_om = df[df["soil_om_pct"] < df["soil_om_pct"].median()]["field_label"].tolist() if df["soil_om_pct"].notna().any() else []
    global_max_heat = int(df["season_heat_days_32c"].max()) if df["season_heat_days_32c"].notna().any() else 0

    narrative_intro = (
        f"This dashboard integrates 2025 growing-season data for <strong>{total_fields} fields</strong> "
        f"covering <strong>{total_acres:.1f} acres</strong> in {county_name}, {state_name}. "
        f"The Field Intelligence Score (FIS) ranges from <strong>{fis_min}</strong> to <strong>{fis_max}</strong> "
        f"(median {median_fis:.0f}). The highest-scoring field is <strong>{top_field['field_label']}</strong> "
        f"(FIS {int(top_field['FIS'])}) — driven by strong vegetation health (NDVI {top_field['ndvi_2025_mean']:.3f}) "
        f"and favorable soil metrics. The lowest-scoring field is <strong>{bottom_field['field_label']}</strong> "
        f"(FIS {int(bottom_field['FIS'])}), suggesting "
        f"{'soil constraints' if bottom_field['S_score'] < bottom_field['V_score'] else 'vegetation stress'} "
        f"as the primary limiting factor."
    )

    narrative_weather = (
        f"Weather stress is computed from May–September precipitation and heat-day counts. "
        f"Across this grower, season rainfall averages <strong>{avg_rainfall:.1f} inches</strong>. "
        f"Because NASA POWER data are county-scale (~0.5° resolution), all fields here share nearly identical weather, "
        f"so <em>within-grower</em> ranking is driven primarily by <strong>Vegetation Health (V)</strong> and <strong>Soil Quality (S)</strong>. "
        f"Weather stress (W) mainly differentiates growers across counties or states."
    )

    narrative_soil = (
        f"Soil quality scores range from <strong>{df['S_score'].min():.1f}</strong> to <strong>{df['S_score'].max():.1f}</strong>. "
        f"Fields with organic matter below the grower median — such as {', '.join(low_om[:2]) if low_om else 'none identified'} — "
        f"may benefit from cover-cropping or residue management to build OM. "
        f"pH suitability is centered on 6.5 (optimal for corn/soy); fields scoring lower on pH should consider lime application based on soil test recommendations."
    )

    narrative_action = (
        f"Recommended actions: (1) Focus scouting on fields with FIS &lt; {int(median_fis)} — these show the widest gaps. "
        f"(2) If low NDVI correlates with low OM, prioritize soil-building practices. "
        f"(3) Where heat stress is high ({global_max_heat} days &gt;32°C in this grower), verify irrigation capacity or consider earlier-maturing hybrids."
    )

    purpose = (
        "Integrates boundaries, soil, weather, and satellite NDVI into a single grower-level "
        "intelligence view for 2025 row-crop operations."
    )

    generated_at = datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")

    def _kpi(title: str, value: str) -> str:
        return f'<div class="kpi-card"><div class="kpi-label">{title}</div><div class="kpi-value">{value}</div></div>'

    def _kpi_hero(value: str, delta: str) -> str:
        return f'<div class="kpi-card kpi-hero"><div class="kpi-label">Avg Field Intelligence Score</div><div class="kpi-value">{value}</div><div class="kpi-delta">{delta}</div></div>'

    def _n(text: str) -> str:
        return f'<div class="narrative">{text}</div>'

    def _sec(kicker: str, title: str, content: str) -> str:
        return f'<section><div class="section-kicker">{kicker}</div><h2>{title}</h2>{content}</section>'

    def _chart(container_id: str, caption: str = "") -> str:
        cap = f'<div class="caption">{caption}</div>' if caption else ""
        return f'<div id="{container_id}" style="width:100%;height:420px;"></div>{cap}'

    def _chart_small(container_id: str, height: int = 200) -> str:
        return f'<div id="{container_id}" style="width:100%;height:{height}px;"></div>'

    # Build field map divs
    field_map_divs = ""
    for i in range(len(field_maps)):
        field_map_divs += f'<div class="map-cell">{_chart_small(f"field-map-{i}", 220)}</div>\n'

    html = textwrap.dedent(f"""\
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{grower_slug.replace('-', ' ').title()} — Row Crop Intelligence Dashboard</title>
<script>{_get_plotly_js()}</script>
<style>
:root {{
  --deep-green: #1E3D2B;
  --accent: #2E7D32;
  --gold: #C79A3B;
  --bg: #F7F5F0;
  --card: #FFFFFF;
  --text: #333333;
  --muted: #6B6960;
  --border: rgba(0,0,0,0.08);
  --shadow: 0 1px 4px rgba(0,0,0,0.06);
  --cream: #FBF8F1;
  --terracotta: #C05B3F;
}}
body {{ margin:0; padding:0; font-family:{THEME["font_family"]}; background:var(--bg); color:var(--text); line-height:1.6; overflow-x:hidden; }}
.container {{ max-width:1200px; margin:0 auto; padding:24px; box-sizing:border-box; }}

/* Header */
header {{ background:var(--deep-green); color:#F7F5F0; padding:28px 32px; border-bottom:3px solid var(--gold); }}
header h1 {{ margin:0; font-size:28px; font-weight:600; letter-spacing:-0.3px; }}
header .meta {{ margin-top:6px; font-size:13.5px; color:rgba(247,245,240,0.75); }}
header .purpose {{ margin-top:10px; font-size:14px; color:rgba(247,245,240,0.9); max-width:800px; line-height:1.5; }}

/* KPI row */
.kpi-row {{ display:grid; grid-template-columns:repeat(auto-fit, minmax(170px, 1fr)); gap:16px; margin:24px 0; }}
.kpi-card {{ background:var(--card); border:1px solid var(--border); border-radius:12px; padding:18px 14px; text-align:center; box-shadow:var(--shadow); display:flex; flex-direction:column; justify-content:center; min-height:110px; }}
.kpi-label {{ font-size:11px; text-transform:uppercase; letter-spacing:0.6px; color:var(--muted); margin-bottom:6px; }}
.kpi-value {{ font-size:32px; font-weight:700; color:var(--deep-green); font-variant-numeric: tabular-nums; line-height:1.1; }}
.kpi-delta {{ font-size:12px; color:var(--muted); margin-top:6px; }}
.kpi-hero {{ background:var(--deep-green); border:none; }}
.kpi-hero .kpi-label {{ color:rgba(247,245,240,0.75); }}
.kpi-hero .kpi-value {{ color:#F7F5F0; }}
.kpi-hero .kpi-delta {{ color:rgba(247,245,240,0.7); }}

/* Sections */
section {{ background:var(--card); border:1px solid var(--border); border-radius:12px; padding:24px; margin-bottom:20px; box-shadow:var(--shadow); }}
.section-kicker {{ font-size:11px; text-transform:uppercase; letter-spacing:1.2px; color:var(--gold); font-weight:600; margin-bottom:6px; }}
section h2 {{ margin:0 0 14px 0; font-size:18px; font-weight:600; color:var(--deep-green); }}

/* Narrative callouts */
.narrative {{ border-left:3px solid var(--gold); background:var(--cream); padding:14px 16px; margin:14px 0; font-size:14px; color:var(--text); line-height:1.55; }}

/* Captions */
.caption {{ font-size:12.5px; color:var(--muted); margin-top:8px; line-height:1.5; }}

/* Chart grids */
.chart-grid {{ display:grid; grid-template-columns:repeat(2, 1fr); gap:20px; margin-bottom:20px; }}
.chart-grid section {{ margin-bottom:0; }}

/* Map grid */
.map-grid {{ display:grid; grid-template-columns:repeat(5, 1fr); gap:12px; margin-top:12px; }}
.map-cell {{ border:1px solid var(--border); border-radius:8px; overflow:hidden; background:#F7F5F0; }}
.offline-note {{ font-size:12px; color:var(--muted); margin-top:8px; padding:8px 12px; background:var(--cream); border-left:3px solid var(--gold); border-radius:0 4px 4px 0; }}

/* Tables */
.table-wrap {{ overflow-x:auto; margin-top:12px; border:1px solid var(--border); border-radius:8px; }}
table.component-table {{ width:100%; border-collapse:collapse; font-size:12px; min-width:720px; font-variant-numeric: tabular-nums; }}
table.component-table th, table.component-table td {{ border:1px solid var(--border); padding:6px 8px; text-align:center; }}
table.component-table th {{ background:#F7F5F0; font-weight:600; color:var(--deep-green); }}
table.component-table td.mono {{ font-family:monospace; font-size:10.5px; color:var(--muted); }}
tr.at-risk td:first-child {{ border-left:3px solid var(--terracotta); }}

/* Methodology */
.methodology-box {{ font-size:14px; }}
.methodology-box ul {{ padding-left:20px; margin:10px 0; }}
.methodology-box .caveat {{ background:#FFFBE6; border:1px solid #FFE58F; padding:10px 12px; border-radius:6px; margin:12px 0; font-size:12.5px; }}

/* Responsive */
@media (max-width:900px) {{
  .chart-grid {{ grid-template-columns:1fr; }}
  .map-grid {{ grid-template-columns:repeat(3, 1fr); }}
  header {{ padding:20px 24px; }}
  header h1 {{ font-size:22px; }}
}}
@media (max-width:600px) {{
  .map-grid {{ grid-template-columns:repeat(2, 1fr); }}
  .container {{ padding:16px; }}
  section {{ padding:16px; }}
}}
@media (max-width:400px) {{
  .map-grid {{ grid-template-columns:1fr; }}
}}
</style>
</head>
<body>
<div class="container">
<header>
  <h1>{grower_slug.replace('-', ' ').title()}</h1>
  <div class="meta">{county_name}, {state_name} &nbsp;|&nbsp; Generated {generated_at}</div>
  <div class="purpose">{purpose}</div>
</header>

<div class="kpi-row">
  {_kpi_hero(f"{avg_fis:.0f}", f"Range {fis_min}–{fis_max} across {total_fields} fields")}
  {_kpi("Total Fields", str(total_fields))}
  {_kpi("Total Acreage", f"{total_acres:.1f} ac")}
  {_kpi("Avg NDVI (2025)", f"{avg_ndvi:.3f}")}
  {_kpi("Season Rainfall", f"{avg_rainfall:.1f} in")}
</div>

{_sec("OVERVIEW", "Dashboard Summary", _n(narrative_intro))}

{_sec("RANKING", "Field Intelligence Score Ranking", _chart("bar-chart", "Fields ranked low-to-high. Bottom-three carry an ⚠ at-risk badge. Bars use a one-hue amber sequential scale (light = lower, dark = higher). Axis starts at 35 to show spread."))}

<div class="chart-grid">
{_sec("SOIL", "Soil Properties", _chart("soil-chart", "pH reference line at 6.5 (optimum for corn/soy). OM median line shows grower average. Same field order as FIS ranking."))}
{_sec("RELATIONSHIP", "NDVI vs Soil Organic Matter", _chart("scatter-chart", "Bubble size = acreage. Color = FIS via one-hue amber ramp. Soil varies field-to-field while weather is county-scale, so soil is the actionable lever."))}
</div>

{_sec("FARM MAP", "Geospatial Overview", '<div id="online-map-wrap" style="display:none;">' + _chart("online-map", "Imagery © Esri — World Imagery. Use the toggle above the map to switch between Satellite and OpenStreetMap views.") + '</div>' + '<div id="offline-map-wrap">' + _chart("offline-map") + '<div class="offline-note">Offline mode — basemap unavailable; showing field geometry only.</div></div>' + _n("The satellite view provides rich visual context for field boundaries, infrastructure, and surrounding land cover. When offline, the fallback shows the same boundary polygons without the basemap."))}

{_sec("GALLERY", "Field Gallery", '<div class="map-grid">' + field_map_divs + '</div>' + '<div class="caption">Each panel shows one field zoomed to its own extent. Fields colored by FIS via one-hue amber ramp. CRS: WGS 84 (EPSG:4326). Boundaries clipped from OpenStreetMap/Overpass.</div>' + _n("The gallery makes it easy to compare individual field shapes, sizes, and scores side-by-side."))}

{_sec("WEATHER", "Weather & Climate", _chart("weather-chart", narrative_weather))}

{_sec("METHOD", "Soil, Sustainability & Methodology", methodology_html + _n(narrative_soil) + _n(narrative_action))}

</div>
<script>
var FIGS = {fig_json};
function safePlot(id, fig, cfg) {{
  var el = document.getElementById(id);
  if (!el) return;
  if (fig && fig.data && fig.data.length > 0) {{
    var config = Object.assign({{responsive:true}}, cfg || {{}});
    Plotly.newPlot(id, fig.data, fig.layout, config);
  }} else {{
    el.innerHTML = '<div style="padding:20px;color:#888;">Chart data unavailable.</div>';
  }}
}}
safePlot('bar-chart', FIGS.bar_ranking);
safePlot('soil-chart', FIGS.soil_distribution);
safePlot('scatter-chart', FIGS.scatter);
if (FIGS.field_maps) {{
  FIGS.field_maps.forEach(function(fig, i) {{
    safePlot('field-map-' + i, fig);
  }});
}}
safePlot('weather-chart', FIGS.weather);

// Progressive enhancement: test tile reachability, then show satellite or offline fallback
(async function() {{
  var onlineWrap = document.getElementById('online-map-wrap');
  var offlineWrap = document.getElementById('offline-map-wrap');
  var isOnline = false;
  try {{
    var controller = new AbortController();
    var timeout = setTimeout(function() {{ controller.abort(); }}, 2500);
    // Fetch a small Esri tile with no-cors to avoid CORS errors; we only care about reachability
    await fetch('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/0/0/0', {{
      signal: controller.signal,
      mode: 'no-cors',
      cache: 'no-store'
    }});
    clearTimeout(timeout);
    isOnline = true;
  }} catch (e) {{
    isOnline = false;
  }}
  if (isOnline && FIGS.online_map && FIGS.online_map.data && FIGS.online_map.data.length > 0) {{
    if (onlineWrap) onlineWrap.style.display = '';
    if (offlineWrap) offlineWrap.style.display = 'none';
    safePlot('online-map', FIGS.online_map, {{scrollZoom:false}});
  }} else {{
    if (onlineWrap) onlineWrap.style.display = 'none';
    if (offlineWrap) offlineWrap.style.display = '';
    safePlot('offline-map', FIGS.offline_map, {{scrollZoom:false}});
  }}
}})();
</script>
</body>
</html>
""")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(html, encoding="utf-8")
    logger.info("Dashboard written to %s", output_path)
    return output_path


def run_grower_dashboard(grower_slug: str, output_base: Path | None = None, year: int = 2025) -> tuple[Path, Path]:
    farm_slug = f"{grower_slug}-farm"
    if output_base is None:
        output_base = grower_dir(grower_slug) / "dashboard"
    output_base.mkdir(parents=True, exist_ok=True)

    summary_path = output_base / f"{grower_slug}_field_summary.csv"
    html_path = output_base / f"{grower_slug}_dashboard.html"

    logger.info("Building summary for %s / %s", grower_slug, farm_slug)
    df = build_field_summary(grower_slug, farm_slug, year=year)
    df = _add_field_labels(df)

    daily_weather: dict[str, pd.DataFrame] = {}
    for field_id in df["field_id"]:
        wp = field_weather_path(grower_slug, farm_slug, field_id)
        if wp.exists():
            wdf = pd.read_csv(wp)
            wdf["date"] = pd.to_datetime(wdf["date"], errors="coerce")
            daily_weather[field_id] = wdf

    df = compute_fis(df)
    df.to_csv(summary_path, index=False)
    logger.info("Summary CSV saved: %s", summary_path)

    print(f"\n=== {grower_slug.upper()} — Field Intelligence Breakdown ===")
    print(df[["field_label", "field_id", "V_raw_ndvi", "V_score", "S_pH_score", "S_OM_score", "S_drainage_score", "S_score", "W_precip_score", "W_heat_score", "W_score", "FIS"]].to_string(index=False))
    print(f"Grower avg FIS: {df['FIS'].mean():.1f} | Range: {df['FIS'].min():.0f}–{df['FIS'].max():.0f}")

    boundary_path = farm_boundary_path(grower_slug, farm_slug)
    gdf = gpd.read_file(boundary_path)
    generate_dashboard_html(
        grower_slug, farm_slug, df, gdf, daily_weather,
        output_path=html_path,
    )
    return summary_path, html_path


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    import argparse
    parser = argparse.ArgumentParser(description="Row Crop Intelligence Dashboard")
    parser.add_argument("--grower-slug", required=True)
    parser.add_argument("--year", type=int, default=2025)
    args = parser.parse_args()
    run_grower_dashboard(args.grower_slug, year=args.year)
