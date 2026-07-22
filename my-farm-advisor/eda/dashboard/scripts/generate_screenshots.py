#!/usr/bin/env python3
"""Generate static PNG screenshots from the dashboard summary CSVs using Kaleido."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src" / "lib"))
from dashboard_v2 import _build_bar_ranking, _build_soil_chart, _build_scatter, _build_weather_figure  # noqa: E402

GROWERS = ["illinois-grower", "iowa-grower", "nebraska-grower"]
DATA_ROOT = Path(os.environ.get("DATA_PIPELINE_DATA_ROOT", "/home/coder/my-farm-advisor-runtime")) / "data-pipeline"
OUT_DIR = Path(__file__).resolve().parent.parent / "examples" / "output"


def _save(fig_dict: dict, path: Path) -> None:
    if not fig_dict or not fig_dict.get("data"):
        return
    fig = go.Figure(data=fig_dict["data"], layout=fig_dict.get("layout", {}))
    fig.write_image(str(path), width=1200, height=600, scale=1)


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

        # Weather: need daily weather JSON; skip if unavailable (weather fig needs raw data)
        # We'll skip weather screenshot because it needs daily series, not just summary
        print(f"✓ {grower}: screenshots saved to {OUT_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
