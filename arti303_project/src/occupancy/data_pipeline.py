"""Data processing workflow for sensor time-series data.

Load -> Validate -> Clean -> Explore -> Transform -> Export -> Summary

The UCI Occupancy Detection data is tabular *time-series* data: each row is one
minute of readings from one office. Two adaptations follow from that:

* cleaning keeps the chronological order (no shuffling) and interpolates short
  gaps in time instead of dropping rows, and
* the transform step builds time-aware features (rolling means, rates of
  change, hour of day) in :mod:`occupancy.features`.
"""

from __future__ import annotations

import io
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Union

import numpy as np
import pandas as pd

from .config import Config
from .logger import get_logger

log = get_logger("pipeline")

SENSOR_COLUMNS = ["Temperature", "Humidity", "Light", "CO2", "HumidityRatio"]


class DataValidationError(ValueError):
    """Raised when input data cannot be used at all (wrong columns, empty, unreadable)."""


@dataclass
class ValidationReport:
    n_rows: int = 0
    n_columns: int = 0
    missing_columns: List[str] = field(default_factory=list)
    missing_values: Dict[str, int] = field(default_factory=dict)
    out_of_range: Dict[str, int] = field(default_factory=dict)
    duplicate_timestamps: int = 0
    unparseable_timestamps: int = 0
    non_numeric: Dict[str, int] = field(default_factory=dict)
    invalid_target_values: int = 0
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict:
        d = asdict(self)
        d["is_valid"] = self.is_valid
        return d


# --------------------------------------------------------------------------- LOAD
def load_data(source: Union[str, Path, io.IOBase, bytes], timestamp_col: str = "date") -> pd.DataFrame:
    """Load a CSV/TXT file (path, bytes or file-like object) into a DataFrame.

    The UCI files carry an unnamed row-number column, which is dropped.
    """
    try:
        if isinstance(source, bytes):
            source = io.BytesIO(source)
        df = pd.read_csv(source)
    except FileNotFoundError:
        raise
    except Exception as exc:  # pandas raises many parser error types
        raise DataValidationError(f"Could not read file as CSV: {exc}") from exc

    if df.empty:
        raise DataValidationError("The file contains no rows.")

    unnamed = [c for c in df.columns if str(c).startswith("Unnamed") or str(c).strip() == ""]
    df = df.drop(columns=unnamed)
    df.columns = [str(c).strip() for c in df.columns]
    log.info("Loaded %d rows x %d columns", len(df), df.shape[1])
    return df


def load_many(paths: Iterable[Union[str, Path]], timestamp_col: str = "date") -> pd.DataFrame:
    frames = []
    for p in paths:
        frame = load_data(p, timestamp_col)
        frame["source_file"] = Path(p).name
        frames.append(frame)
    return pd.concat(frames, ignore_index=True)


# ----------------------------------------------------------------------- VALIDATE
def validate_data(
    df: pd.DataFrame,
    valid_ranges: Dict[str, tuple],
    timestamp_col: str = "date",
    target_col: Optional[str] = "Occupancy",
    require_target: bool = False,
) -> ValidationReport:
    """Check schema, types, ranges, timestamps and labels. Never mutates ``df``."""
    rep = ValidationReport(n_rows=len(df), n_columns=df.shape[1])

    required = [timestamp_col] + SENSOR_COLUMNS
    if require_target and target_col:
        required.append(target_col)
    rep.missing_columns = [c for c in required if c not in df.columns]
    if rep.missing_columns:
        rep.errors.append(f"Missing required columns: {', '.join(rep.missing_columns)}")
        return rep
    if len(df) == 0:
        rep.errors.append("No rows to process.")
        return rep

    for col in SENSOR_COLUMNS:
        numeric = pd.to_numeric(df[col], errors="coerce")
        bad = int(numeric.isna().sum() - df[col].isna().sum())
        if bad:
            rep.non_numeric[col] = bad
        rep.missing_values[col] = int(df[col].isna().sum())
        lo, hi = valid_ranges.get(col, (-np.inf, np.inf))
        rep.out_of_range[col] = int(((numeric < lo) | (numeric > hi)).sum())

    ts = pd.to_datetime(df[timestamp_col], errors="coerce")
    rep.unparseable_timestamps = int(ts.isna().sum())
    rep.duplicate_timestamps = int(ts.dropna().duplicated().sum())

    if target_col and target_col in df.columns:
        rep.invalid_target_values = int((~df[target_col].isin([0, 1])).sum())

    usable = len(df) - rep.unparseable_timestamps
    if usable <= 0:
        rep.errors.append("No row has a readable timestamp.")
    total_bad = sum(rep.non_numeric.values()) + sum(rep.out_of_range.values())
    if usable and total_bad > 0.5 * usable * len(SENSOR_COLUMNS):
        rep.errors.append("More than half of the sensor values are non-numeric or out of range.")

    if sum(rep.missing_values.values()):
        rep.warnings.append(f"{sum(rep.missing_values.values())} missing sensor values will be interpolated.")
    if total_bad:
        rep.warnings.append(f"{total_bad} non-numeric or out-of-range values will be treated as missing.")
    if rep.duplicate_timestamps:
        rep.warnings.append(f"{rep.duplicate_timestamps} duplicate timestamps will be removed.")
    if rep.unparseable_timestamps:
        rep.warnings.append(f"{rep.unparseable_timestamps} rows with unreadable timestamps will be dropped.")
    if rep.invalid_target_values:
        rep.warnings.append(f"{rep.invalid_target_values} rows with a label other than 0/1 will be dropped.")

    log.info("Validation: valid=%s errors=%d warnings=%d", rep.is_valid, len(rep.errors), len(rep.warnings))
    return rep


