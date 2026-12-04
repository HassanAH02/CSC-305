"""Occupancy classification: model comparison, evaluation, persistence, inference.

Task: binary classification, ``Occupancy`` (1 = room occupied) from indoor
sensor readings. Three scikit-learn models are compared with time-ordered
cross-validation on the training period, the best is refit on all training
data and then scored on the two held-out periods published with the dataset.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Union

import joblib
import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
    roc_curve,
)
from sklearn.model_selection import TimeSeriesSplit
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from .config import Config
from .features import feature_columns
from .logger import get_logger

log = get_logger("model")

MODEL_LABELS = {
    "baseline": "Majority-class baseline",
    "logistic_regression": "Logistic Regression",
    "random_forest": "Random Forest",
    "gradient_boosting": "Gradient Boosting",
}


class ModelNotTrainedError(RuntimeError):
    pass


def make_model(name: str, cfg: Config) -> Pipeline:
    seed = cfg.seed
    if name == "baseline":
        est = DummyClassifier(strategy="most_frequent")
    elif name == "logistic_regression":
        est = LogisticRegression(max_iter=2000, class_weight="balanced", random_state=seed)
    elif name == "random_forest":
        est = RandomForestClassifier(
            n_estimators=int(cfg.get("model.random_forest.n_estimators", 200)),
            max_depth=cfg.get("model.random_forest.max_depth", 12),
            class_weight="balanced",
            n_jobs=-1,
            random_state=seed,
        )
    elif name == "gradient_boosting":
        est = GradientBoostingClassifier(
            n_estimators=int(cfg.get("model.gradient_boosting.n_estimators", 150)),
            learning_rate=float(cfg.get("model.gradient_boosting.learning_rate", 0.1)),
            max_depth=int(cfg.get("model.gradient_boosting.max_depth", 3)),
            random_state=seed,
        )
    else:
        raise ValueError(f"Unknown model name: {name}")
    return Pipeline([("scale", StandardScaler()), ("clf", est)])


def compute_metrics(y_true, y_pred, y_prob=None) -> Dict[str, float]:
    m = {
        "accuracy": accuracy_score(y_true, y_pred),
        "precision": precision_score(y_true, y_pred, zero_division=0),
        "recall": recall_score(y_true, y_pred, zero_division=0),
        "f1": f1_score(y_true, y_pred, zero_division=0),
    }
    if y_prob is not None and len(np.unique(y_true)) == 2:
        m["roc_auc"] = roc_auc_score(y_true, y_prob)
    return {k: round(float(v), 4) for k, v in m.items()}


@dataclass
class TrainedModel:
    name: str
    pipeline: Pipeline
    features: List[str]
    threshold: float = 0.5
    cv_results: Dict[str, Dict[str, float]] = field(default_factory=dict)
    test_results: Dict[str, dict] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return MODEL_LABELS.get(self.name, self.name)

    def predict_proba(self, X: pd.DataFrame) -> np.ndarray:
        missing = [c for c in self.features if c not in X.columns]
        if missing:
            raise ValueError(f"Input is missing model features: {missing}")
        return self.pipeline.predict_proba(X[self.features])[:, 1]

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        return (self.predict_proba(X) >= self.threshold).astype(int)

    def feature_importance(self) -> pd.DataFrame:
        clf = self.pipeline.named_steps["clf"]
        if hasattr(clf, "feature_importances_"):
            vals = clf.feature_importances_
        elif hasattr(clf, "coef_"):
            vals = np.abs(clf.coef_[0])
        else:
            vals = np.zeros(len(self.features))
        return (
            pd.DataFrame({"feature": self.features, "importance": vals})
            .sort_values("importance", ascending=False)
            .reset_index(drop=True)
        )

    def save(self, path: Union[str, Path]) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(self, path)
        log.info("Saved model to %s", path)
        return path

    @staticmethod
    def load(path: Union[str, Path]) -> "TrainedModel":
        path = Path(path)
        if not path.exists():
            raise ModelNotTrainedError(f"No trained model at {path}. Run scripts/run_pipeline.py first.")
        return joblib.load(path)


def cross_validate(name: str, X: pd.DataFrame, y: pd.Series, cfg: Config) -> Dict[str, float]:
    """Time-ordered CV: each fold trains on the past and validates on the following block.

    Out-of-fold predictions are pooled before scoring, because single folds can
    fall on a weekend with no occupied minutes, where precision/recall are undefined.
    """
    tss = TimeSeriesSplit(n_splits=int(cfg.get("model.cv_folds", 5)))
    y_all, p_all, fold_f1 = [], [], []
    for train_idx, val_idx in tss.split(X):
        y_tr = y.iloc[train_idx]
        if y_tr.nunique() < 2:
            continue
        model = make_model(name, cfg).fit(X.iloc[train_idx], y_tr)
        prob = model.predict_proba(X.iloc[val_idx])[:, 1]
        y_all.append(y.iloc[val_idx].values)
        p_all.append(prob)
        if y.iloc[val_idx].nunique() == 2:
            fold_f1.append(f1_score(y.iloc[val_idx], (prob >= 0.5).astype(int)))
    yt, pt = np.concatenate(y_all), np.concatenate(p_all)
    res = compute_metrics(yt, (pt >= 0.5).astype(int), pt)
    res["f1_fold_std"] = round(float(np.std(fold_f1)), 4) if fold_f1 else 0.0
    return res


def evaluate(model: TrainedModel, df: pd.DataFrame, target: str) -> dict:
    prob = model.predict_proba(df)
    pred = (prob >= model.threshold).astype(int)
    y = df[target].values
    fpr, tpr, _ = roc_curve(y, prob) if len(np.unique(y)) == 2 else ([], [], [])
    return {
        "metrics": compute_metrics(y, pred, prob),
        "confusion_matrix": confusion_matrix(y, pred, labels=[0, 1]).tolist(),
        "roc": {"fpr": list(map(float, fpr))[::5], "tpr": list(map(float, tpr))[::5]},
        "n": int(len(y)),
    }


def train_and_select(
    train_df: pd.DataFrame,
    test_sets: Dict[str, pd.DataFrame],
    cfg: Config,
    candidates: Optional[List[str]] = None,
    features: Optional[List[str]] = None,
) -> tuple[TrainedModel, pd.DataFrame]:
    """Compare candidates with CV, refit the best and evaluate it on every test set.

    Returns the selected model and a comparison table (one row per candidate).
    """
    target = cfg.target
    feats = features or feature_columns(train_df)
    X, y = train_df[feats], train_df[target]
    candidates = candidates or ["baseline"] + list(cfg.get("model.candidates", []))
    metric = cfg.get("model.selection_metric", "f1")

    rows = []
    fitted: Dict[str, TrainedModel] = {}
    for name in candidates:
        log.info("Cross-validating %s", name)
        cv = cross_validate(name, X, y, cfg)
        tm = TrainedModel(name, make_model(name, cfg).fit(X, y), feats, float(cfg.get("model.decision_threshold", 0.5)))
        tm.cv_results = cv
        for test_name, tdf in test_sets.items():
            tm.test_results[test_name] = evaluate(tm, tdf, target)
        fitted[name] = tm
        row = {"model": MODEL_LABELS.get(name, name), "key": name}
        row.update({f"cv_{k}": v for k, v in cv.items() if not k.endswith("_std")})
        for test_name, res in tm.test_results.items():
            row.update({f"{test_name}_{k}": v for k, v in res["metrics"].items()})
        rows.append(row)

    table = pd.DataFrame(rows)
    eligible = table[table["key"] != "baseline"]
    best_key = eligible.sort_values(f"cv_{metric}", ascending=False)["key"].iloc[0]
    log.info("Selected model: %s", best_key)
    return fitted[best_key], table


def error_analysis(model: TrainedModel, df: pd.DataFrame, target: str, timestamp_col: str = "date", top: int = 10) -> pd.DataFrame:
    """Return the most confident mistakes, which the report discusses."""
    prob = model.predict_proba(df)
    pred = (prob >= model.threshold).astype(int)
    out = df[[timestamp_col] + [c for c in ("Temperature", "Light", "CO2", "Humidity") if c in df]].copy()
    out["actual"] = df[target].values
    out["predicted"] = pred
    out["probability"] = prob.round(3)
    wrong = out[out["actual"] != out["predicted"]].copy()
    wrong["confidence"] = (wrong["probability"] - 0.5).abs()
    return wrong.sort_values("confidence", ascending=False).head(top).drop(columns="confidence")
