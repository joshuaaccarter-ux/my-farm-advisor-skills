"""
Row Crop Intelligence Data Dashboard — integration, scoring, and HTML generation.

Produces one self-contained interactive HTML file per grower using Plotly (CDN).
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
# Plotly theme
# ---------------------------------------------------------------------------
THEME = {
    "font_family": "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif",
    "title_color": "#1E3D2B",
    "accent": "#2E7D32",
    "text_color": "#333333",
    "grid_color": "#E8E8E8",
    "paper_bgcolor": "rgba(0,0,0,0)",
    "plot_bgcolor": "#FAFAFA",
}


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
    for axis_key in ["xaxis", "yaxis", "yaxis2", "yaxis3"]:
        if axis_key in layout:
            ax = layout[axis_key]
            ax["gridcolor"] = THEME["grid_color"]
            ax["linecolor"] = THEME["grid_color"]
            ax["zerolinecolor"] = THEME["grid_color"]
    fig_dict["layout"] = layout
    return fig_dict


# ---------------------------------------------------------------------------
# Color helpers
# ---------------------------------------------------------------------------
def _fis_color(fis: int) -> str:
    if fis < 20:    return "rgba(215,48,39,0.85)"
    elif fis < 40:  return "rgba(252,141,89,0.85)"
    elif fis < 60:  return "rgba(254,224,139,0.85)"
    elif fis < 80:  return "rgba(217,239,139,0.85)"
    elif fis < 90:  return "rgba(145,207,96,0.85)"
    else:           return "rgba(26,152,80,0.85)"


def _fis_color_solid(fis: int) -> str:
    if fis < 20:    return "#d73027"
    elif fis < 40:  return "#fc8d59"
    elif fis < 60:  return "#fee08b"
    elif fis < 80:  return "#d9ef8b"
    elif fis < 90:  return "#91cf60"
    else:           return "#1a9850"


# ---------------------------------------------------------------------------
# Chart builders
# ---------------------------------------------------------------------------
def _build_map_figure(df: pd.DataFrame, gdf: gpd.GeoDataFrame) -> dict[str, Any]:
    traces: list[dict[str, Any]] = []
    all_lats: list[float] = []
    all_lons: list[float] = []
    for _, feat in gdf.iterrows():
        field_id = str(feat["field_id"])
        row = df[df["field_id"] == field_id]
        if row.empty:
            continue
        row = row.iloc[0]
        label = str(row["field_label"])
        geom = feat.geometry
        if geom.geom_type == "Polygon":
            geoms = [geom]
        elif geom.geom_type == "MultiPolygon":
            geoms = list(geom.geoms)
        else:
            continue
        for poly in geoms:
            lons = [c[0] for c in poly.exterior.coords]
            lats = [c[1] for c in poly.exterior.coords]
            all_lats.extend(lats)
            all_lons.extend(lons)
            fis = int(row["FIS"])
            ndvi = round(float(row["ndvi_2025_mean"]), 3) if pd.notna(row["ndvi_2025_mean"]) else "N/A"
            acres = round(float(row["acreage"]), 1) if pd.notna(row["acreage"]) else "N/A"
            crop = str(row["dominant_crop"])
            traces.append({
                "type": "scatter",
                "x": lons,
                "y": lats,
                "mode": "lines",
                "fill": "toself",
                "fillcolor": _fis_color(fis),
                "line": {"width": 2, "color": "#1E3D2B"},
                "name": label,
                "text": f"{label}<br>ID: {field_id}<br>FIS: {fis}<br>NDVI: {ndvi}<br>Acres: {acres}<br>Crop: {crop}",
                "hoverinfo": "text",
                "showlegend": False,
            })
    if not traces or not all_lats:
        return {}

    # Auto-fit bounds with 15% padding
    pad = 0.15
    min_lat, max_lat = min(all_lats), max(all_lats)
    min_lon, max_lon = min(all_lons), max(all_lons)
    lat_range = max_lat - min_lat
    lon_range = max_lon - min_lon
    center_lat = (min_lat + max_lat) / 2
    lat_pad = lat_range * pad if lat_range > 0 else 0.01
    lon_pad = lon_range * pad if lon_range > 0 else 0.01
    x0, x1 = min_lon - lon_pad, max_lon + lon_pad
    y0, y1 = min_lat - lat_pad, max_lat + lat_pad

    # Add a light background frame / spatial context
    traces.insert(0, {
        "type": "scatter",
        "x": [x0, x1, x1, x0, x0],
        "y": [y0, y0, y1, y1, y0],
        "mode": "lines",
        "fill": "toself",
        "fillcolor": "rgba(240,240,240,0.5)",
        "line": {"width": 0},
        "hoverinfo": "skip",
        "showlegend": False,
    })

    # Dummy marker trace for fixed 0–100 FIS colorbar
    traces.append({
        "type": "scatter",
        "x": [center_lat],
        "y": [center_lat],
        "mode": "markers",
        "marker": {
            "color": [0, 100],
            "colorscale": [[0.0, "#d73027"], [0.2, "#fc8d59"], [0.4, "#fee08b"], [0.6, "#d9ef8b"], [0.8, "#91cf60"], [1.0, "#1a9850"]],
            "showscale": True,
            "colorbar": {"title": "FIS", "x": 1.02, "thickness": 12, "tickvals": [0, 20, 40, 60, 80, 100]},
            "opacity": 0,
        },
        "hoverinfo": "skip",
        "showlegend": False,
    })

    layout = {
        "title": {"text": "Field Boundaries colored by Field Intelligence Score"},
        "xaxis": {
            "title": "Longitude",
            "range": [x0, x1],
            "scaleanchor": "y",
            "scaleratio": math.cos(math.radians(center_lat)) if abs(center_lat) < 89 else 1.0,
            "gridcolor": THEME["grid_color"],
            "linecolor": THEME["grid_color"],
        },
        "yaxis": {
            "title": "Latitude",
            "range": [y0, y1],
            "gridcolor": THEME["grid_color"],
            "linecolor": THEME["grid_color"],
        },
        "margin": {"r": 60, "t": 40, "l": 60, "b": 40},
        "showlegend": False,
    }
    return _apply_theme({"data": traces, "layout": layout})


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
    traces: list[dict[str, Any]] = []
    visible_2025 = [True] * 4 + [False] * 4
    visible_2024 = [False] * 4 + [True] * 4
    years_data = [("2025", weather_2025), ("2024", weather_2024)]
    for year_label, data in years_data:
        if not data:
            continue
        dates = data["dates"]
        suffix = f" ({year_label})"
        traces.append({"type": "bar", "x": dates, "y": data["precip"], "name": f"Precip{suffix}", "marker": {"color": "#3182bd"}, "xaxis": "x2", "yaxis": "y2", "visible": year_label == "2025"})
        traces.append({"type": "scatter", "mode": "lines", "x": dates, "y": data["tmax"], "name": f"TMAX{suffix}", "line": {"color": "#d73027", "width": 2}, "xaxis": "x", "yaxis": "y", "visible": year_label == "2025"})
        traces.append({"type": "scatter", "mode": "lines", "x": dates, "y": data["tmin"], "name": f"TMIN{suffix}", "line": {"color": "#4575b4", "width": 2}, "xaxis": "x", "yaxis": "y", "visible": year_label == "2025"})
        traces.append({"type": "scatter", "mode": "lines", "x": dates, "y": data["cum_gdd"], "name": f"Cum GDD{suffix}", "line": {"color": "#2ca02c", "dash": "dash", "width": 2}, "xaxis": "x", "yaxis": "y3", "visible": year_label == "2025"})
    if not traces:
        return {}

    layout = {
        "title": {"text": "Growing Season Weather & GDD (base 10°C / 50°F)"},
        "xaxis": {"title": "", "domain": [0, 1], "showticklabels": False, "matches": "x2"},
        "yaxis": {"title": "Temp (°C)", "side": "left", "domain": [0.55, 1], "gridcolor": THEME["grid_color"]},
        "yaxis3": {"title": "Cum GDD", "overlaying": "y", "side": "right", "anchor": "x", "position": 1.0},
        "xaxis2": {"title": "Date", "domain": [0, 1], "showticklabels": True, "domain": [0, 1]},
        "yaxis2": {"title": "Precip (in)", "side": "left", "domain": [0, 0.42], "gridcolor": THEME["grid_color"]},
        "legend": {"orientation": "h", "y": 1.08, "x": 0.5, "xanchor": "center", "bgcolor": "rgba(255,255,255,0.8)"},
        "margin": {"t": 80, "b": 40},
        "updatemenus": [
            {
                "type": "buttons",
                "direction": "left",
                "buttons": [
                    {"label": "2025", "method": "restyle", "args": [{"visible": visible_2025}]},
                    {"label": "2024", "method": "restyle", "args": [{"visible": visible_2024}]},
                ],
                "pad": {"r": 10, "t": 10},
                "showactive": True,
                "x": 0.99,
                "xanchor": "right",
                "y": 1.08,
                "yanchor": "top",
            }
        ] if weather_2024 and weather_2025 else [],
    }
    return _apply_theme({"data": traces, "layout": layout})


def _build_bar_ranking(df: pd.DataFrame) -> dict[str, Any]:
    d = df.sort_values("FIS", ascending=True)
    fields = d["field_label"].tolist()
    fis = d["FIS"].tolist()
    ndvi = d["ndvi_2025_mean"].fillna(0).round(3).tolist()
    colors = [_fis_color_solid(int(v)) for v in fis]
    return _apply_theme({
        "data": [
            {
                "type": "bar",
                "orientation": "h",
                "y": fields,
                "x": fis,
                "marker": {"color": colors},
                "text": [f"FIS {v} | NDVI {n:.3f}" for v, n in zip(fis, ndvi)],
                "textposition": "outside",
                "hovertemplate": "%{y}<br>FIS: %{x}<extra></extra>",
            }
        ],
        "layout": {
            "title": {"text": "Field Intelligence Score Ranking (2025)"},
            "xaxis": {"title": "FIS (0–100)", "range": [40, 105]},
            "yaxis": {"autorange": "reversed"},
            "margin": {"l": 100, "r": 40},
            "annotations": [
                {
                    "x": 42,
                    "y": -0.5,
                    "xref": "x",
                    "yref": "y",
                    "text": "Axis starts at 40 to show spread",
                    "showarrow": False,
                    "font": {"size": 10, "color": "#888"},
                }
            ],
        },
    })


def _build_soil_chart(df: pd.DataFrame) -> dict[str, Any]:
    return _apply_theme({
        "data": [
            {"type": "bar", "x": df["field_label"].tolist(), "y": df["soil_ph"].fillna(0).round(2).tolist(), "name": "pH", "marker": {"color": "#d95f02"}},
            {"type": "bar", "x": df["field_label"].tolist(), "y": df["soil_om_pct"].fillna(0).round(2).tolist(), "name": "Organic Matter (%)", "marker": {"color": "#1b9e77"}},
        ],
        "layout": {
            "title": {"text": "Soil pH and Organic Matter by Field"},
            "xaxis": {"title": "Field", "tickangle": -45},
            "yaxis": {"title": "Value"},
            "barmode": "group",
            "legend": {"orientation": "h", "y": 1.08, "x": 0.5, "xanchor": "center", "bgcolor": "rgba(255,255,255,0.8)"},
        },
    })


def _build_scatter(df: pd.DataFrame) -> dict[str, Any]:
    # Bubble sizing with sizeref
    acreage = df["acreage"].fillna(0).tolist()
    max_acre = max(acreage) if acreage else 1
    sizeref = 2.0 * max_acre / (40.0 ** 2)  # max marker ~40px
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
                    "colorscale": [[0.0, "#d73027"], [0.2, "#fc8d59"], [0.4, "#fee08b"], [0.6, "#d9ef8b"], [0.8, "#91cf60"], [1.0, "#1a9850"]],
                    "showscale": True,
                    "colorbar": {"title": "FIS", "x": 1.02, "thickness": 12},
                },
                "text": df["field_label"].tolist(),
                "hovertemplate": "%{text}<br>NDVI: %{y:.3f}<br>OM: %{x:.2f}%<extra></extra>",
            }
        ],
        "layout": {
            "title": {"text": "NDVI vs Soil Organic Matter (2025)"},
            "xaxis": {"title": "Organic Matter (%)"},
            "yaxis": {"title": "Mean NDVI"},
            "annotations": [
                {
                    "x": 0.5,
                    "y": -0.18,
                    "xref": "paper",
                    "yref": "paper",
                    "text": "Soil varies field-to-field while weather is county-scale, so soil is the actionable lever.",
                    "showarrow": False,
                    "font": {"size": 11, "color": "#666"},
                }
            ],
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
    total_rainfall = df["season_precip_in"].sum()
    avg_fis = df["FIS"].mean()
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
    figs = {
        "bar_ranking": _build_bar_ranking(df),
        "soil_distribution": _build_soil_chart(df),
        "scatter": _build_scatter(df),
        "map": _build_map_figure(df, gdf),
        "weather": _build_weather_figure(weather_2024, weather_2025),
    }
    fig_json = json.dumps(figs, indent=2)

    # Methodology table rows
    meth_rows = ""
    for _, row in df.iterrows():
        meth_rows += (
            f"<tr><td>{row['field_label']}</td><td class='mono'>{row['field_id']}</td>"
            f"<td>{row['V_raw_ndvi']:.3f}</td><td>{row['V_score']:.1f}</td>"
            f"<td>{row['S_pH_score']:.1f}</td><td>{row['S_OM_score']:.1f}</td>"
            f"<td>{row['S_drainage_score']:.1f}</td><td>{row['S_score']:.1f}</td>"
            f"<td>{row['W_precip_score']:.1f}</td><td>{row['W_heat_score']:.1f}</td>"
            f"<td>{row['W_score']:.1f}</td><td><strong>{int(row['FIS'])}</strong></td></tr>"
        )

    # Field ID lookup table
    lookup_rows = ""
    for _, row in df.iterrows():
        lookup_rows += f"<tr><td>{row['field_label']}</td><td class='mono'>{row['field_id']}</td><td>{row['acreage']:.1f} ac</td></tr>"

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
        f"The Field Intelligence Score (FIS) ranges from <strong>{int(df['FIS'].min())}</strong> to <strong>{int(df['FIS'].max())}</strong> "
        f"(median {median_fis:.0f}). The highest-scoring field is <strong>{top_field['field_label']}</strong> "
        f"(FIS {int(top_field['FIS'])}) — driven by strong vegetation health (NDVI {top_field['ndvi_2025_mean']:.3f}) "
        f"and favorable soil metrics. The lowest-scoring field is <strong>{bottom_field['field_label']}</strong> "
        f"(FIS {int(bottom_field['FIS'])}), suggesting "
        f"{'soil constraints' if bottom_field['S_score'] < bottom_field['V_score'] else 'vegetation stress'} "
        f"as the primary limiting factor."
    )

    narrative_weather = (
        f"Weather stress is computed from May–September precipitation and heat-day counts. "
        f"Across this grower, season rainfall averages <strong>{df['season_precip_in'].mean():.1f} inches</strong>. "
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
        return f'<div class="kpi-card"><div class="kpi-value">{value}</div><div class="kpi-title">{title}</div></div>'

    def _n(text: str) -> str:
        return f'<div class="narrative">{text}</div>'

    def _sec(title: str, content: str) -> str:
        return f'<section><h2>{title}</h2>{content}</section>'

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
  --ag-green: #1E3D2B;
  --accent: #2E7D32;
  --bg: #F5F6F0;
  --card: #FFFFFF;
  --text: #333333;
  --muted: #666666;
  --border: #E0E0E0;
  --shadow: 0 2px 8px rgba(0,0,0,0.06);
}}
body {{ margin:0; padding:0; font-family:{THEME["font_family"]}; background:var(--bg); color:var(--text); line-height:1.6; overflow-x:hidden; }}
.container {{ max-width:1140px; margin:0 auto; padding:16px; box-sizing:border-box; }}
header {{ background:var(--card); border-bottom:3px solid var(--ag-green); padding:18px 20px; margin-bottom:20px; box-shadow:var(--shadow); border-radius:6px; }}
header h1 {{ margin:0; font-size:20px; font-weight:600; color:var(--ag-green); }}
header .meta {{ margin-top:4px; font-size:12px; color:var(--muted); }}
header .purpose {{ margin-top:8px; font-size:13px; color:var(--text); max-width:800px; }}
.kpi-row {{ display:grid; grid-template-columns:repeat(5, 1fr); gap:12px; margin-bottom:20px; }}
.kpi-card {{ background:var(--card); border:1px solid var(--border); border-radius:6px; padding:14px 10px; text-align:center; box-shadow:var(--shadow); height:120px; display:flex; flex-direction:column; justify-content:center; }}
.kpi-value {{ font-size:22px; font-weight:700; color:var(--accent); }}
.kpi-title {{ font-size:11px; text-transform:uppercase; letter-spacing:0.5px; color:var(--muted); margin-top:6px; }}
section {{ background:var(--card); border:1px solid var(--border); border-radius:6px; padding:16px; margin-bottom:20px; box-shadow:var(--shadow); }}
section h2 {{ margin-top:0; font-size:15px; font-weight:600; color:var(--ag-green); border-bottom:2px solid var(--border); padding-bottom:8px; }}
.narrative {{ background:#F0F4F0; border-left:4px solid var(--accent); padding:12px 14px; margin:12px 0; font-size:13px; }}
.methodology-box {{ font-size:13px; }}
.methodology-box ul {{ padding-left:18px; margin:8px 0; }}
.methodology-box .caveat {{ background:#FFFBE6; border:1px solid #FFE58F; padding:8px 10px; border-radius:4px; margin:10px 0; font-size:12px; }}
.table-wrap {{ overflow-x:auto; margin-top:12px; border:1px solid var(--border); border-radius:4px; }}
table.component-table {{ width:100%; border-collapse:collapse; font-size:11px; min-width:680px; }}
table.component-table th, table.component-table td {{ border:1px solid var(--border); padding:5px 6px; text-align:center; }}
table.component-table th {{ background:#F0F0F0; font-weight:600; color:var(--ag-green); }}
table.component-table td.mono {{ font-family:monospace; font-size:10px; color:var(--muted); }}
.caption {{ font-size:12px; color:var(--muted); margin-top:6px; }}
.chart-grid {{ display:grid; grid-template-columns:repeat(2, 1fr); gap:16px; margin-bottom:20px; }}
.chart-grid section {{ margin-bottom:0; }}
@media (max-width:800px) {{
  .kpi-row {{ grid-template-columns:repeat(2, 1fr); }}
  .chart-grid {{ grid-template-columns:1fr; }}
}}
@media (max-width:500px) {{
  .kpi-row {{ grid-template-columns:1fr; }}
}}
</style>
</head>
<body>
<div class="container">
<header>
  <h1>{grower_slug.replace('-', ' ').title()} — Row Crop Intelligence Dashboard</h1>
  <div class="meta">{county_name}, {state_name} &nbsp;|&nbsp; Generated {generated_at}</div>
  <div class="purpose">{purpose}</div>
</header>

<div class="kpi-row">
  {_kpi("Avg FIS", f"{avg_fis:.0f}")}
  {_kpi("Total Fields", str(total_fields))}
  {_kpi("Total Acreage", f"{total_acres:.1f} ac")}
  {_kpi("Avg NDVI (2025)", f"{avg_ndvi:.3f}")}
  {_kpi("Season Rainfall", f"{total_rainfall:.1f} in")}
</div>

{_sec("Overview", _n(narrative_intro))}

{_sec("Field Ranking by Intelligence Score", '<div id="bar-chart" style="width:100%;height:420px;"></div>' + _n("Fields are ranked by the composite Field Intelligence Score. Color indicates score band (red = low, green = high). Axis starts at 40 to emphasize spread."))}

<div class="chart-grid">
{_sec("Soil Property Distribution", '<div id="soil-chart" style="width:100%;height:420px;"></div>' + _n("pH and organic matter are two of the most actionable soil metrics. Optimum pH is ~6.5; OM builds long-term resilience."))}
{_sec("NDVI vs Soil Organic Matter", '<div id="scatter-chart" style="width:100%;height:420px;"></div>' + _n("Soil varies field-to-field while weather is county-scale, so soil is the actionable lever."))}
</div>

{_sec("Geospatial View", '<div id="map-chart" style="width:100%;height:480px;"></div>' + '<div class="caption">CRS: WGS 84 (EPSG:4326). Boundaries clipped from OpenStreetMap/Overpass. Fields colored by FIS (green = high, red = low).</div>' + _n("The map reveals spatial clustering: neighboring fields often share similar scores because soil parent material and drainage patterns are landscape-driven."))}

{_sec("Weather & Climate", '<div id="weather-chart" style="width:100%;height:520px;"></div>' + _n(narrative_weather))}

{_sec("Soil, Sustainability & Methodology", methodology_html + _n(narrative_soil) + _n(narrative_action))}

</div>
<script>
var FIGS = {fig_json};
function safePlot(id, fig) {{
  var el = document.getElementById(id);
  if (!el) return;
  if (fig && fig.data && fig.data.length > 0) {{
    Plotly.newPlot(id, fig.data, fig.layout, {{responsive:true}});
  }} else {{
    el.innerHTML = '<div style="padding:20px;color:#888;">Chart data unavailable.</div>';
  }}
}}
safePlot('bar-chart', FIGS.bar_ranking);
safePlot('soil-chart', FIGS.soil_distribution);
safePlot('scatter-chart', FIGS.scatter);
safePlot('map-chart', FIGS.map);
safePlot('weather-chart', FIGS.weather);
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
