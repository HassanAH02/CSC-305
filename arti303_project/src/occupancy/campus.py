"""Integration with the CSC 305 Smart University Resource Optimizer.

The booking system knows which rooms are *reserved*; the occupancy model knows
which rooms are *actually used*. Joining the two gives:

* ghost bookings   - booked but the room stayed empty (wasted capacity and energy)
* unbooked use     - room used without a reservation (possible policy issue)
* confirmed use    - booked and used
* idle             - neither booked nor used (candidate for powering down)

The campus has no real sensors, so :func:`simulate_sensor_feed` builds a feed
for each room and time slot from *real, held-out* readings of the UCI dataset
(two-hour windows taken from ``datatest2.txt``, which the model never saw in
training). The simulation is labelled as such in the app and the report.
"""

from __future__ import annotations

import hashlib
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from .config import Config
from .logger import get_logger
from .model import TrainedModel

log = get_logger("campus")

_SRC = Path(__file__).resolve().parents[1]
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from campus_core import TIME_SLOTS, ResourceDatabase  # noqa: E402

SLOT_MINUTES = 120
STATUS_ORDER = ["Confirmed use", "Ghost booking", "Unbooked use", "Idle"]


def open_campus_db(db_path: str | Path = ":memory:") -> ResourceDatabase:
    if db_path != ":memory:":
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    return ResourceDatabase(str(db_path))


