"""Tests for Load -> Validate -> Clean -> Explore -> Transform -> Export."""

import json

import numpy as np
import pandas as pd
import pytest

from occupancy.config import ConfigError, load_config
from occupancy.data_pipeline import (
    DataValidationError,
    clean_data,
    explore_data,
    export_data,
    export_json,
    load_data,
    run_pipeline,
    validate_data,
)
from occupancy.features import build_features, feature_columns


def test_config_loads_and_resolves_paths(cfg, root):
    assert cfg.target == "Occupancy"
    assert cfg.path("data.train_file") == root / "data/raw/datatraining.txt"
    assert cfg.valid_ranges["CO2"] == (300.0, 5000.0)


def test_bad_config_raises(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("data: {}\n")
    with pytest.raises(ConfigError):
        load_config(p)


def test_load_drops_row_number_column(root):
    df = load_data(root / "data/raw/datatest.txt")
    assert list(df.columns) == ["date", "Temperature", "Humidity", "Light", "CO2", "HumidityRatio", "Occupancy"]
    assert len(df) == 2665


def test_load_rejects_empty_and_garbage():
    with pytest.raises(DataValidationError):
        load_data(b"date,Temperature\n")
    with pytest.raises(DataValidationError):
        load_data(b"\x00\x01\x02")


def test_validation_rejects_missing_columns(cfg, root):
    df = load_data(root / "data/sample/invalid_sample.csv")
    rep = validate_data(df, cfg.valid_ranges)
    assert not rep.is_valid
    assert "Temperature" in rep.missing_columns


def test_validation_reports_dirty_values(cfg, root):
    df = load_data(root / "data/sample/dirty_sample.csv")
    rep = validate_data(df, cfg.valid_ranges)
    assert rep.is_valid  # recoverable problems are warnings, not errors
    assert rep.missing_values["CO2"] == 1
    assert rep.out_of_range["Temperature"] == 1
    assert rep.out_of_range["Humidity"] == 1
    assert rep.non_numeric["Light"] == 1
    assert rep.unparseable_timestamps == 1
    assert rep.duplicate_timestamps == 1
    assert rep.warnings


def test_clean_fixes_dirty_file(cfg, root):
    raw = load_data(root / "data/sample/dirty_sample.csv")
    clean = clean_data(raw, cfg.valid_ranges)
    assert clean[["Temperature", "Humidity", "Light", "CO2"]].notna().all().all()
    assert clean["date"].is_monotonic_increasing
    assert clean["date"].is_unique
    assert clean["Temperature"].between(10, 40).all()
    assert len(clean) == 300  # 302 rows - 1 duplicate - 1 bad timestamp


def test_explore_contains_class_counts(cfg, root):
    clean = clean_data(load_data(root / "data/raw/datatest.txt"), cfg.valid_ranges)
    info = explore_data(clean)
    assert info["class_counts"] == {0: 1693, 1: 972}
    assert 0 < info["occupied_share"] < 1


def test_features_are_backward_looking():
    df = pd.DataFrame({
        "date": pd.date_range("2015-02-10 08:00", periods=6, freq="min"),
        "Temperature": [20.0] * 6, "Humidity": [25.0] * 6,
        "Light": [0, 0, 0, 0, 0, 500.0], "CO2": [400, 400, 400, 400, 400, 900.0],
        "HumidityRatio": [0.004] * 6,
    })
    out = build_features(df, window=3)
    # the jump at the last minute must not leak into earlier rows
    assert (out["Light_roll_mean"].iloc[:5] == 0).all()
    assert out["CO2_diff"].iloc[-1] == 500
    assert set(feature_columns(out)) >= {"Light", "CO2_slope", "hour_sin", "is_weekend"}
    assert out["is_weekend"].eq(0).all()


def test_run_pipeline_end_to_end_and_export(cfg, root, tmp_path):
    res = run_pipeline(root / "data/sample/sample_sensor_readings.csv", cfg)
    assert res["summary"]["rows_after_cleaning"] == 720
    p = export_data(res["features"], tmp_path / "out.csv")
    assert pd.read_csv(p).shape == res["features"].shape
    j = export_json(res["summary"], tmp_path / "s.json")
    assert json.loads(j.read_text())["rows_loaded"] == 720


def test_run_pipeline_rejects_invalid_file(cfg, root):
    with pytest.raises(DataValidationError):
        run_pipeline(root / "data/sample/invalid_sample.csv", cfg)
