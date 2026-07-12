#!/usr/bin/env python3
# pyright: reportMissingImports=false, reportArgumentType=false, reportCallIssue=false, reportAttributeAccessIssue=false
"""Standalone CLI for generating an offline Grower Field Weather Dashboard.

Usage:
    python scripts/generate_weather_dashboard.py --farm-dir <path>
    python scripts/generate_weather_dashboard.py --growers-dir <path>
    python scripts/generate_weather_dashboard.py                     # auto-discovery
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

_LOCAL_LIB = Path(__file__).resolve().parent / "lib"
sys.path.insert(0, str(_LOCAL_LIB))

from dashboard_generator import (  # noqa: E402
    FarmDiscoveryError,
    discover_farm_dir,
    generate_dashboard,
)
from runtime_paths import resolve_runtime_paths  # noqa: E402

logger = logging.getLogger("generate_weather_dashboard")


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def main() -> None:
    _setup_logging()
    parser = argparse.ArgumentParser(
        description="Generate an offline Grower Field Weather Dashboard"
    )
    parser.add_argument(
        "--farm-dir",
        default=None,
        help="Path to a farm output directory (e.g., .../growers/<g>/farms/<f>)",
    )
    parser.add_argument(
        "--growers-dir",
        default=None,
        help="Path to growers root directory; a single farm will be auto-selected",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Explicit output HTML path; defaults to <farm-dir>/derived/dashboards/<farm-id>_dashboard.html",
    )
    parser.add_argument(
        "--no-basemap",
        action="store_true",
        help="Skip satellite basemap acquisition and use a neutral background",
    )
    parser.add_argument(
        "--data-root",
        default=None,
        help="Override DATA_PIPELINE_DATA_ROOT for runtime base resolution",
    )
    args = parser.parse_args()

    env_root = args.data_root or os.environ.get("DATA_PIPELINE_DATA_ROOT")
    try:
        farm_dir = discover_farm_dir(
            farm_dir=args.farm_dir,
            growers_dir=args.growers_dir,
            env_root=env_root,
        )
    except FarmDiscoveryError as exc:
        logger.error("%s", exc)
        sys.exit(1)

    logger.info("Resolved farm directory: %s", farm_dir)

    runtime_base = None
    if env_root:
        runtime_base = Path(env_root).expanduser().resolve(strict=False) / "data-pipeline"

    try:
        output = generate_dashboard(
            farm_dir=farm_dir,
            output_path=args.output,
            no_basemap=args.no_basemap,
            runtime_base=runtime_base,
        )
    except Exception as exc:
        logger.exception("Dashboard generation failed: %s", exc)
        sys.exit(1)

    print(output)


if __name__ == "__main__":
    main()
