"""Draw the architecture diagram used in the report and slides (docs/figures/architecture.png)."""
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyBboxPatch  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "docs" / "figures" / "architecture.png"


def box(ax, x, y, w, h, title, body, color):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.04", fc=color, ec="#1e293b", lw=1.2))
    ax.text(x + w / 2, y + h - 0.12, title, ha="center", va="top", fontsize=10, weight="bold", color="#0f172a")
    ax.text(x + w / 2, y + h - 0.42, body, ha="center", va="top", fontsize=8, color="#1e293b", linespacing=1.4)


def arrow(ax, x1, y1, x2, y2):
    ax.annotate("", xy=(x2, y2), xytext=(x1, y1), arrowprops=dict(arrowstyle="-|>", color="#334155", lw=1.4))


fig, ax = plt.subplots(figsize=(12, 5.2))
ax.set_xlim(0, 12); ax.set_ylim(0, 5.2); ax.axis("off")
box(ax, 0.2, 2.9, 2.3, 2.0, "Data sources", "UCI Occupancy CSV\n(train, test A, test B)\nUser-uploaded CSV\nconfig.yaml", "#e0f2fe")
box(ax, 3.0, 2.9, 2.6, 2.0, "data_pipeline.py", "Load → Validate\nClean → Explore\nTransform (features.py)\nExport → Summary", "#dbeafe")
box(ax, 6.1, 2.9, 2.6, 2.0, "model.py", "Baseline, LogReg,\nRandom Forest, GBM\nTime-ordered CV\nHeld-out evaluation", "#ede9fe")
box(ax, 9.2, 2.9, 2.6, 2.0, "Streamlit app.py", "Overview · Data workflow\nAI model · Predict\nCampus audit\nBookings & NL search", "#dcfce7")
box(ax, 3.0, 0.3, 2.6, 2.0, "CSC 305 campus_core", "ResourceDatabase (SQLite)\nbookings, rooms, users\nNL2SQL + guardrails\nHardware matcher", "#fef3c7")
box(ax, 6.1, 0.3, 2.6, 2.0, "campus.py", "Sensor feed per room/slot\nPredict use per slot\nJoin with bookings\nGhost bookings, kWh, CO₂", "#fee2e2")
box(ax, 9.2, 0.3, 2.6, 2.0, "Outputs", "metrics.json, figures\ncleaned CSV, model.joblib\naudit CSV downloads\napp.log", "#f1f5f9")
arrow(ax, 2.5, 3.9, 3.0, 3.9); arrow(ax, 5.6, 3.9, 6.1, 3.9); arrow(ax, 8.7, 3.9, 9.2, 3.9)
arrow(ax, 7.4, 2.9, 7.4, 2.3); arrow(ax, 5.6, 1.3, 6.1, 1.3); arrow(ax, 8.7, 1.3, 9.2, 1.3); arrow(ax, 10.5, 2.3, 10.5, 2.9)
ax.text(6.0, 5.05, "Smart Campus Occupancy Intelligence: architecture", ha="center", fontsize=12, weight="bold")
OUT.parent.mkdir(parents=True, exist_ok=True)
fig.savefig(OUT, dpi=170, bbox_inches="tight")
print(OUT)
