"""Figures for the app and the report. Each function returns a matplotlib Figure."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, Optional

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import seaborn as sns  # noqa: E402

from .data_pipeline import SENSOR_COLUMNS  # noqa: E402

PALETTE = {"occ": "#2563eb", "free": "#94a3b8", "accent": "#f59e0b", "bad": "#dc2626", "ok": "#16a34a"}
STATUS_COLORS = {"Confirmed use": "#16a34a", "Ghost booking": "#dc2626", "Unbooked use": "#f59e0b", "Idle": "#cbd5e1"}

sns.set_theme(style="whitegrid", context="notebook")


def _finish(fig, save_to: Optional[Path]):
    fig.tight_layout()
    if save_to:
        Path(save_to).parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(save_to, dpi=150, bbox_inches="tight")
    return fig


def plot_class_balance(df: pd.DataFrame, target="Occupancy", save_to=None):
    fig, ax = plt.subplots(figsize=(5, 3.4))
    counts = df[target].map({0: "Empty", 1: "Occupied"}).value_counts().reindex(["Empty", "Occupied"])
    ax.bar(counts.index, counts.values, color=[PALETTE["free"], PALETTE["occ"]])
    for i, v in enumerate(counts.values):
        ax.text(i, v, f"{v:,}\n({v / counts.sum():.0%})", ha="center", va="bottom", fontsize=9)
    ax.set_ylabel("Minutes")
    ax.set_title("Class balance")
    ax.set_ylim(0, counts.max() * 1.25)
    return _finish(fig, save_to)


def plot_distributions(df: pd.DataFrame, target="Occupancy", save_to=None):
    fig, axes = plt.subplots(1, 4, figsize=(13, 3.2))
    for ax, col in zip(axes, ["Temperature", "Humidity", "Light", "CO2"]):
        for label, color, name in [(0, PALETTE["free"], "Empty"), (1, PALETTE["occ"], "Occupied")]:
            sns.kdeplot(df.loc[df[target] == label, col], ax=ax, fill=True, color=color, label=name, warn_singular=False)
        ax.set_title(col)
        ax.set_ylabel("")
    axes[0].legend()
    fig.suptitle("Sensor distributions by occupancy", y=1.02)
    return _finish(fig, save_to)


def plot_correlation(df: pd.DataFrame, target="Occupancy", save_to=None):
    cols = SENSOR_COLUMNS + ([target] if target in df else [])
    fig, ax = plt.subplots(figsize=(6, 4.8))
    sns.heatmap(df[cols].corr(), annot=True, fmt=".2f", cmap="RdBu_r", vmin=-1, vmax=1, ax=ax, cbar_kws={"shrink": 0.8})
    ax.set_title("Correlation matrix")
    return _finish(fig, save_to)


def plot_timeseries(df: pd.DataFrame, target="Occupancy", ts="date", pred: Optional[np.ndarray] = None, save_to=None, title="Sensor time series"):
    fig, axes = plt.subplots(3, 1, figsize=(12, 6.5), sharex=True)
    t = pd.to_datetime(df[ts])
    axes[0].plot(t, df["CO2"], color=PALETTE["occ"], lw=0.8)
    axes[0].set_ylabel("CO2 (ppm)")
    axes[1].plot(t, df["Light"], color=PALETTE["accent"], lw=0.8)
    axes[1].set_ylabel("Light (lux)")
    if target in df:
        axes[2].fill_between(t, df[target], step="post", alpha=0.35, color=PALETTE["occ"], label="Actual")
    if pred is not None:
        axes[2].plot(t, pred, drawstyle="steps-post", color=PALETTE["bad"], lw=0.9, label="Predicted")
    axes[2].set_ylabel("Occupied")
    axes[2].set_yticks([0, 1])
    axes[2].legend(loc="upper right")
    fig.suptitle(title)
    return _finish(fig, save_to)


def plot_hourly_profile(df: pd.DataFrame, target="Occupancy", ts="date", save_to=None):
    t = pd.to_datetime(df[ts])
    prof = df.groupby(t.dt.hour)[target].mean()
    fig, ax = plt.subplots(figsize=(7, 3.2))
    ax.bar(prof.index, prof.values * 100, color=PALETTE["occ"])
    ax.set_xlabel("Hour of day")
    ax.set_ylabel("% of minutes occupied")
    ax.set_title("Occupancy by hour of day")
    return _finish(fig, save_to)


def plot_model_comparison(table: pd.DataFrame, test_name: str, save_to=None):
    metrics = ["accuracy", "precision", "recall", "f1"]
    cols = [f"{test_name}_{m}" for m in metrics]
    data = table.set_index("model")[cols]
    data.columns = metrics
    fig, ax = plt.subplots(figsize=(8, 3.6))
    data.plot(kind="bar", ax=ax, width=0.8, colormap="Blues")
    ax.set_ylim(0, 1.05)
    ax.set_ylabel("Score")
    ax.set_xlabel("")
    ax.set_title(f"Model comparison on held-out set: {test_name}")
    ax.legend(loc="lower right", ncol=4, fontsize=8)
    plt.setp(ax.get_xticklabels(), rotation=0)
    return _finish(fig, save_to)


def plot_confusion(cm, title="Confusion matrix", save_to=None):
    fig, ax = plt.subplots(figsize=(3.8, 3.3))
    sns.heatmap(np.array(cm), annot=True, fmt=",d", cmap="Blues", cbar=False, ax=ax,
                xticklabels=["Empty", "Occupied"], yticklabels=["Empty", "Occupied"])
    ax.set_xlabel("Predicted")
    ax.set_ylabel("Actual")
    ax.set_title(title)
    return _finish(fig, save_to)


def plot_roc(results: Dict[str, dict], save_to=None):
    fig, ax = plt.subplots(figsize=(4.5, 3.8))
    for name, res in results.items():
        ax.plot(res["roc"]["fpr"], res["roc"]["tpr"], label=f"{name} (AUC {res['metrics'].get('roc_auc', 0):.3f})")
    ax.plot([0, 1], [0, 1], "--", color="grey", lw=0.8)
    ax.set_xlabel("False positive rate")
    ax.set_ylabel("True positive rate")
    ax.set_title("ROC curve")
    ax.legend(fontsize=8)
    return _finish(fig, save_to)


def plot_importance(imp: pd.DataFrame, top=10, save_to=None):
    d = imp.head(top).iloc[::-1]
    fig, ax = plt.subplots(figsize=(6, 3.8))
    ax.barh(d["feature"], d["importance"], color=PALETTE["occ"])
    ax.set_title("Top feature importances")
    return _finish(fig, save_to)


def plot_campus_heatmap(audit: pd.DataFrame, save_to=None):
    order = list(STATUS_COLORS)
    codes = audit.assign(code=audit["status"].map({s: i for i, s in enumerate(order)}))
    grid = codes.pivot(index="room_code", columns="time_slot", values="code")
    share = audit.pivot(index="room_code", columns="time_slot", values="predicted_occupied_share")
    fig, ax = plt.subplots(figsize=(9, 4.2))
    cmap = matplotlib.colors.ListedColormap([STATUS_COLORS[s] for s in order])
    sns.heatmap(grid, cmap=cmap, vmin=-0.5, vmax=len(order) - 0.5, cbar=False, linewidths=1.5, linecolor="white",
                annot=share.map(lambda v: f"{v:.0%}"), fmt="", annot_kws={"fontsize": 8}, ax=ax)
    handles = [matplotlib.patches.Patch(color=STATUS_COLORS[s], label=s) for s in order]
    ax.legend(handles=handles, bbox_to_anchor=(1.01, 1), loc="upper left", fontsize=8, frameon=False)
    ax.set_xlabel("")
    ax.set_ylabel("")
    ax.set_title("Booked vs. detected use (cell = predicted occupied share)")
    return _finish(fig, save_to)
