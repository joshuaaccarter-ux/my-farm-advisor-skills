#!/usr/bin/env python3
"""Generate static PNG screenshots from the dashboard summary CSVs using Kaleido."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
import plotly.graph_objects as go

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src" / "lib"))
from dashboard_v2 import (
    _build_bar_ranking,
    _build_offline_map,
    _build_online_map,
    _build_scatter,
    _build_soil_chart,
    _build_weather_figure,
)  # noqa: E402

GROWERS = ["illinois-grower", "iowa-grower", "nebraska-grower"]
DATA_ROOT = Path(os.environ.get("DATA_PIPELINE_DATA_ROOT", "/home/coder/my-farm-advisor-runtime")) / "data-pipeline"
OUT_DIR = Path(__file__).resolve().parent.parent / "examples" / "output"


def _save(fig_dict: dict, path: Path, width: int = 1200, height: int = 600) -> None:
    if not fig_dict or not fig_dict.get("data"):
        return
    fig = go.Figure(data=fig_dict["data"], layout=fig_dict.get("layout", {}))
    fig.write_image(str(path), width=width, height=height, scale=1)


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for grower in GROWERS:
        csv_path = DATA_ROOT / "growers" / grower / "dashboard" / f"{grower}_field_summary.csv"
        if not csv_path.exists():
            print(f"Missing {csv_path}")
            continue
        df = pd.read_csv(csv_path)

        _save(_build_bar_ranking(df), OUT_DIR / f"{grower}_bar_ranking.png")
        _save(_build_soil_chart(df), OUT_DIR / f"{grower}_soil.png")
        _save(_build_scatter(df), OUT_DIR / f"{grower}_scatter.png")

        # Map screenshots: load boundaries and generate both offline and online variants
        boundary_path = DATA_ROOT / "growers" / grower / "farms" / f"{grower}-farm" / "boundary" / "field_boundaries.geojson"
        if boundary_path.exists():
            gdf = gpd.read_file(boundary_path)
            _save(_build_offline_map(df, gdf), OUT_DIR / f"{grower}_map_offline.png", width=1200, height=640)
            _save(_build_online_map(df, gdf), OUT_DIR / f"{grower}_map_online.png", width=1200, height=640)
        else:
            print(f"  Warning: no boundaries for {grower}, skipping map screenshots")

        # Weather: need daily weather JSON; skip if unavailable
        print(f"✓ {grower}: screenshots saved to {OUT_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
