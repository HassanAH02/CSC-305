#!/usr/bin/env python3
"""End-to-end, reproducible run: data workflow -> model training -> evaluation -> exports.

Usage:
    python scripts/run_pipeline.py [--config config.yaml]

Writes to outputs/: cleaned data, pipeline summary, metrics.json,
model comparison CSV, error analysis CSV, the trained model and all figures.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

from occupancy import visualize as viz  # noqa: E402
from occupancy.config import load_config  # noqa: E402
from occupancy.data_pipeline import export_data, export_json, run_pipeline  # noqa: E402
from occupancy.features import feature_columns  # noqa: E402
from occupancy.logger import get_logger, setup_logging  # noqa: E402
from occupancy.model import error_analysis, train_and_select  # noqa: E402

TEST_NAMES = {"datatest.txt": "test_door_closed", "datatest2.txt": "test_door_open"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", default=None)
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    setup_logging(cfg.path("paths.log_file"), cfg.get("logging.level", "INFO"))
    log = get_logger("run")
    t0 = time.time()
    fig_dir = cfg.path("paths.figures_dir")

    # ---- data workflow on the training period
    train = run_pipeline(cfg.path("data.train_file"), cfg)
    export_data(train["clean"], cfg.path("paths.clean_data_file"))
    export_json(
        {"summary": train["summary"], "exploration": train["exploration"]},
        cfg.path("paths.summary_file"),
    )
    tests = {}
    for f in cfg.get("data.test_files"):
        res = run_pipeline(cfg.root / f, cfg)
        tests[TEST_NAMES.get(Path(f).name, Path(f).stem)] = res["features"]

    clean = train["clean"]
    viz.plot_class_balance(clean, save_to=fig_dir / "class_balance.png")
    viz.plot_distributions(clean, save_to=fig_dir / "distributions.png")
    viz.plot_correlation(clean, save_to=fig_dir / "correlation.png")
    viz.plot_timeseries(clean, save_to=fig_dir / "timeseries_train.png", title="Training period (Feb 4-10, 2015)")
    viz.plot_hourly_profile(clean, save_to=fig_dir / "hourly_profile.png")

    # ---- AI: compare models, pick the best, evaluate on held-out periods
    model, table = train_and_select(train["features"], tests, cfg)
    model.save(cfg.path("paths.model_file"))
    table.to_csv(cfg.path("paths.output_dir") / "model_comparison.csv", index=False)

    # ---- ablation: what if the light sensor is unavailable (e.g., night, blinds)?
    no_light = [c for c in feature_columns(train["features"]) if not c.startswith("Light")]
    model_nl, table_nl = train_and_select(train["features"], tests, cfg, candidates=[model.name], features=no_light)
    table_nl["model"] = table_nl["model"] + " (no light sensor)"
    table_nl.to_csv(cfg.path("paths.output_dir") / "ablation_no_light.csv", index=False)

    for name in tests:
        viz.plot_model_comparison(table, name, save_to=fig_dir / f"model_comparison_{name}.png")
        viz.plot_confusion(model.test_results[name]["confusion_matrix"], f"{model.label}: {name}",
                           save_to=fig_dir / f"confusion_{name}.png")
    viz.plot_roc(model.test_results, save_to=fig_dir / "roc.png")
    viz.plot_importance(model.feature_importance(), save_to=fig_dir / "feature_importance.png")
    t2 = tests["test_door_open"]
    viz.plot_timeseries(t2.iloc[:2880], pred=model.predict(t2.iloc[:2880]),
                        save_to=fig_dir / "prediction_timeline.png", title="Held-out period: actual vs. predicted")

    errors = pd.concat(
        [error_analysis(model, df, cfg.target).assign(test_set=n) for n, df in tests.items()], ignore_index=True
    )
    errors.to_csv(cfg.path("paths.output_dir") / "error_analysis.csv", index=False)

    metrics = {
        "selected_model": model.label,
        "features": model.features,
        "cv": model.cv_results,
        "test": {k: {kk: vv for kk, vv in v.items() if kk != "roc"} for k, v in model.test_results.items()},
        "comparison": table.to_dict(orient="records"),
        "ablation_no_light": table_nl.to_dict(orient="records"),
        "feature_importance": model.feature_importance().head(10).to_dict(orient="records"),
        "runtime_seconds": round(time.time() - t0, 1),
    }
    export_json(metrics, cfg.path("paths.metrics_file"))
    log.info("Done in %.1fs. Selected %s", time.time() - t0, model.label)
    print(table.to_string(index=False))
    print(table_nl.to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
