#!/usr/bin/env python3
# pyright: reportMissingImports=false, reportArgumentType=false, reportCallIssue=false, reportGeneralTypeIssues=false
# ruff: noqa: I001
"""Generate a reusable, aligned 4-panel field-season storyline image.

Given a grower, farm, field, and year, this script loads Sentinel NDVI scenes,
daily weather, and the CDL crop assignment; aligns them on a shared growing-season
date axis; computes weather metrics and cumulative GDD; detects notable events;
and renders one 4-panel figure with auto-placed annotations and a data-backed
caption.

Usage (from runtime source copy or checkout):
    python field_season_storyline.py \
        --grower-slug illinois-grower \
        --farm-slug illinois-grower-farm \
        --field-id osm-1207048669 \
        --year 2021 \
        --output-dir /path/to/outputs/assignment-3
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import geopandas as gpd
import matplotlib
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import rasterio
from rasterio.mask import mask

matplotlib.use("Agg")

_LOCAL_LIB = Path(__file__).resolve().parents[1] / "lib"
if str(_LOCAL_LIB) not in sys.path:
    sys.path.insert(0, str(_LOCAL_LIB))

from paths import (  # noqa: E402
    DATA_ROOT,
    field_boundary_path,
    field_satellite_dir,
    field_weather_path,
    farm_cdl_year_table_path,
    ensure_parent,
)

# ---------------------------------------------------------------------------
# Constants & lookup tables
# ---------------------------------------------------------------------------

CROP_BASE_TEMPS: dict[str, float] = {
    "Corn": 10.0,
    "Soybeans": 10.0,
}

# Event thresholds
HEAVY_RAIN_MM = 25.0
HEAT_RUN_DAYS = 3
HEAT_RUN_TEMP_C = 32.0
COOL_RUN_DAYS = 3
COOL_RUN_TEMP_C = 10.0
NDVI_DIP_SURGE = 0.15

# Growing-season plot window (DOY)
SEASON_START_DOY = 60
SEASON_END_DOY = 320

# Panel styling
FIGSIZE = (14, 16)
DPI = 150

# ---------------------------------------------------------------------------
# Data loading helpers
# ---------------------------------------------------------------------------


def _doy(dt: date) -> int:
    return int(dt.strftime("%j"))


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _extract_mean_ndvi(ndvi_tif: Path, boundary_path: Path) -> float | None:
    """Return mean NDVI inside the field boundary, or None on failure."""
    if not ndvi_tif.exists() or not boundary_path.exists():
        return None
    try:
        boundary = gpd.read_file(boundary_path)
        with rasterio.open(ndvi_tif) as src:
            boundary_proj = boundary.to_crs(src.crs)
            clipped, _ = mask(src, boundary_proj.geometry, crop=True, filled=False)
        array = np.ma.filled(clipped[0], np.nan).astype(float)
        valid = array[np.isfinite(array)]
        if valid.size == 0:
            return None
        return float(np.nanmean(valid))
    except Exception:
        return None


def _load_sentinel_ndvi(
    grower: str, farm: str, field_id: str, year: int
) -> pd.DataFrame:
    """Load mean NDVI per Sentinel scene date for the given year."""
    manifest_path = field_satellite_dir(grower, farm, field_id) / "sentinel" / "manifest.json"
    if not manifest_path.exists():
        return pd.DataFrame(columns=["date", "doy", "mean_ndvi"])

    manifest = _load_json(manifest_path)
    boundary_path = field_boundary_path(grower, farm, field_id)

    rows: list[dict[str, Any]] = []
    for ye in manifest.get("years", []):
        if ye.get("year") != year:
            continue
        for sc in ye.get("scenes", []):
            scene_date_str = sc.get("scene_date")
            ndvi_tif_rel = sc.get("ndvi_tif")
            if not scene_date_str or not ndvi_tif_rel:
                continue
            ndvi_tif = DATA_ROOT / ndvi_tif_rel
            mean_ndvi = _extract_mean_ndvi(ndvi_tif, boundary_path)
            if mean_ndvi is None:
                continue
            dt = datetime.strptime(scene_date_str, "%Y-%m-%d").date()
            rows.append(
                {
                    "date": dt,
                    "doy": _doy(dt),
                    "mean_ndvi": mean_ndvi,
                }
            )

    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df = df.sort_values("date").reset_index(drop=True)
    return df


def _load_weather(grower: str, farm: str, field_id: str, year: int) -> pd.DataFrame:
    """Load daily weather for the given year."""
    path = field_weather_path(grower, farm, field_id)
    if not path.exists():
        return pd.DataFrame(
            columns=["date", "doy", "T2M_MIN", "T2M_MAX", "PRECTOTCORR"]
        )
    df = pd.read_csv(path, parse_dates=["date"])
    df["year"] = df["date"].dt.year
    df = df[df["year"] == year].copy()
    if df.empty:
        return df
    df["doy"] = df["date"].dt.dayofyear
    # Ensure required columns exist
    for col in ("T2M_MIN", "T2M_MAX", "PRECTOTCORR"):
        if col not in df.columns:
            df[col] = np.nan
    return df[["date", "doy", "T2M_MIN", "T2M_MAX", "PRECTOTCORR"]].reset_index(drop=True)


def _load_cdl_crop(grower: str, farm: str, year: int, field_id: str) -> str:
    """Return dominant CDL crop name for the field-year."""
    path = farm_cdl_year_table_path(grower, farm, year)
    if not path.exists():
        return "Unknown"
    df = pd.read_csv(path)
    if "field_id" not in df.columns or "crop_name" not in df.columns:
        return "Unknown"
    sub = df[df["field_id"] == field_id]
    if sub.empty:
        return "Unknown"
    # Pick the row with highest pixel_count or pct
    sort_col = "pixel_count" if "pixel_count" in sub.columns else "pct"
    if sort_col not in sub.columns:
        return str(sub.iloc[0]["crop_name"])
    dominant = sub.sort_values(sort_col, ascending=False).iloc[0]
    return str(dominant["crop_name"])


# ---------------------------------------------------------------------------
# Metric computation
# ---------------------------------------------------------------------------


def _compute_gdd(df: pd.DataFrame, base_temp: float) -> pd.DataFrame:
    """Add daily_gdd and cumulative_gdd columns."""
    tavg = (df["T2M_MAX"] + df["T2M_MIN"]) / 2.0
    df["daily_gdd"] = np.maximum(tavg - base_temp, 0.0)
    # Cumulative from season start (DOY 60) for plotting alignment
    df["cumulative_gdd"] = df["daily_gdd"].cumsum()
    return df


def _detect_weather_events(df: pd.DataFrame) -> list[dict[str, Any]]:
    """Detect heavy-rain days, heat runs, and cool periods."""
    events: list[dict[str, Any]] = []

    # Heavy rain days
    heavy = df[df["PRECTOTCORR"] >= HEAVY_RAIN_MM].copy()
    for _, row in heavy.iterrows():
        events.append(
            {
                "type": "heavy_rain",
                "doy": int(row["doy"]),
                "date": str(row["date"].date()),
                "value": float(row["PRECTOTCORR"]),
                "panel": "precipitation",
                "label": f"Heavy rain: {row['PRECTOTCORR']:.1f} mm",
            }
        )

    # Heat runs
    in_heat = df["T2M_MAX"] >= HEAT_RUN_TEMP_C
    run_start: int | None = None
    for i, val in enumerate(in_heat):
        if val and run_start is None:
            run_start = i
        elif not val and run_start is not None:
            length = i - run_start
            if length >= HEAT_RUN_DAYS:
                start_doy = int(df.iloc[run_start]["doy"])
                end_doy = int(df.iloc[i - 1]["doy"])
                events.append(
                    {
                        "type": "heat_run",
                        "doy": start_doy,
                        "date": str(df.iloc[run_start]["date"].date()),
                        "length": length,
                        "panel": "temperature",
                        "label": f"Heat run: {length} days ≥{HEAT_RUN_TEMP_C}°C (DOY {start_doy}-{end_doy})",
                    }
                )
            run_start = None
    if run_start is not None:
        length = len(in_heat) - run_start
        if length >= HEAT_RUN_DAYS:
            start_doy = int(df.iloc[run_start]["doy"])
            end_doy = int(df.iloc[-1]["doy"])
            events.append(
                {
                    "type": "heat_run",
                    "doy": start_doy,
                    "date": str(df.iloc[run_start]["date"].date()),
                    "length": length,
                    "panel": "temperature",
                    "label": f"Heat run: {length} days ≥{HEAT_RUN_TEMP_C}°C (DOY {start_doy}-{end_doy})",
                }
            )

    # Cool periods
    in_cool = df["T2M_MAX"] <= COOL_RUN_TEMP_C
    run_start = None
    for i, val in enumerate(in_cool):
        if val and run_start is None:
            run_start = i
        elif not val and run_start is not None:
            length = i - run_start
            if length >= COOL_RUN_DAYS:
                start_doy = int(df.iloc[run_start]["doy"])
                end_doy = int(df.iloc[i - 1]["doy"])
                events.append(
                    {
                        "type": "cool_period",
                        "doy": start_doy,
                        "date": str(df.iloc[run_start]["date"].date()),
                        "length": length,
                        "panel": "temperature",
                        "label": f"Cool period: {length} days ≤{COOL_RUN_TEMP_C}°C (DOY {start_doy}-{end_doy})",
                    }
                )
            run_start = None
    if run_start is not None:
        length = len(in_cool) - run_start
        if length >= COOL_RUN_DAYS:
            start_doy = int(df.iloc[run_start]["doy"])
            end_doy = int(df.iloc[-1]["doy"])
            events.append(
                {
                    "type": "cool_period",
                    "doy": start_doy,
                    "date": str(df.iloc[run_start]["date"].date()),
                    "length": length,
                    "panel": "temperature",
                    "label": f"Cool period: {length} days ≤{COOL_RUN_TEMP_C}°C (DOY {start_doy}-{end_doy})",
                }
            )

    return events


def _detect_ndvi_events(ndvi_df: pd.DataFrame) -> list[dict[str, Any]]:
    """Detect NDVI dips and surges between consecutive scenes."""
    events: list[dict[str, Any]] = []
    if ndvi_df.empty or len(ndvi_df) < 2:
        return events
    for i in range(1, len(ndvi_df)):
        prev = ndvi_df.iloc[i - 1]
        curr = ndvi_df.iloc[i]
        delta = float(curr["mean_ndvi"]) - float(prev["mean_ndvi"])
        if abs(delta) >= NDVI_DIP_SURGE:
            etype = "ndvi_surge" if delta > 0 else "ndvi_dip"
            events.append(
                {
                    "type": etype,
                    "doy": int(curr["doy"]),
                    "date": str(curr["date"]),
                    "delta": round(delta, 3),
                    "panel": "ndvi",
                    "label": f"{'Surge' if delta > 0 else 'Dip'}: Δ{delta:+.2f} NDVI",
                }
            )
    return events


def _build_caption(
    year: int,
    crop: str,
    ndvi_df: pd.DataFrame,
    weather_df: pd.DataFrame,
    events: list[dict[str, Any]],
    missing_dates_note: str | None = None,
) -> str:
    """Return a concise 1–2 line data-backed caption."""
    parts: list[str] = []

    scene_count = len(ndvi_df)
    if scene_count:
        ndvi_range = f"{ndvi_df['mean_ndvi'].min():.2f}–{ndvi_df['mean_ndvi'].max():.2f}"
        parts.append(f"{scene_count} NDVI scenes, range {ndvi_range}")

    if not weather_df.empty:
        total_precip = float(weather_df["PRECTOTCORR"].sum())
        parts.append(f"total precip {total_precip:.1f} mm")

    if events:
        counts = Counter(e["type"] for e in events)
        ev_parts = []
        if counts.get("heavy_rain", 0):
            ev_parts.append(f"{counts['heavy_rain']} heavy-rain day(s)")
        if counts.get("heat_run", 0):
            ev_parts.append(f"{counts['heat_run']} heat run(s)")
        if counts.get("cool_period", 0):
            ev_parts.append(f"{counts['cool_period']} cool period(s)")
        if counts.get("ndvi_dip", 0) or counts.get("ndvi_surge", 0):
            ev_parts.append(f"{counts.get('ndvi_dip',0)+counts.get('ndvi_surge',0)} NDVI swing(s)")
        if ev_parts:
            parts.append("; ".join(ev_parts))

    caption = " | ".join(parts)
    if missing_dates_note:
        caption += f" | {missing_dates_note}"
    return caption


# ---------------------------------------------------------------------------
# Plotting
# ---------------------------------------------------------------------------

MAX_CALLOUTS_PER_PANEL = 4


def _event_significance(ev: dict[str, Any]) -> float:
    """Return a numeric significance score for ranking events."""
    etype = ev.get("type", "")
    if etype == "heat_run":
        return float(ev.get("length", 0)) * 100.0
    if etype == "cool_period":
        # Penalize events well outside the growing season
        doy = ev.get("doy", SEASON_START_DOY)
        if doy < SEASON_START_DOY - 10 or doy > SEASON_END_DOY + 10:
            return float(ev.get("length", 0)) * 0.1
        return float(ev.get("length", 0)) * 10.0
    if etype == "heavy_rain":
        return float(ev.get("value", 0))
    if etype in ("ndvi_dip", "ndvi_surge"):
        return abs(float(ev.get("delta", 0))) * 1000.0
    return 0.0


def _annotate_panels(axes, events: list[dict[str, Any]]) -> None:
    """Place at most MAX_CALLOUTS_PER_PANEL callouts per panel, staggered vertically."""
    panel_axis_map = {
        "ndvi": axes[0],
        "precipitation": axes[1],
        "temperature": axes[2],
    }

    # Group by panel
    by_panel: dict[str, list[dict[str, Any]]] = {"ndvi": [], "precipitation": [], "temperature": []}
    for ev in events:
        panel = ev.get("panel")
        if panel in by_panel:
            by_panel[panel].append(ev)

    for panel, evs in by_panel.items():
        if not evs:
            continue
        ax_target = panel_axis_map[panel]
        y_min, y_max = ax_target.get_ylim()

        # Sort by significance descending and keep top N
        evs_sorted = sorted(evs, key=_event_significance, reverse=True)
        selected = evs_sorted[:MAX_CALLOUTS_PER_PANEL]

        # Stagger on two vertical levels (high / mid-high) to avoid overlap
        level_offsets = [0.12, 0.22]  # fraction from top
        for idx, ev in enumerate(selected):
            doy = max(SEASON_START_DOY, min(int(ev["doy"]), SEASON_END_DOY))
            level = idx % 2
            y_pos = y_max - (y_max - y_min) * level_offsets[level]
            ax_target.annotate(
                ev["label"],
                xy=(doy, y_pos),
                fontsize=7,
                ha="center",
                va="top",
                color="black",
                bbox=dict(boxstyle="round,pad=0.2", fc="yellow", alpha=0.5),
            )


def _plot_storyline(
    ndvi_df: pd.DataFrame,
    weather_df: pd.DataFrame,
    events: list[dict[str, Any]],
    year: int,
    field_id: str,
    crop: str,
    base_temp: float,
    output_path: Path,
    missing_dates_note: str | None = None,
) -> None:
    """Render and save the 4-panel storyline figure."""
    fig, axes = plt.subplots(4, 1, figsize=FIGSIZE, sharex=True)
    fig.suptitle(
        f"Field {field_id} — {year} Season ({crop})\nBase temp {base_temp}°C",
        fontsize=14,
        fontweight="bold",
        y=0.98,
    )

    xlim = (SEASON_START_DOY, SEASON_END_DOY)

    # --- Panel 1: NDVI ---
    ax = axes[0]
    if not ndvi_df.empty:
        ax.plot(
            ndvi_df["doy"],
            ndvi_df["mean_ndvi"],
            marker="o",
            linestyle="-",
            color="forestgreen",
            label="Mean NDVI",
        )
    ax.set_ylabel("NDVI")
    ax.set_ylim(0, 1)
    ax.set_xlim(xlim)
    ax.legend(loc="upper left")
    ax.set_title("NDVI Time Series")

    # --- Panel 2: Precipitation ---
    ax = axes[1]
    if not weather_df.empty:
        ax.bar(
            weather_df["doy"],
            weather_df["PRECTOTCORR"],
            color="steelblue",
            width=1.0,
            label="Daily precip (mm)",
        )
    ax.set_ylabel("Precipitation (mm)")
    ax.set_xlim(xlim)
    ax.legend(loc="upper left")
    ax.set_title("Daily Precipitation")

    # --- Panel 3: Temperature ---
    ax = axes[2]
    if not weather_df.empty:
        ax.fill_between(
            weather_df["doy"],
            weather_df["T2M_MIN"],
            weather_df["T2M_MAX"],
            color="lightcoral",
            alpha=0.3,
            label="Min–Max range",
        )
        ax.plot(weather_df["doy"], weather_df["T2M_MAX"], color="red", label="TMAX")
        ax.plot(weather_df["doy"], weather_df["T2M_MIN"], color="blue", label="TMIN")
        # Extreme flags
        heat = weather_df[weather_df["T2M_MAX"] >= HEAT_RUN_TEMP_C]
        cool = weather_df[weather_df["T2M_MAX"] <= COOL_RUN_TEMP_C]
        if not heat.empty:
            ax.scatter(heat["doy"], heat["T2M_MAX"], color="darkred", s=20, zorder=5, label=f"≥{HEAT_RUN_TEMP_C}°C")
        if not cool.empty:
            ax.scatter(cool["doy"], cool["T2M_MAX"], color="darkblue", s=20, zorder=5, label=f"≤{COOL_RUN_TEMP_C}°C")
    ax.set_ylabel("Temperature (°C)")
    ax.set_xlim(xlim)
    ax.legend(loc="upper left")
    ax.set_title("Daily Temperature")

    # --- Panel 4: Cumulative GDD ---
    ax = axes[3]
    if not weather_df.empty and "cumulative_gdd" in weather_df.columns:
        ax.plot(
            weather_df["doy"],
            weather_df["cumulative_gdd"],
            color="orange",
            linewidth=2,
            label=f"Cumulative GDD (base {base_temp}°C)",
        )
    ax.set_ylabel("Cumulative GDD (°C)")
    ax.set_xlabel("Day of Year (DOY)")
    ax.set_xlim(xlim)
    ax.legend(loc="upper left")
    ax.set_title("Cumulative Growing Degree Days")

    # --- Event annotations (top 3–4 per panel, staggered, inside axes) ---
    _annotate_panels(axes, events)

    # --- Caption ---
    caption = _build_caption(year, crop, ndvi_df, weather_df, events, missing_dates_note)
    fig.text(0.5, 0.01, caption, ha="center", fontsize=9, style="italic")

    plt.tight_layout(rect=[0, 0.03, 1, 0.95])
    ensure_parent(output_path)
    fig.savefig(output_path, dpi=DPI)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(description="Field-season weather & NDVI storyline")
    parser.add_argument("--grower-slug", required=True)
    parser.add_argument("--farm-slug", required=True)
    parser.add_argument("--field-id", required=True)
    parser.add_argument("--year", type=int, required=True)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Directory for PNG and JSON output. Defaults to runtime_base/outputs/assignment-3.",
    )
    args = parser.parse_args()

    grower: str = args.grower_slug
    farm: str = args.farm_slug
    field_id: str = args.field_id
    year: int = args.year

    output_dir: Path = args.output_dir or (DATA_ROOT / "outputs" / "assignment-3")
    output_dir.mkdir(parents=True, exist_ok=True)

    # Load data
    ndvi_df = _load_sentinel_ndvi(grower, farm, field_id, year)
    weather_df = _load_weather(grower, farm, field_id, year)
    crop = _load_cdl_crop(grower, farm, year, field_id)
    base_temp = CROP_BASE_TEMPS.get(crop, 10.0)

    # Data hygiene: note missing weather dates
    missing_dates_note: str | None = None
    if not weather_df.empty:
        expected_days = (date(year, 1, 1), date(year, 12, 31))
        actual_dates = set(weather_df["date"])
        full_range = pd.date_range(start=expected_days[0], end=expected_days[1], freq="D")
        missing = [d for d in full_range if d not in actual_dates]
        if missing:
            missing_dates_note = f"Missing {len(missing)} weather day(s)"

    # Compute GDD
    if not weather_df.empty:
        weather_df = _compute_gdd(weather_df, base_temp)

    # Detect events
    weather_events = _detect_weather_events(weather_df) if not weather_df.empty else []
    ndvi_events = _detect_ndvi_events(ndvi_df)
    all_events = weather_events + ndvi_events

    # Plot
    png_path = output_dir / f"{field_id}_{year}_storyline.png"
    _plot_storyline(
        ndvi_df,
        weather_df,
        all_events,
        year,
        field_id,
        crop,
        base_temp,
        png_path,
        missing_dates_note,
    )
    print(f"Saved storyline image: {png_path}")

    # Save JSON summary
    json_path = output_dir / f"{field_id}_{year}_events.json"
    summary = {
        "field_id": field_id,
        "grower_slug": grower,
        "farm_slug": farm,
        "year": year,
        "crop_name": crop,
        "base_temp_c": base_temp,
        "scene_count": int(len(ndvi_df)),
        "weather_days": int(len(weather_df)),
        "missing_weather_days": len(missing) if not weather_df.empty and missing else 0,
        "events": all_events,
    }
    json_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"Saved events summary: {json_path}")


if __name__ == "__main__":
    main()
