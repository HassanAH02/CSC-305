#!/usr/bin/env python3
"""Evaluate the campus audit over N simulated days and write outputs/campus_evaluation.json.

Usage: python scripts/evaluate_campus.py [--days 30]
"""

import argparse
import datetime as dt
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

from occupancy.campus import WindowLibrary, audit_day, detection_accuracy, energy_impact, fill_demo_bookings, open_campus_db  # noqa: E402
from occupancy.config import load_config  # noqa: E402
from occupancy.data_pipeline import export_json, run_pipeline  # noqa: E402
from occupancy.logger import setup_logging  # noqa: E402
from occupancy.model import TrainedModel  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    args = ap.parse_args(argv)
    cfg = load_config()
    setup_logging(None, "WARNING")
    model = TrainedModel.load(cfg.path("paths.model_file"))
    lib = WindowLibrary.from_featured(run_pipeline(cfg.root / "data/raw/datatest2.txt", cfg)["features"], cfg.target)
    db = open_campus_db()
    accs, energy, tp, true, pred = [], [], 0, 0, 0
    for i in range(args.days):
        d = (dt.date(2030, 1, 1) + dt.timedelta(i)).isoformat()
        fill_demo_bookings(db, d, n=18)
        a = audit_day(db, d, model, lib, cfg)
        accs.append(detection_accuracy(a))
        energy.append(energy_impact(a, cfg))
        tg = a["booked"] & ~a["actual_used"].astype(bool)
        pg = a["status"] == "Ghost booking"
        tp += int((tg & pg).sum()); true += int(tg.sum()); pred += int(pg.sum())
    e = pd.DataFrame(energy)
    res = {
        "days": args.days,
        "room_slots": args.days * len(a),
        "slot_detection_accuracy": round(sum(accs) / len(accs), 4),
        "ghost_booking_recall": round(tp / true, 4) if true else None,
        "ghost_booking_precision": round(tp / pred, 4) if pred else None,
        "mean_per_day": e.mean().round(2).to_dict(),
        "total_wasted_kwh": float(e["wasted_kwh"].sum()),
    }
    export_json(res, cfg.path("paths.output_dir") / "campus_evaluation.json")
    print(res)


if __name__ == "__main__":
    main()
