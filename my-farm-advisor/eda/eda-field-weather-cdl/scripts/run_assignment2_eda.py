#!/usr/bin/env python3
"""
Assignment 2 EDA — Field Boundaries, Weather, and CDL/Cropland

Produces 10 static PNG visualizations and 1 summary markdown file comparing
Illinois, Iowa, and Nebraska growers.

Usage:
    export DATA_PIPELINE_DATA_ROOT=/path/to/my-farm-advisor-runtime
    python scripts/run_assignment2_eda.py
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import geopandas as gpd
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns
from scipy import stats
from shapely.geometry import Polygon

# ---------------------------------------------------------------------------
# 1. Configuration
# ---------------------------------------------------------------------------

DATA_ROOT = Path(
    os.environ.get(
        "DATA_PIPELINE_DATA_ROOT",
        str(Path.home() / "my-farm-advisor-runtime"),
    )
).resolve()

RUNTIME_OUTPUT = DATA_ROOT / "data-pipeline" / "eda" / "field-weather-cdl" / "output"
SKILL_DIR = Path(__file__).resolve().parents[1]
EXAMPLES_OUTPUT = SKILL_DIR / "examples" / "output"

RUNTIME_OUTPUT.mkdir(parents=True, exist_ok=True)
EXAMPLES_OUTPUT.mkdir(parents=True, exist_ok=True)

GROWERS = {
    "illinois-grower": {
        "farm": "illinois-grower-farm",
        "label": "Illinois (McLean, IL)",
        "state": "IL",
    },
    "iowa-grower": {
        "farm": "iowa-grower-farm",
        "label": "Iowa (Kossuth, IA)",
        "state": "IA",
    },
    "nebraska-grower": {
        "farm": "nebraska-grower-farm",
        "label": "Nebraska (Dawson, NE)",
        "state": "NE",
    },
}

SEABORN_STYLE = "whitegrid"
DPI = 300

# ---------------------------------------------------------------------------
# 2. Data loading helpers
# ---------------------------------------------------------------------------

def _grower_slug_to_underscore(slug: str) -> str:
    return slug.replace("-", "_")


def load_boundaries(grower_slug: str) -> gpd.GeoDataFrame | None:
    farm = GROWERS[grower_slug]["farm"]
    path = (
        DATA_ROOT
        / "data-pipeline"
        / "growers"
        / grower_slug
        / "farms"
        / farm
        / "boundary"
        / "field_boundaries.geojson"
    )
    if not path.exists():
        print(f"WARNING: boundary not found for {grower_slug}")
        return None
    gdf = gpd.read_file(str(path))
    gdf["grower"] = grower_slug
    gdf["grower_label"] = GROWERS[grower_slug]["label"]
    return gdf


def load_weather(grower_slug: str) -> pd.DataFrame | None:
    farm = GROWERS[grower_slug]["farm"]
    slug_us = _grower_slug_to_underscore(grower_slug)
    path = (
        DATA_ROOT
        / "data-pipeline"
        / "growers"
        / grower_slug
        / "farms"
        / farm
        / "derived"
        / "tables"
        / f"{slug_us}_weather_2021_2025.csv"
    )
    if not path.exists():
        print(f"WARNING: weather not found for {grower_slug}")
        return None
    df = pd.read_csv(str(path), parse_dates=["date"])
    df["grower"] = grower_slug
    df["grower_label"] = GROWERS[grower_slug]["label"]
    return df


def load_cdl_year(grower_slug: str, year: int) -> pd.DataFrame | None:
    farm = GROWERS[grower_slug]["farm"]
    slug_us = _grower_slug_to_underscore(grower_slug)
    path = (
        DATA_ROOT
        / "data-pipeline"
        / "growers"
        / grower_slug
        / "farms"
        / farm
        / "derived"
        / "tables"
        / f"{slug_us}_{year}_cdl.csv"
    )
    if not path.exists():
        return None
    df = pd.read_csv(str(path))
    df["grower"] = grower_slug
    df["grower_label"] = GROWERS[grower_slug]["label"]
    return df


def load_cdl_full(grower_slug: str) -> pd.DataFrame | None:
    farm = GROWERS[grower_slug]["farm"]
    slug_us = _grower_slug_to_underscore(grower_slug)
    path = (
        DATA_ROOT
        / "data-pipeline"
        / "growers"
        / grower_slug
        / "farms"
        / farm
        / "derived"
        / "tables"
        / f"{slug_us}_cdl_2021_2025_full_composition.csv"
    )
    if not path.exists():
        return None
    df = pd.read_csv(str(path))
    df["grower"] = grower_slug
    return df


def load_rotation(grower_slug: str) -> pd.DataFrame | None:
    farm = GROWERS[grower_slug]["farm"]
    slug_us = _grower_slug_to_underscore(grower_slug)
    path = (
        DATA_ROOT
        / "data-pipeline"
        / "growers"
        / grower_slug
        / "farms"
        / farm
        / "derived"
        / "tables"
        / f"{slug_us}_crop_rotation.csv"
    )
    if not path.exists():
        return None
    return pd.read_csv(str(path))


# ---------------------------------------------------------------------------
# 3. Boundary analysis
# ---------------------------------------------------------------------------


def compute_compactness(gdf: gpd.GeoDataFrame) -> pd.Series:
    """Compactness = 4 * pi * area / perimeter^2. Circle = 1."""
    # Reproject to UTM zone for accurate area/perimeter
    gdf_proj = gdf.to_crs(epsg=32616)  # UTM 16N covers Illinois/Iowa/Nebraska latitudes
    perim = gdf_proj.geometry.boundary.length
    area = gdf_proj.geometry.area
    return (4 * np.pi * area) / (perim ** 2)


def plot_field_area_distribution(all_boundaries: gpd.GeoDataFrame) -> None:
    fig, ax = plt.subplots(figsize=(10, 6))
    order = [GROWERS[g]["label"] for g in GROWERS]
    sns.boxplot(
        data=all_boundaries, x="grower_label", y="area_acres", order=order, hue="grower_label", palette="Set2", ax=ax, legend=False
    )
    ax.set_title("Field Area Distribution by Grower", fontsize=14, fontweight="bold")
    ax.set_xlabel("Grower", fontsize=12)
    ax.set_ylabel("Field Area (acres)", fontsize=12)
    ax.set_yscale("log")
    plt.tight_layout()
    save(fig, "field_area_distribution.png")


def plot_total_mean_area(all_boundaries: gpd.GeoDataFrame) -> None:
    stats_df = (
        all_boundaries.groupby("grower_label")["area_acres"]
        .agg(total="sum", mean="mean", count="count")
        .reset_index()
    )
    fig, ax = plt.subplots(figsize=(10, 6))
    x = np.arange(len(stats_df))
    width = 0.35
    ax.bar(x - width / 2, stats_df["total"], width, label="Total Area (acres)", color="steelblue")
    ax2 = ax.twinx()
    ax2.bar(x + width / 2, stats_df["mean"], width, label="Mean Area (acres)", color="coral")
    ax.set_xticks(x)
    ax.set_xticklabels(stats_df["grower_label"], rotation=15, ha="right")
    ax.set_ylabel("Total Area (acres)", color="steelblue")
    ax2.set_ylabel("Mean Area (acres)", color="coral")
    ax.set_title("Total and Mean Field Area by Grower", fontsize=14, fontweight="bold")
    lines1, labels1 = ax.get_legend_handles_labels()
    lines2, labels2 = ax2.get_legend_handles_labels()
    ax.legend(lines1 + lines2, labels1 + labels2, loc="upper right")
    plt.tight_layout()
    save(fig, "total_mean_area_by_grower.png")


def plot_compactness(all_boundaries: gpd.GeoDataFrame) -> None:
    all_boundaries = all_boundaries.copy()
    all_boundaries["compactness"] = compute_compactness(all_boundaries)
    fig, ax = plt.subplots(figsize=(10, 7))
    colors = {"illinois-grower": "#1f77b4", "iowa-grower": "#ff7f0e", "nebraska-grower": "#2ca02c"}
    for g in GROWERS:
        sub = all_boundaries[all_boundaries["grower"] == g]
        ax.scatter(
            sub["area_acres"],
            sub["compactness"],
            c=colors[g],
            label=GROWERS[g]["label"],
            alpha=0.7,
            s=80,
            edgecolors="black",
            linewidth=0.5,
        )
    # Pearson across all points
    r, p = stats.pearsonr(all_boundaries["area_acres"], all_boundaries["compactness"])
    n = len(all_boundaries)
    ax.annotate(
        f"Pearson r = {r:.3f}\np = {p:.4f}\nn = {n}",
        xy=(0.05, 0.95),
        xycoords="axes fraction",
        fontsize=11,
        verticalalignment="top",
        bbox=dict(boxstyle="round,pad=0.3", facecolor="white", edgecolor="gray"),
    )
    ax.set_xlabel("Field Area (acres)", fontsize=12)
    ax.set_ylabel("Compactness (4πA / P²)", fontsize=12)
    ax.set_title("Field Area vs. Compactness by Grower", fontsize=14, fontweight="bold")
    ax.legend(title="Grower")
    ax.set_xscale("log")
    plt.tight_layout()
    save(fig, "compactness_scatter.png")


# ---------------------------------------------------------------------------
# 4. Weather analysis
# ---------------------------------------------------------------------------


def plot_monthly_climatology(all_weather: pd.DataFrame) -> None:
    all_weather = all_weather.copy()
    all_weather["month"] = all_weather["date"].dt.month
    monthly = (
        all_weather.groupby(["grower_label", "month"])
        .agg(mean_temp=("T2M", "mean"), mean_precip=("PRECTOTCORR", "mean"))
        .reset_index()
    )

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10, 10), sharex=True)
    for g in GROWERS:
        sub = monthly[monthly["grower_label"] == GROWERS[g]["label"]]
        ax1.plot(sub["month"], sub["mean_temp"], marker="o", label=GROWERS[g]["label"], linewidth=2)
        ax2.plot(sub["month"], sub["mean_precip"], marker="s", label=GROWERS[g]["label"], linewidth=2)
    ax1.set_ylabel("Mean Temperature (°C)", fontsize=12)
    ax1.set_title("Monthly Climatology by Grower (2021–2025)", fontsize=14, fontweight="bold")
    ax1.legend()
    ax1.grid(True, alpha=0.3)
    ax2.set_ylabel("Mean Precipitation (mm/day)", fontsize=12)
    ax2.set_xlabel("Month", fontsize=12)
    ax2.set_xticks(range(1, 13))
    ax2.set_xticklabels(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])
    ax2.legend()
    ax2.grid(True, alpha=0.3)
    plt.tight_layout()
    save(fig, "monthly_climatology.png")


def plot_interannual_variability(all_weather: pd.DataFrame) -> None:
    all_weather = all_weather.copy()
    all_weather["year"] = all_weather["date"].dt.year
    annual = (
        all_weather.groupby(["grower_label", "year"])
        .agg(total_precip=("PRECTOTCORR", "sum"), mean_temp=("T2M", "mean"))
        .reset_index()
    )

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14, 5))
    for g in GROWERS:
        sub = annual[annual["grower_label"] == GROWERS[g]["label"]]
        ax1.plot(sub["year"], sub["total_precip"], marker="o", label=GROWERS[g]["label"], linewidth=2)
        ax2.plot(sub["year"], sub["mean_temp"], marker="s", label=GROWERS[g]["label"], linewidth=2)
    ax1.set_title("Annual Total Precipitation", fontsize=13, fontweight="bold")
    ax1.set_ylabel("Total Precipitation (mm/year)", fontsize=11)
    ax1.set_xlabel("Year", fontsize=11)
    ax1.legend()
    ax1.grid(True, alpha=0.3)
    ax2.set_title("Annual Mean Temperature", fontsize=13, fontweight="bold")
    ax2.set_ylabel("Mean Temperature (°C)", fontsize=11)
    ax2.set_xlabel("Year", fontsize=11)
    ax2.legend()
    ax2.grid(True, alpha=0.3)
    plt.tight_layout()
    save(fig, "interannual_variability.png")


def plot_growing_degree_days(all_weather: pd.DataFrame) -> None:
    all_weather = all_weather.copy()
    all_weather["year"] = all_weather["date"].dt.year
    all_weather["month"] = all_weather["date"].dt.month
    all_weather["day"] = all_weather["date"].dt.day

    # Growing season: Apr 1 – Oct 31
    gs = all_weather[all_weather["month"].between(4, 10)].copy()
    # Daily GDD = max(0, (T2M_MAX + T2M_MIN)/2 - 10)
    gs["gdd_daily"] = ((gs["T2M_MAX"] + gs["T2M_MIN"]) / 2 - 10).clip(lower=0)

    # Accumulate per field-year
    yearly_gdd = (
        gs.groupby(["grower_label", "field_id", "year"])["gdd_daily"]
        .sum()
        .reset_index(name="gdd_total")
    )
    # Mean, min, max per grower-year
    grower_year = (
        yearly_gdd.groupby(["grower_label", "year"])
        .agg(mean_gdd=("gdd_total", "mean"), min_gdd=("gdd_total", "min"), max_gdd=("gdd_total", "max"))
        .reset_index()
    )
    # Overall mean, min, max per grower across 2021–2025
    summary = (
        grower_year.groupby("grower_label")
        .agg(overall_mean=("mean_gdd", "mean"), overall_min=("min_gdd", "min"), overall_max=("max_gdd", "max"))
        .reset_index()
    )

    fig, ax = plt.subplots(figsize=(10, 6))
    x = np.arange(len(summary))
    ax.bar(x, summary["overall_mean"], color="mediumseagreen", edgecolor="black")
    ax.errorbar(
        x,
        summary["overall_mean"],
        yerr=[
            summary["overall_mean"] - summary["overall_min"],
            summary["overall_max"] - summary["overall_mean"],
        ],
        fmt="none",
        ecolor="black",
        capsize=5,
        capthick=2,
    )
    ax.set_xticks(x)
    ax.set_xticklabels(summary["grower_label"], rotation=15, ha="right")
    ax.set_ylabel("Growing Degree Days (°C-days)", fontsize=12)
    ax.set_title(
        "Mean Growing-Season GDD (Base 10°C, Apr–Oct)\nwith Min–Max Range (2021–2025)",
        fontsize=14,
        fontweight="bold",
    )
    ax.grid(axis="y", alpha=0.3)
    plt.tight_layout()
    save(fig, "growing_degree_days.png")


# ---------------------------------------------------------------------------
# 5. CDL / Cropland analysis
# ---------------------------------------------------------------------------


def plot_crop_composition(all_cdl: pd.DataFrame, all_boundaries: gpd.GeoDataFrame) -> None:
    cdl_2025 = all_cdl[all_cdl["year"] == 2025].copy()
    # Merge with boundaries to weight by actual field area
    areas = all_boundaries[["field_id", "area_acres"]].copy()
    merged = cdl_2025.merge(areas, on="field_id", how="inner")
    # Effective acres for each crop class = field_area * pct / 100
    merged["effective_acres"] = merged["area_acres"] * merged["pct"] / 100.0
    # Aggregate by grower and crop
    comp = merged.groupby(["grower_label", "crop_name"])["effective_acres"].sum().reset_index()
    # Normalize to 100% per grower
    grower_totals = comp.groupby("grower_label")["effective_acres"].sum().reset_index()
    grower_totals = grower_totals.rename(columns={"effective_acres": "total_acres"})
    comp = comp.merge(grower_totals, on="grower_label")
    comp["pct_of_cropland"] = 100.0 * comp["effective_acres"] / comp["total_acres"]
    # Bucket small crops (< 5%) into "Other"
    comp.loc[comp["pct_of_cropland"] < 5, "crop_name"] = "Other"
    # Re-aggregate after bucketing
    comp = comp.groupby(["grower_label", "crop_name"])["pct_of_cropland"].sum().reset_index()
    # Pivot for stacked bar
    pivot = comp.pivot(index="grower_label", columns="crop_name", values="pct_of_cropland").fillna(0)
    # Sort columns alphabetically for consistent legend
    pivot = pivot.reindex(columns=sorted(pivot.columns))

    fig, ax = plt.subplots(figsize=(10, 6))
    pivot.plot(kind="barh", stacked=True, ax=ax, colormap="tab20", edgecolor="black", linewidth=0.5)
    ax.set_title("2025 Crop Composition by Grower (% of cropland)", fontsize=14, fontweight="bold")
    ax.set_xlabel("% of cropland area", fontsize=12)
    ax.set_ylabel("Grower", fontsize=12)
    ax.set_xlim(0, 100)
    ax.legend(title="Crop", bbox_to_anchor=(1.05, 1), loc="upper left")
    plt.tight_layout()
    save(fig, "crop_composition_2025.png")


def plot_crop_rotation_heatmap(all_cdl: pd.DataFrame) -> None:
    # Dominant crop per field-year
    dominant = all_cdl.loc[all_cdl.groupby(["grower", "field_id", "year"])["pct"].idxmax()].copy()
    # Map crops to numeric codes for heatmap
    crop_map = {c: i for i, c in enumerate(sorted(dominant["crop_name"].unique()))}
    dominant["crop_code"] = dominant["crop_name"].map(crop_map)

    # Sort: Illinois first, then Iowa (Nebraska excluded — no CDL)
    dominant = dominant[dominant["grower"].isin(["illinois-grower", "iowa-grower"])].copy()
    order = ["illinois-grower", "iowa-grower"]
    frames = []
    for g in order:
        sub = dominant[dominant["grower"] == g].copy()
        sub = sub.sort_values(["field_id", "year"])
        frames.append(sub)
    combined = pd.concat(frames, ignore_index=True)

    # Pivot: field_id x year
    pivot = combined.pivot(index="field_id", columns="year", values="crop_code")
    # Drop any rows with NaN
    pivot = pivot.dropna()

    fig, ax = plt.subplots(figsize=(10, 12))
    # Use discrete colormap
    n_crops = len(crop_map)
    cmap = plt.colormaps.get_cmap("tab20")
    cmap = cmap.resampled(n_crops)
    im = ax.imshow(pivot.values, aspect="auto", cmap=cmap, interpolation="nearest")
    ax.set_xticks(range(len(pivot.columns)))
    ax.set_xticklabels(pivot.columns)
    ax.set_yticks(range(len(pivot.index)))
    ax.set_yticklabels(pivot.index, fontsize=8)
    ax.set_title("Crop Rotation 2021–2025 by Field\n(Dominant CDL Crop)", fontsize=14, fontweight="bold")
    ax.set_xlabel("Year", fontsize=12)

    # Add grower separator line
    illinois_fields = combined[combined["grower"] == "illinois-grower"]["field_id"].nunique()
    if illinois_fields < len(pivot.index):
        ax.axhline(y=illinois_fields - 0.5, color="black", linewidth=2)
        ax.text(
            len(pivot.columns) - 0.5,
            illinois_fields / 2 - 0.5,
            "Illinois",
            ha="right",
            va="center",
            fontsize=10,
            fontweight="bold",
            color="white",
            bbox=dict(boxstyle="round,pad=0.2", facecolor="black", alpha=0.7),
        )
        ax.text(
            len(pivot.columns) - 0.5,
            illinois_fields + (len(pivot.index) - illinois_fields) / 2 - 0.5,
            "Iowa",
            ha="right",
            va="center",
            fontsize=10,
            fontweight="bold",
            color="white",
            bbox=dict(boxstyle="round,pad=0.2", facecolor="black", alpha=0.7),
        )

    # Colorbar with crop names
    cbar = plt.colorbar(im, ax=ax, shrink=0.6)
    cbar.set_ticks(range(n_crops))
    cbar.set_ticklabels([k for k, v in sorted(crop_map.items(), key=lambda x: x[1])])
    cbar.set_label("Crop", fontsize=10)

    plt.tight_layout()
    save(fig, "crop_rotation_heatmap.png")


def plot_area_vs_diversity(all_boundaries: gpd.GeoDataFrame, all_cdl: pd.DataFrame) -> None:
    # Compute distinct crop count per field 2021-2025
    dominant = all_cdl.loc[all_cdl.groupby(["field_id", "year"])["pct"].idxmax()].copy()
    diversity = dominant.groupby("field_id")["crop_name"].nunique().reset_index(name="crop_diversity")
    # Merge with boundaries
    merged = all_boundaries[["field_id", "area_acres", "grower", "grower_label"]].merge(
        diversity, on="field_id", how="inner"
    )

    fig, ax = plt.subplots(figsize=(10, 7))
    colors = {"illinois-grower": "#1f77b4", "iowa-grower": "#ff7f0e"}
    for g in ["illinois-grower", "iowa-grower"]:
        sub = merged[merged["grower"] == g]
        ax.scatter(
            sub["area_acres"],
            sub["crop_diversity"],
            c=colors[g],
            label=GROWERS[g]["label"],
            alpha=0.7,
            s=80,
            edgecolors="black",
            linewidth=0.5,
        )
    r, p = stats.pearsonr(merged["area_acres"], merged["crop_diversity"])
    n = len(merged)
    ax.annotate(
        f"Pearson r = {r:.3f}\np = {p:.4f}\nn = {n}",
        xy=(0.05, 0.95),
        xycoords="axes fraction",
        fontsize=11,
        verticalalignment="top",
        bbox=dict(boxstyle="round,pad=0.3", facecolor="white", edgecolor="gray"),
    )
    ax.set_xlabel("Field Area (acres)", fontsize=12)
    ax.set_ylabel("Distinct Crops per Field (2021–2025)", fontsize=12)
    ax.set_title("Field Area vs. Crop Diversity", fontsize=14, fontweight="bold")
    ax.legend(title="Grower")
    ax.set_xscale("log")
    ax.set_yticks(range(1, int(merged["crop_diversity"].max()) + 2))
    plt.tight_layout()
    save(fig, "area_vs_crop_diversity.png")


# ---------------------------------------------------------------------------
# 6. Geospatial map
# ---------------------------------------------------------------------------


def plot_multi_panel_map(all_boundaries: gpd.GeoDataFrame, cdl_2025: pd.DataFrame | None) -> None:
    # Reproject to EPSG:5070 (US Albers Equal Area)
    gdf = all_boundaries.copy()
    gdf = gdf.to_crs(epsg=5070)

    # Get dominant crop for 2025 where available
    if cdl_2025 is not None and not cdl_2025.empty:
        dominant = cdl_2025.loc[cdl_2025.groupby(["grower", "field_id"])["pct"].idxmax()]
        crop_map = {c: i for i, c in enumerate(sorted(dominant["crop_name"].unique()))}
        dominant["crop_code"] = dominant["crop_name"].map(crop_map)
        gdf = gdf.merge(dominant[["field_id", "crop_name", "crop_code"]], on="field_id", how="left")
    else:
        gdf["crop_name"] = None
        gdf["crop_code"] = np.nan

    fig, axes = plt.subplots(1, 3, figsize=(18, 6))
    states = {
        "illinois-grower": ("IL", "Illinois"),
        "iowa-grower": ("IA", "Iowa"),
        "nebraska-grower": ("NE", "Nebraska"),
    }
    crop_colors = plt.colormaps.get_cmap("tab10")

    for idx, (g, (abbr, name)) in enumerate(states.items()):
        ax = axes[idx]
        sub = gdf[gdf["grower"] == g]
        if g in ["illinois-grower", "iowa-grower"] and "crop_code" in sub.columns:
            sub.plot(
                column="crop_code",
                cmap=crop_colors,
                legend=False,
                edgecolor="black",
                linewidth=0.5,
                ax=ax,
            )
        else:
            sub.plot(
                column="area_acres",
                cmap="YlOrRd",
                legend=True,
                legend_kwds={"label": "Area (acres)", "shrink": 0.6},
                edgecolor="black",
                linewidth=0.5,
                ax=ax,
            )
        ax.set_title(f"{name}\n({GROWERS[g]['label']})", fontsize=12, fontweight="bold")
        ax.set_xlabel("Easting (m)", fontsize=9)
        ax.set_ylabel("Northing (m)", fontsize=9)
        # Turn off axis for cleaner look
        ax.set_axis_off()

    # Add overall title
    fig.suptitle(
        "Field Boundaries by Grower (EPSG:5070 US Albers Equal Area)",
        fontsize=14,
        fontweight="bold",
        y=1.02,
    )

    # Add a legend for crops on the first two panels
    if cdl_2025 is not None and not cdl_2025.empty:
        handles = []
        for crop, code in sorted(crop_map.items(), key=lambda x: x[1]):
            handles.append(plt.Rectangle((0, 0), 1, 1, fc=crop_colors(code)))
        fig.legend(
            handles,
            [c for c, _ in sorted(crop_map.items(), key=lambda x: x[1])],
            title="Crop (IL / IA)",
            loc="lower center",
            ncol=min(len(crop_map), 5),
            bbox_to_anchor=(0.5, -0.05),
        )

    plt.tight_layout()
    save(fig, "multi_panel_field_map.png")


# ---------------------------------------------------------------------------
# 7. Summary writer
# ---------------------------------------------------------------------------


def write_summary_md(all_boundaries: gpd.GeoDataFrame, all_weather: pd.DataFrame, all_cdl: pd.DataFrame | None, output_dir: Path) -> None:
    lines = [
        "# Assignment 2 EDA Summary",
        "",
        "Generated by `eda-field-weather-cdl` subskill.",
        "",
        "## Dataset Overview",
        "",
    ]
    for g in GROWERS:
        n_fields = len(all_boundaries[all_boundaries["grower"] == g])
        total_ac = all_boundaries[all_boundaries["grower"] == g]["area_acres"].sum()
        lines.append(f"- **{GROWERS[g]['label']}**: {n_fields} fields, {total_ac:.1f} total acres")
    lines.append("")
    lines.append("## Data Coverage")
    lines.append("")
    lines.append("| Layer | Illinois | Iowa | Nebraska |")
    lines.append("|-------|----------|------|----------|")
    lines.append("| Boundaries | 10 fields | 10 fields | 10 fields |")
    lines.append("| Weather (2021–2025) | 10 fields | 10 fields | 10 fields |")
    if all_cdl is not None and not all_cdl.empty:
        il_cdl = all_cdl[all_cdl["grower"] == "illinois-grower"]["field_id"].nunique()
        ia_cdl = all_cdl[all_cdl["grower"] == "iowa-grower"]["field_id"].nunique()
        lines.append(f"| CDL 2025 | {il_cdl} fields | {ia_cdl} fields | **Unavailable** |")
    else:
        lines.append("| CDL 2025 | **Unavailable** | **Unavailable** | **Unavailable** |")
    lines.append("")
    lines.append("## Nebraska CDL Limitation")
    lines.append("")
    lines.append(
        "Nebraska CDL/cropland data is unavailable due to a NASS geodata server outage (503 Service Unavailable) "
        "during data collection. All Nebraska CDL-derived visualizations are omitted. "
        "Nebraska fields are shown on the geospatial map colored by area instead of crop class."
    )
    lines.append("")
    lines.append("## Outputs")
    lines.append("")
    lines.append("### Field Boundaries")
    lines.append("1. `field_area_distribution.png` — Box plot of field area by grower")
    lines.append("2. `total_mean_area_by_grower.png` — Total and mean area per grower")
    lines.append("3. `compactness_scatter.png` — Area vs. compactness scatter with Pearson r")
    lines.append("")
    lines.append("### Weather")
    lines.append("4. `monthly_climatology.png` — Mean monthly temperature and precipitation")
    lines.append("5. `interannual_variability.png` — Annual total precip and mean temp")
    lines.append("6. `growing_degree_days.png` — Mean GDD (base 10°C, Apr–Oct) with min–max range")
    lines.append("")
    lines.append("### CDL / Cropland")
    lines.append("7. `crop_composition_2025.png` — 2025 crop composition by grower")
    lines.append("8. `crop_rotation_heatmap.png` — Field × year heatmap (Illinois + Iowa)")
    lines.append("9. `area_vs_crop_diversity.png` — Field area vs. crop diversity with Pearson r")
    lines.append("")
    lines.append("### Geospatial")
    lines.append("10. `multi_panel_field_map.png` — 3-panel map in EPSG:5070 with US Albers projection")
    lines.append("")
    lines.append("## Projection Note")
    lines.append("")
    lines.append("The geospatial map uses **EPSG:5070 (US Albers Equal Area)** for honest field-size comparison.")
    lines.append("")
    lines.append("---")
    lines.append("*End of summary*")

    text = "\n".join(lines)
    (output_dir / "eda_summary.md").write_text(text, encoding="utf-8")
    print("  Saved eda_summary.md")


# ---------------------------------------------------------------------------
# 8. Utilities
# ---------------------------------------------------------------------------

def save(fig: plt.Figure, filename: str) -> None:
    runtime_path = RUNTIME_OUTPUT / filename
    fig.savefig(runtime_path, dpi=DPI, bbox_inches="tight")
    # Also copy to examples/output
    examples_path = EXAMPLES_OUTPUT / filename
    fig.savefig(examples_path, dpi=DPI, bbox_inches="tight")
    plt.close(fig)
    print(f"  Saved {filename}")


def load_all_data() -> tuple[gpd.GeoDataFrame | None, pd.DataFrame | None, pd.DataFrame | None]:
    print("Loading boundaries...")
    bound_frames = []
    for g in GROWERS:
        df = load_boundaries(g)
        if df is not None:
            bound_frames.append(df)
    all_boundaries = gpd.GeoDataFrame(pd.concat(bound_frames, ignore_index=True)) if bound_frames else None

    print("Loading weather...")
    weather_frames = []
    for g in GROWERS:
        df = load_weather(g)
        if df is not None:
            weather_frames.append(df)
    all_weather = pd.concat(weather_frames, ignore_index=True) if weather_frames else None

    print("Loading CDL...")
    cdl_frames = []
    for g in GROWERS:
        if g == "nebraska-grower":
            continue  # Known outage
        for year in range(2021, 2026):
            df = load_cdl_year(g, year)
            if df is not None:
                df["year"] = year
                cdl_frames.append(df)
    all_cdl = pd.concat(cdl_frames, ignore_index=True) if cdl_frames else None
    if all_cdl is not None and not all_cdl.empty:
        print(f"  CDL loaded: {all_cdl['field_id'].nunique()} fields, {all_cdl['year'].nunique()} years")
    else:
        print("  WARNING: no CDL data loaded")

    return all_boundaries, all_weather, all_cdl


# ---------------------------------------------------------------------------
# 9. Main
# ---------------------------------------------------------------------------

def main() -> int:
    sns.set_style(SEABORN_STYLE)

    all_boundaries, all_weather, all_cdl = load_all_data()
    if all_boundaries is None or all_weather is None:
        print("ERROR: missing required data layers")
        return 1

    print("\nGenerating Field Boundary visualizations...")
    plot_field_area_distribution(all_boundaries)
    plot_total_mean_area(all_boundaries)
    plot_compactness(all_boundaries)

    print("\nGenerating Weather visualizations...")
    plot_monthly_climatology(all_weather)
    plot_interannual_variability(all_weather)
    plot_growing_degree_days(all_weather)

    print("\nGenerating CDL visualizations...")
    if all_cdl is not None and not all_cdl.empty:
        plot_crop_composition(all_cdl, all_boundaries)
        plot_crop_rotation_heatmap(all_cdl)
        plot_area_vs_diversity(all_boundaries, all_cdl)
    else:
        print("  SKIPPING CDL plots — no CDL data available")

    print("\nGenerating Geospatial map...")
    cdl_2025 = all_cdl[all_cdl["year"] == 2025].copy() if all_cdl is not None else None
    plot_multi_panel_map(all_boundaries, cdl_2025)

    print("\nWriting summary...")
    write_summary_md(all_boundaries, all_weather, all_cdl, RUNTIME_OUTPUT)
    # Also copy summary to examples
    summary_src = RUNTIME_OUTPUT / "eda_summary.md"
    summary_dst = EXAMPLES_OUTPUT / "eda_summary.md"
    summary_dst.write_text(summary_src.read_text(encoding="utf-8"), encoding="utf-8")

    print("\n" + "=" * 60)
    print("EDA complete!")
    print(f"  Runtime outputs:  {RUNTIME_OUTPUT}")
    print(f"  Example outputs:  {EXAMPLES_OUTPUT}")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
