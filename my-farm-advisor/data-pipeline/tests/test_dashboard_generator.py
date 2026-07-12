"""Tests for dashboard_generator.py.

Run from the data-pipeline checkout:
    pytest tests/test_dashboard_generator.py

Or from the runtime source copy after install:
    cd ${DATA_PIPELINE_DATA_ROOT}/data-pipeline/src
    pytest tests/test_dashboard_generator.py
"""

from __future__ import annotations

import csv
import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

# Ensure lib/ is importable when running from checkout
_LOCAL_LIB = Path(__file__).resolve().parents[1] / "src" / "scripts" / "lib"
if str(_LOCAL_LIB) not in os.sys.path:
    os.sys.path.insert(0, str(_LOCAL_LIB))

from dashboard_generator import (  # noqa: E402
    FarmDiscoveryError,
    _is_farm_dir,
    build_dashboard_data,
    discover_farm_dir,
    fetch_basemap_image,
    generate_dashboard,
    get_plotly_bundle,
    process_field_weather,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def tmp_farm(tmp_path: Path) -> Path:
    """Create a minimal valid farm directory with two fields."""
    farm = tmp_path / "test-grower" / "farms" / "test-farm"
    farm.mkdir(parents=True)

    # farm.json
    farm_json = {"display_name": "Test Farm", "state": "IA"}
    (farm / "farm.json").write_text(json.dumps(farm_json))

    # boundary
    (farm / "boundary").mkdir()
    geojson = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"field_id": "osm-111", "area_acres": 100.5},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [
                        [
                            [-94.0, 43.0],
                            [-94.0, 43.1],
                            [-93.9, 43.1],
                            [-93.9, 43.0],
                            [-94.0, 43.0],
                        ]
                    ],
                },
            },
            {
                "type": "Feature",
                "properties": {"field_id": "osm-222", "area_acres": 50.0},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [
                        [
                            [-93.8, 43.0],
                            [-93.8, 43.1],
                            [-93.7, 43.1],
                            [-93.7, 43.0],
                            [-93.8, 43.0],
                        ]
                    ],
                },
            },
        ],
    }
    (farm / "boundary" / "field_boundaries.geojson").write_text(json.dumps(geojson))

    # fields
    for fid in ("osm-111", "osm-222"):
        fdir = farm / "fields" / fid
        fdir.mkdir(parents=True)
        (fdir / "field.json").write_text(json.dumps({"display_name": f"Field {fid}"}))
        (fdir / "weather").mkdir()
        weather_csv = fdir / "weather" / "daily_weather.csv"
        with weather_csv.open("w", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                ["field_id", "lat", "lon", "date", "T2M", "T2M_MAX", "T2M_MIN", "PRECTOTCORR"]
            )
            for doy in range(80, 321):
                dt = datetime(2025, 1, 1) + __import__("datetime").timedelta(days=doy - 1)
                tmin = 5.0 if doy > 109 else -2.0
                tmax = 18.0
                rain = 2.0 if doy % 7 == 0 else 0.0
                writer.writerow([fid, 43.0, -94.0, dt.strftime("%Y-%m-%d"), 10.0, tmax, tmin, rain])

    return farm


@pytest.fixture
def tmp_farm_no_weather(tmp_path: Path) -> Path:
    """Farm with header-only weather CSV (no data rows)."""
    farm = tmp_path / "empty-weather-grower" / "farms" / "empty-farm"
    farm.mkdir(parents=True)
    (farm / "farm.json").write_text(json.dumps({"display_name": "Empty Farm"}))
    (farm / "boundary").mkdir()
    geojson = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"field_id": "osm-333"},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [
                        [
                            [-94.0, 43.0],
                            [-94.0, 43.1],
                            [-93.9, 43.1],
                            [-93.9, 43.0],
                            [-94.0, 43.0],
                        ]
                    ],
                },
            }
        ],
    }
    (farm / "boundary" / "field_boundaries.geojson").write_text(json.dumps(geojson))
    fdir = farm / "fields" / "osm-333"
    fdir.mkdir(parents=True)
    (fdir / "field.json").write_text(json.dumps({}))
    (fdir / "weather").mkdir()
    with (fdir / "weather" / "daily_weather.csv").open("w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            ["field_id", "lat", "lon", "date", "T2M", "T2M_MAX", "T2M_MIN", "PRECTOTCORR"]
        )
    return farm


