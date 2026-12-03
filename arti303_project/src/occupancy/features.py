"""Feature engineering for minute-level indoor sensor readings."""

from __future__ import annotations

from typing import List

import numpy as np
import pandas as pd

from .data_pipeline import SENSOR_COLUMNS


def build_features(
    df: pd.DataFrame,
    timestamp_col: str = "date",
    window: int = 5,
    add_time: bool = True,
    add_rates: bool = True,
) -> pd.DataFrame:
    """Add rolling, rate-of-change and calendar features.

    All rolling windows look *backwards only*, so a prediction for minute t uses
    readings up to t and never peeks at the future.
    """
    out = df.sort_values(timestamp_col).reset_index(drop=True).copy()
    ts = pd.to_datetime(out[timestamp_col])
    if add_rates:
        for col in ("CO2", "Light", "Temperature", "Humidity"):
            out[f"{col}_roll_mean"] = out[col].rolling(window, min_periods=1).mean()
            out[f"{col}_diff"] = out[col].diff().fillna(0.0)
        out["CO2_slope"] = out["CO2"].diff(window).fillna(0.0) / float(window)
    if add_time:
        hour = ts.dt.hour + ts.dt.minute / 60.0
        out["hour_sin"] = np.sin(2 * np.pi * hour / 24.0)
        out["hour_cos"] = np.cos(2 * np.pi * hour / 24.0)
        out["is_weekend"] = (ts.dt.dayofweek >= 5).astype(int)
    return out


def feature_columns(df: pd.DataFrame) -> List[str]:
    """Columns used as model inputs (sensor + engineered, never target/timestamp)."""
    extra = [c for c in df.columns if c.endswith(("_roll_mean", "_diff", "_slope")) or c in ("hour_sin", "hour_cos", "is_weekend")]
    return SENSOR_COLUMNS + extra