# -------------------------------------------------------------------------- CLEAN
def clean_data(
    df: pd.DataFrame,
    valid_ranges: Dict[str, tuple],
    timestamp_col: str = "date",
    target_col: Optional[str] = "Occupancy",
    max_gap: int = 5,
) -> pd.DataFrame:
    """Return a cleaned copy: typed, sorted, de-duplicated, range-checked, gap-filled."""
    out = df.copy()
    out[timestamp_col] = pd.to_datetime(out[timestamp_col], errors="coerce")
    out = out.dropna(subset=[timestamp_col])

    for col in SENSOR_COLUMNS:
        out[col] = pd.to_numeric(out[col], errors="coerce")
        lo, hi = valid_ranges.get(col, (-np.inf, np.inf))
        out.loc[(out[col] < lo) | (out[col] > hi), col] = np.nan

    if target_col and target_col in out.columns:
        out = out[out[target_col].isin([0, 1])].copy()
        out[target_col] = out[target_col].astype(int)

    out = out.sort_values(timestamp_col).drop_duplicates(subset=[timestamp_col], keep="first")
    # time-aware gap filling: interpolate short gaps, then drop what is still missing
    out[SENSOR_COLUMNS] = out[SENSOR_COLUMNS].interpolate(limit=max_gap, limit_direction="both")
    before = len(out)
    out = out.dropna(subset=SENSOR_COLUMNS).reset_index(drop=True)
    log.info("Cleaning kept %d rows (%d dropped after interpolation)", len(out), before - len(out))
    return out


# ------------------------------------------------------------------------ EXPLORE
def explore_data(df: pd.DataFrame, target_col: str = "Occupancy", timestamp_col: str = "date") -> dict:
    """Descriptive statistics used in the app and the report."""
    info: dict = {
        "n_rows": int(len(df)),
        "start": str(df[timestamp_col].min()) if len(df) else None,
        "end": str(df[timestamp_col].max()) if len(df) else None,
        "describe": df[SENSOR_COLUMNS].describe().round(3).to_dict(),
        "correlation": df[SENSOR_COLUMNS + ([target_col] if target_col in df else [])].corr().round(3).to_dict(),
    }
    if target_col in df.columns:
        counts = df[target_col].value_counts().to_dict()
        info["class_counts"] = {int(k): int(v) for k, v in counts.items()}
        info["occupied_share"] = round(float(df[target_col].mean()), 4)
        info["mean_by_class"] = df.groupby(target_col)[SENSOR_COLUMNS].mean().round(2).to_dict()
    return info


# ---------------------------------------------------------------------- TRANSFORM
def transform_data(df: pd.DataFrame, cfg: Config) -> pd.DataFrame:
    from .features import build_features

    return build_features(
        df,
        timestamp_col=cfg.get("data.timestamp_column", "date"),
        window=int(cfg.get("features.rolling_window_minutes", 5)),
        add_time=bool(cfg.get("features.add_time_features", True)),
        add_rates=bool(cfg.get("features.add_rate_features", True)),
    )


# ------------------------------------------------------------------------- EXPORT
def export_data(df: pd.DataFrame, path: Union[str, Path]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False)
    log.info("Exported %d rows to %s", len(df), path)
    return path


def export_json(obj: dict, path: Union[str, Path]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=2, default=str)
    return path


# ------------------------------------------------------------------------ SUMMARY
def summarize(raw: pd.DataFrame, clean: pd.DataFrame, report: ValidationReport, exploration: dict) -> dict:
    return {
        "rows_loaded": int(len(raw)),
        "rows_after_cleaning": int(len(clean)),
        "rows_removed": int(len(raw) - len(clean)),
        "validation": report.to_dict(),
        "time_span": [exploration.get("start"), exploration.get("end")],
        "class_counts": exploration.get("class_counts"),
        "occupied_share": exploration.get("occupied_share"),
    }


def run_pipeline(source, cfg: Config, require_target: bool = True) -> dict:
    """Run the full workflow on one source and return every intermediate result."""
    ts_col = cfg.get("data.timestamp_column", "date")
    raw = load_data(source, ts_col)
    report = validate_data(raw, cfg.valid_ranges, ts_col, cfg.target, require_target=require_target)
    if not report.is_valid:
        raise DataValidationError("; ".join(report.errors))
    clean = clean_data(raw, cfg.valid_ranges, ts_col, cfg.target)
    if clean.empty:
        raise DataValidationError("No usable rows remain after cleaning.")
    exploration = explore_data(clean, cfg.target, ts_col)
    features = transform_data(clean, cfg)
    summary = summarize(raw, clean, report, exploration)
    return {
        "raw": raw,
        "report": report,
        "clean": clean,
        "exploration": exploration,
        "features": features,
        "summary": summary,
    }
