#!/usr/bin/env python3
"""
Entry point for the Row Crop Intelligence Dashboard subskill.

Usage:
    export DATA_PIPELINE_DATA_ROOT=/absolute/path/to/my-farm-advisor-runtime
    cd my-farm-advisor/eda/dashboard
    ${DATA_PIPELINE_DATA_ROOT}/data-pipeline/.venv/bin/python scripts/run_dashboard.py
"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

# Add local src/lib to path
_HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_HERE / "src" / "lib"))

from dashboard_v2 import run_grower_dashboard  # noqa: E402

GROWERS = ["illinois-grower", "iowa-grower", "nebraska-grower"]


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    data_root = os.environ.get("DATA_PIPELINE_DATA_ROOT")
    if not data_root:
        logging.error("DATA_PIPELINE_DATA_ROOT is not set.")
        return 1

    ok = 0
    for grower in GROWERS:
        try:
            summary_path, html_path = run_grower_dashboard(grower)
            print(f"\n✓ {grower}: {summary_path} | {html_path}\n")
            ok += 1
        except Exception as exc:
            logging.exception("Failed for %s: %s", grower, exc)
            print(f"\n✗ {grower}: {exc}\n")

    print(f"\n=== Done: {ok}/{len(GROWERS)} growers succeeded ===")
    return 0 if ok == len(GROWERS) else 1


if __name__ == "__main__":
    sys.exit(main())