@dataclass
class WindowLibrary:
    """Real two-hour sensor windows, split into mostly-occupied and empty ones."""

    occupied: List[pd.DataFrame]
    empty: List[pd.DataFrame]

    @classmethod
    def from_featured(cls, featured: pd.DataFrame, target: str = "Occupancy", size: int = SLOT_MINUTES) -> "WindowLibrary":
        occ, emp = [], []
        for start in range(0, len(featured) - size + 1, size // 2):
            win = featured.iloc[start : start + size]
            share = win[target].mean()
            if share >= 0.6:
                occ.append(win.reset_index(drop=True))
            elif share == 0:
                emp.append(win.reset_index(drop=True))
        if not occ or not emp:
            raise ValueError("Sensor data does not contain both occupied and empty two-hour windows.")
        log.info("Window library: %d occupied, %d empty windows", len(occ), len(emp))
        return cls(occ, emp)


def _rng(*parts: object) -> np.random.Generator:
    digest = hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()
    return np.random.default_rng(int(digest[:12], 16))


def get_bookings(db: ResourceDatabase, date: str) -> pd.DataFrame:
    rows = db.execute_readonly_sql(
        "SELECT b.booking_id, b.facility_id, f.room_code, b.time_slot, b.purpose, u.full_name AS booked_by "
        "FROM bookings b JOIN facilities f ON b.facility_id = f.facility_id "
        "JOIN users u ON b.user_id = u.user_id "
        f"WHERE b.status = 'Confirmed' AND b.booking_date = '{pd.Timestamp(date).date().isoformat()}'"
    )
    return pd.DataFrame(rows, columns=["booking_id", "facility_id", "room_code", "time_slot", "purpose", "booked_by"])


def simulate_sensor_feed(
    db: ResourceDatabase,
    date: str,
    library: WindowLibrary,
    no_show_rate: float = 0.25,
    walk_in_rate: float = 0.15,
) -> Dict[tuple, pd.DataFrame]:
    """Return {(room_code, time_slot): window} for every room and slot on ``date``.

    Reproducible: the same date, room and slot always get the same window.
    """
    rooms = db.execute_readonly_sql("SELECT room_code FROM facilities ORDER BY room_code")
    booked = {(r.room_code, r.time_slot) for r in get_bookings(db, date).itertuples()}
    feed = {}
    for room in rooms:
        code = room["room_code"]
        for slot in TIME_SLOTS:
            rng = _rng(date, code, slot)
            is_booked = (code, slot) in booked
            used = rng.random() >= no_show_rate if is_booked else rng.random() < walk_in_rate
            pool = library.occupied if used else library.empty
            feed[(code, slot)] = pool[int(rng.integers(len(pool)))]
    return feed


def classify_slot(booked: bool, used: bool) -> str:
    if booked and used:
        return "Confirmed use"
    if booked:
        return "Ghost booking"
    if used:
        return "Unbooked use"
    return "Idle"


def audit_day(
    db: ResourceDatabase,
    date: str,
    model: TrainedModel,
    library: WindowLibrary,
    cfg: Config,
    no_show_rate: float = 0.25,
    walk_in_rate: float = 0.15,
    target: str = "Occupancy",
) -> pd.DataFrame:
    """Run the occupancy model over every room/slot and compare it with bookings."""
    threshold = float(cfg.get("campus.occupied_share_threshold", 0.3))
    bookings = get_bookings(db, date)
    booked = {(r.room_code, r.time_slot): r for r in bookings.itertuples()}
    feed = simulate_sensor_feed(db, date, library, no_show_rate, walk_in_rate)

    rows = []
    for (code, slot), window in feed.items():
        prob = model.predict_proba(window)
        share = float((prob >= model.threshold).mean())
        used = share >= threshold
        b = booked.get((code, slot))
        rows.append(
            {
                "room_code": code,
                "time_slot": slot,
                "booked": b is not None,
                "booked_by": b.booked_by if b is not None else "",
                "purpose": b.purpose if b is not None else "",
                "predicted_occupied_share": round(share, 3),
                "mean_co2": round(float(window["CO2"].mean()), 1),
                "mean_light": round(float(window["Light"].mean()), 1),
                "predicted_used": used,
                "actual_used": bool(window[target].mean() >= threshold) if target in window else None,
                "status": classify_slot(b is not None, used),
            }
        )
    return pd.DataFrame(rows)


def energy_impact(audit: pd.DataFrame, cfg: Config) -> dict:
    """Estimate energy, cost and CO2 tied to ghost bookings and idle-but-powered rooms."""
    kw = float(cfg.get("campus.hvac_lighting_kw_per_room", 3.5))
    hours = float(cfg.get("campus.slot_hours", 2))
    price = float(cfg.get("campus.electricity_cost_sar_per_kwh", 0.18))
    co2 = float(cfg.get("campus.co2_kg_per_kwh", 0.57))
    ghost = int((audit["status"] == "Ghost booking").sum())
    kwh = ghost * kw * hours
    booked = int(audit["booked"].sum())
    return {
        "ghost_bookings": ghost,
        "booked_slots": booked,
        "no_show_rate": round(ghost / booked, 3) if booked else 0.0,
        "unbooked_use": int((audit["status"] == "Unbooked use").sum()),
        "wasted_kwh": round(kwh, 1),
        "wasted_cost_sar": round(kwh * price, 2),
        "wasted_co2_kg": round(kwh * co2, 1),
        "utilization_pct": round(100 * audit["predicted_used"].mean(), 1),
    }


def detection_accuracy(audit: pd.DataFrame) -> Optional[float]:
    """Share of room-slots where the model's used/not-used call matches the ground truth."""
    if audit["actual_used"].isna().any():
        return None
    return round(float((audit["predicted_used"] == audit["actual_used"]).mean()), 4)


def fill_demo_bookings(db: ResourceDatabase, date: str, n: int = 14, seed: int = 7) -> int:
    """Add random demo reservations so a chosen day has a realistic load. Returns bookings added."""
    rooms = db.execute_readonly_sql("SELECT facility_id FROM facilities")
    users = db.execute_readonly_sql("SELECT user_id FROM users")
    rng = _rng(date, seed)
    purposes = ["Lab session", "Project meeting", "Exam revision", "Model training", "Tutorial", "Club activity"]
    added = 0
    for _ in range(n * 3):
        if added >= n:
            break
        ok, _ = db.create_booking(
            int(rooms[int(rng.integers(len(rooms)))]["facility_id"]),
            int(users[int(rng.integers(len(users)))]["user_id"]),
            pd.Timestamp(date).date().isoformat(),
            TIME_SLOTS[int(rng.integers(len(TIME_SLOTS)))],
            purposes[int(rng.integers(len(purposes)))],
        )
        added += int(ok)
    return added
