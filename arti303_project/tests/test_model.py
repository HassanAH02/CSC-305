"""Model training, evaluation and inference tests (fast: trained on a subset)."""

import numpy as np
import pytest

from occupancy.data_pipeline import run_pipeline
from occupancy.model import (
    TrainedModel,
    compute_metrics,
    error_analysis,
    make_model,
    train_and_select,
)


@pytest.fixture(scope="module")
def data(cfg, root):
    train = run_pipeline(root / "data/raw/datatraining.txt", cfg)["features"]
    test = run_pipeline(root / "data/raw/datatest.txt", cfg)["features"]
    return train, test


@pytest.fixture(scope="module")
def trained(cfg, data):
    train, test = data
    return train_and_select(train, {"t": test}, cfg, candidates=["baseline", "logistic_regression", "random_forest"])


def test_compute_metrics_perfect():
    m = compute_metrics([0, 1, 1, 0], [0, 1, 1, 0], [0.1, 0.9, 0.8, 0.2])
    assert m == {"accuracy": 1.0, "precision": 1.0, "recall": 1.0, "f1": 1.0, "roc_auc": 1.0}


def test_unknown_model_name(cfg):
    with pytest.raises(ValueError):
        make_model("svm_quantum", cfg)


def test_selected_model_beats_baseline(trained):
    model, table = trained
    assert model.name != "baseline"
    base = table.set_index("key").loc["baseline", "t_f1"]
    assert model.test_results["t"]["metrics"]["f1"] > base + 0.8
    assert model.test_results["t"]["metrics"]["accuracy"] > 0.93


def test_predictions_have_correct_shape_and_range(trained, data):
    model, _ = trained
    prob = model.predict_proba(data[1])
    assert prob.shape == (len(data[1]),)
    assert np.all((prob >= 0) & (prob <= 1))
    assert set(np.unique(model.predict(data[1]))) <= {0, 1}


def test_missing_feature_raises(trained, data):
    model, _ = trained
    with pytest.raises(ValueError):
        model.predict_proba(data[1].drop(columns=["CO2"]))


def test_obvious_cases(trained, cfg):
    """Bright, high-CO2 office hours -> occupied; dark night with fresh air -> empty."""
    import pandas as pd

    model, _ = trained
    rows = pd.DataFrame([
        {"date": "2015-02-10 11:00:00", "Temperature": 22.5, "Humidity": 27, "Light": 500, "CO2": 1000, "HumidityRatio": 0.0045},
        {"date": "2015-02-10 03:00:00", "Temperature": 20.2, "Humidity": 24, "Light": 0, "CO2": 440, "HumidityRatio": 0.0035},
    ])
    feats = run_pipeline(rows.to_csv(index=False).encode(), cfg, require_target=False)["features"].sort_values("date")
    pred = model.predict(feats)
    assert list(pred) == [0, 1]  # sorted by time: night first, then office hours


def test_save_and_load_roundtrip(trained, data, tmp_path):
    model, _ = trained
    p = model.save(tmp_path / "m.joblib")
    again = TrainedModel.load(p)
    assert np.allclose(again.predict_proba(data[1]), model.predict_proba(data[1]))


def test_error_analysis_lists_only_mistakes(trained, data, cfg):
    model, _ = trained
    err = error_analysis(model, data[1], cfg.target)
    assert (err["actual"] != err["predicted"]).all()