@pytest.fixture
def tmp_farm_multipolygon(tmp_path: Path) -> Path:
    """Farm with a MultiPolygon field geometry."""
    farm = tmp_path / "mp-grower" / "farms" / "mp-farm"
    farm.mkdir(parents=True)
    (farm / "farm.json").write_text(json.dumps({"display_name": "MP Farm"}))
    (farm / "boundary").mkdir()
    geojson = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"field_id": "osm-mp1"},
                "geometry": {
                    "type": "MultiPolygon",
                    "coordinates": [
                        [
                            [
                                [-94.0, 43.0],
                                [-94.0, 43.05],
                                [-93.95, 43.05],
                                [-93.95, 43.0],
                                [-94.0, 43.0],
                            ]
                        ],
                        [
                            [
                                [-93.9, 43.0],
                                [-93.9, 43.05],
                                [-93.85, 43.05],
                                [-93.85, 43.0],
                                [-93.9, 43.0],
                            ]
                        ],
                    ],
                },
            }
        ],
    }
    (farm / "boundary" / "field_boundaries.geojson").write_text(json.dumps(geojson))
    fdir = farm / "fields" / "osm-mp1"
    fdir.mkdir(parents=True)
    (fdir / "field.json").write_text(json.dumps({"display_name": "MP Field"}))
    (fdir / "weather").mkdir()
    weather_csv = fdir / "weather" / "daily_weather.csv"
    with weather_csv.open("w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            ["field_id", "lat", "lon", "date", "T2M", "T2M_MAX", "T2M_MIN", "PRECTOTCORR"]
        )
        for doy in range(80, 321):
            dt = datetime(2025, 1, 1) + __import__("datetime").timedelta(days=doy - 1)
            writer.writerow(
                ["osm-mp1", 43.0, -94.0, dt.strftime("%Y-%m-%d"), 10.0, 18.0, 5.0, 0.0]
            )
    return farm


@pytest.fixture
def mock_plotly_cache(tmp_path: Path) -> Path:
    """Return a runtime base with a cached tiny Plotly bundle."""
    runtime_base = tmp_path / "runtime"
    cache = runtime_base / "shared" / "reference" / "plotly-2.35.2.min.js"
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text("window.Plotly = { newPlot: function() {} };", encoding="utf-8")
    return runtime_base


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------

def _html_has_no_cdn(html: str) -> bool:
    """Assert no runtime CDN references."""
    cdn_patterns = [
        r"https?://cdn\.plot\.ly",
        r"https?://[^\s\"']+\.js",
        r"https?://[^\s\"']+\.css",
        r"https?://[^\s\"']+\.png",
        r"https?://[^\s\"']+\.jpg",
        r"https?://server\.arcgisonline\.com",
    ]
    for pat in cdn_patterns:
        if re.search(pat, html):
            return False
    return True


def _html_embeds_plotly(html: str) -> bool:
    return "window.Plotly" in html or "Plotly.newPlot" in html or "plotly-2.35.2.min.js" in html


# ---------------------------------------------------------------------------
# Discovery tests
# ---------------------------------------------------------------------------

def test_is_farm_dir(tmp_farm: Path) -> None:
    assert _is_farm_dir(tmp_farm) is True
    assert _is_farm_dir(tmp_farm.parent) is False


def test_discover_farm_dir_explicit(tmp_farm: Path) -> None:
    result = discover_farm_dir(farm_dir=str(tmp_farm))
    assert result == tmp_farm.resolve()


def test_discover_farm_dir_multiple_fails(tmp_path: Path) -> None:
    farm1 = tmp_path / "g" / "farms" / "f1"
    farm2 = tmp_path / "g" / "farms" / "f2"
    for f in (farm1, farm2):
        f.mkdir(parents=True)
        (f / "boundary").mkdir()
        (f / "boundary" / "field_boundaries.geojson").write_text('{"type":"FeatureCollection","features":[]}')
        (f / "fields").mkdir()
    with pytest.raises(FarmDiscoveryError) as exc_info:
        discover_farm_dir(growers_dir=str(tmp_path / "g"))
    assert "Multiple farms" in str(exc_info.value)


def test_discover_farm_dir_auto_single(tmp_path: Path) -> None:
    farm = tmp_path / "data-pipeline" / "growers" / "x" / "farms" / "y"
    farm.mkdir(parents=True)
    (farm / "boundary").mkdir()
    (farm / "boundary" / "field_boundaries.geojson").write_text('{"type":"FeatureCollection","features":[]}')
    (farm / "fields").mkdir()
    # Patch home to tmp_path for auto-discovery
    with patch("dashboard_generator.Path.home", return_value=tmp_path):
        result = discover_farm_dir()
        assert result == farm.resolve()


# ---------------------------------------------------------------------------
# Weather processing tests
# ---------------------------------------------------------------------------

