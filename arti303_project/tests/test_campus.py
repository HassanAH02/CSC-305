"""Integration with the CSC 305 booking database."""

import pytest

from occupancy.campus import (
    WindowLibrary,
    audit_day,
    classify_slot,
    detection_accuracy,
    energy_impact,
    fill_demo_bookings,
    get_bookings,
    open_campus_db,
    simulate_sensor_feed,
)
from occupancy.data_pipeline import run_pipeline
from occupancy.model import train_and_select

DAY = "2030-01-15"


@pytest.fixture(scope="module")
def setup(cfg, root):
    train = run_pipeline(root / "data/raw/datatraining.txt", cfg)["features"]
    held = run_pipeline(root / "data/raw/datatest2.txt", cfg)["features"]
    model, _ = train_and_select(train, {}, cfg, candidates=["logistic_regression"])
    lib = WindowLibrary.from_featured(held, cfg.target)
    db = open_campus_db()
    fill_demo_bookings(db, DAY, n=15)
    return model, lib, db


def test_classify_slot():
    assert classify_slot(True, True) == "Confirmed use"
    assert classify_slot(True, False) == "Ghost booking"
    assert classify_slot(False, True) == "Unbooked use"
    assert classify_slot(False, False) == "Idle"


def test_demo_bookings_respect_double_booking_rule(setup):
    _, _, db = setup
    b = get_bookings(db, DAY)
    assert len(b) == 15
    assert not b.duplicated(["room_code", "time_slot"]).any()


def test_feed_is_reproducible(setup):
    _, lib, db = setup
    a = simulate_sensor_feed(db, DAY, lib)
    b = simulate_sensor_feed(db, DAY, lib)
    assert len(a) == 8 * 5
    assert all(a[k] is b[k] for k in a)


def test_audit_and_energy(setup, cfg):
    model, lib, db = setup
    audit = audit_day(db, DAY, model, lib, cfg, no_show_rate=0.5)
    assert len(audit) == 40
    assert audit["booked"].sum() == 15
    assert detection_accuracy(audit) >= 0.9
    e = energy_impact(audit, cfg)
    assert e["wasted_kwh"] == e["ghost_bookings"] * 3.5 * 2
    assert 0 <= e["no_show_rate"] <= 1


def test_no_show_extremes(setup, cfg):
    model, lib, db = setup
    none = audit_day(db, DAY, model, lib, cfg, no_show_rate=0.0, walk_in_rate=0.0)
    assert (none["actual_used"] == none["booked"]).all()
    allgone = audit_day(db, DAY, model, lib, cfg, no_show_rate=1.0, walk_in_rate=0.0)
    assert not allgone["actual_used"].any()


def test_csc_nl2sql_guardrail_still_works(setup):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from campus_core import NL2SQLEngine

    _, _, db = setup
    with pytest.raises(PermissionError):
        NL2SQLEngine(db).query("DROP TABLE bookings")