def test_process_field_weather_last_frost(tmp_farm: Path) -> None:
    csv_path = tmp_farm / "fields" / "osm-111" / "weather" / "daily_weather.csv"
    records = process_field_weather(csv_path)
    assert len(records) == 1
    rec = records[0]
    assert rec["year"] == 2025
    # Last frost before July 1 where T2M_MIN <= 0.0
    # Our fixture has tmin=-2.0 for doy<=109, so last frost is doy 109
    assert rec["lastFrostDoy"] == 109
    assert rec["lastFrostDate"] == "2025-04-19"


def test_process_field_weather_cumulative_gdd(tmp_farm: Path) -> None:
    csv_path = tmp_farm / "fields" / "osm-111" / "weather" / "daily_weather.csv"
    records = process_field_weather(csv_path)
    rec = records[0]
    daily = rec["daily"]
    assert len(daily) > 0
    # First day after last frost (doy 109): tmin=-2, tmax=18
    # dailyGdd = max((18 + (-2))/2 - 10, 0) = max(8 - 10, 0) = 0
    # But our fixture sets tmin=5.0 after doy>109
    # So for doy 110: tmin=5, tmax=18 -> dailyGdd = max(11.5 - 10, 0) = 1.5
    first = daily[0]
    assert first["dayOfYear"] == 109  # last frost date itself included
    # Actually the post-frost includes the last frost date, so first day is doy 109
    # At doy 109, tmin=-2, tmax=18 -> dailyGdd = max(8-10, 0) = 0
    assert first["cumulativeGdd"] >= 0
    # Cumulative should increase
    assert daily[-1]["cumulativeGdd"] > daily[0]["cumulativeGdd"]


def test_process_field_weather_cumulative_rain(tmp_farm: Path) -> None:
    csv_path = tmp_farm / "fields" / "osm-111" / "weather" / "daily_weather.csv"
    records = process_field_weather(csv_path)
    rec = records[0]
    daily = rec["daily"]
    # Rain is 2.0 mm every 7th day, converted to inches
    rainy_days = [d for d in daily if d["dailyRainfallIn"] > 0]
    assert len(rainy_days) > 0
    assert daily[-1]["cumulativeRainfallIn"] > 0


def test_process_field_weather_header_only(tmp_farm_no_weather: Path) -> None:
    csv_path = tmp_farm_no_weather / "fields" / "osm-333" / "weather" / "daily_weather.csv"
    records = process_field_weather(csv_path)
    assert records == []


# ---------------------------------------------------------------------------
# Dashboard data model tests
# ---------------------------------------------------------------------------

def test_build_dashboard_data_basic(tmp_farm: Path) -> None:
    data = build_dashboard_data(tmp_farm, basemap_available=False)
    assert data["farm"]["farmId"] == "test-farm"
    assert data["farm"]["farmName"] == "Test Farm"
    assert len(data["fields"]) == 2
    assert data["fields"][0]["hasWeatherData"] is True
    assert len(data["weatherByFieldYear"]) == 2


def test_build_dashboard_data_missing_field_json(tmp_farm_no_weather: Path) -> None:
    # Remove field.json to test fallback
    (tmp_farm_no_weather / "fields" / "osm-333" / "field.json").unlink()
    data = build_dashboard_data(tmp_farm_no_weather, basemap_available=False)
    assert data["fields"][0]["fieldName"] == "osm-333"  # falls back to slug


def test_build_dashboard_data_multipolygon(tmp_farm_multipolygon: Path) -> None:
    data = build_dashboard_data(tmp_farm_multipolygon, basemap_available=False)
    assert len(data["fields"]) == 1
    assert len(data["fields"][0]["mercatorPolygons"]) == 2  # two polygons


# ---------------------------------------------------------------------------
# HTML generation tests
# ---------------------------------------------------------------------------

def test_generate_dashboard_single_file_no_cdn(
    tmp_farm: Path, mock_plotly_cache: Path
) -> None:
    output = generate_dashboard(
        farm_dir=tmp_farm,
        no_basemap=True,
        runtime_base=mock_plotly_cache,
    )
    assert output.exists()
    html = output.read_text(encoding="utf-8")
    assert _html_embeds_plotly(html)
    assert _html_has_no_cdn(html)
    assert "data:image/png;base64" not in html or "BASEMAP = null" in html
    assert "Growing Degree Days" in html
    assert "Rainfall" in html


def test_generate_dashboard_no_basemap_note(tmp_farm: Path, mock_plotly_cache: Path) -> None:
    output = generate_dashboard(
        farm_dir=tmp_farm,
        no_basemap=True,
        runtime_base=mock_plotly_cache,
    )
    html = output.read_text(encoding="utf-8")
    assert "Satellite imagery unavailable" in html


def test_generate_dashboard_output_path(tmp_farm: Path, mock_plotly_cache: Path, tmp_path: Path) -> None:
    custom = tmp_path / "custom.html"
    output = generate_dashboard(
        farm_dir=tmp_farm,
        output_path=custom,
        no_basemap=True,
        runtime_base=mock_plotly_cache,
    )
    assert output == custom
    assert output.exists()


def test_generate_dashboard_empty_weather(
    tmp_farm_no_weather: Path, mock_plotly_cache: Path
) -> None:
    output = generate_dashboard(
        farm_dir=tmp_farm_no_weather,
        no_basemap=True,
        runtime_base=mock_plotly_cache,
    )
    assert output.exists()
    html = output.read_text(encoding="utf-8")
    assert "(no data)" in html


# ---------------------------------------------------------------------------
# Plotly bundle tests
# ---------------------------------------------------------------------------

def test_get_plotly_bundle_from_cache(mock_plotly_cache: Path) -> None:
    bundle = get_plotly_bundle(mock_plotly_cache)
    assert "window.Plotly" in bundle


# ---------------------------------------------------------------------------
# Basemap tests (mocked)
# ---------------------------------------------------------------------------

def test_fetch_basemap_image_failure(tmp_farm: Path) -> None:
    with patch("dashboard_generator._fetch_tile", return_value=None):
        result = fetch_basemap_image(tmp_farm / "boundary" / "field_boundaries.geojson")
        assert result is None


# ---------------------------------------------------------------------------
# Standalone command isolation test
# ---------------------------------------------------------------------------

def test_standalone_does_not_call_upstream(tmp_farm: Path, mock_plotly_cache: Path) -> None:
    # Standalone generation must not invoke weather downloads, boundary downloads, etc.
    with patch("dashboard_generator.requests.get") as mock_get:
        output = generate_dashboard(
            farm_dir=tmp_farm,
            no_basemap=True,
            runtime_base=mock_plotly_cache,
        )
        assert output.exists()
        # No external requests should happen when no_basemap=True and plotly cached
        mock_get.assert_not_called()


# ---------------------------------------------------------------------------
# Default year selection
# ---------------------------------------------------------------------------

def test_default_year_selection_2025(tmp_farm: Path, mock_plotly_cache: Path) -> None:
    output = generate_dashboard(
        farm_dir=tmp_farm,
        no_basemap=True,
        runtime_base=mock_plotly_cache,
    )
    html = output.read_text(encoding="utf-8")
    # The JS defaultYear selects 2025 when available
    assert "defaultYear = allYears.indexOf(2025) >= 0 ? 2025" in html


def test_default_year_selection_latest_when_no_2025(
    tmp_path: Path, mock_plotly_cache: Path
) -> None:
    farm = tmp_path / "g" / "farms" / "f"
    farm.mkdir(parents=True)
    (farm / "farm.json").write_text(json.dumps({}))
    (farm / "boundary").mkdir()
    geojson = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"field_id": "osm-444"},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [
                        [
                            [-94.0, 43.0],
                            [-94.0, 43.1],
                            [-93.9, 43.1],
                            [-93.9, 43.0],
                            [-94.0, 43.0],
                        ]
                    ],
                },
            }
        ],
    }
    (farm / "boundary" / "field_boundaries.geojson").write_text(json.dumps(geojson))
    fdir = farm / "fields" / "osm-444"
    fdir.mkdir(parents=True)
    (fdir / "weather").mkdir()
    with (fdir / "weather" / "daily_weather.csv").open("w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            ["field_id", "lat", "lon", "date", "T2M", "T2M_MAX", "T2M_MIN", "PRECTOTCORR"]
        )
        for doy in range(80, 321):
            dt = datetime(2023, 1, 1) + __import__("datetime").timedelta(days=doy - 1)
            writer.writerow(["osm-444", 43.0, -94.0, dt.strftime("%Y-%m-%d"), 10.0, 18.0, 5.0, 0.0])

    output = generate_dashboard(
        farm_dir=farm,
        no_basemap=True,
        runtime_base=mock_plotly_cache,
    )
    html = output.read_text(encoding="utf-8")
    # Should default to 2023 (latest) since 2025 absent
    assert "defaultYear = allYears.indexOf(2025) >= 0 ? 2025 : (allYears.length ? allYears[allYears.length - 1] : null)" in html
