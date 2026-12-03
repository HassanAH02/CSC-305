# ARTI 303 — Programming for AI
**IAU | College of Computer Science and Information Technology**

**Computer Engineering Department**

Lab material for ARTI 303. Each folder contains a `README.md` and a notebook for students.

## Course overview

This lab teaching Python programming in the context of AI development — data handling, NumPy, Pandas, PyTorch, computer vision, NLP, sequential data, and modern AI tooling. No model training; the focus is on writing clean, reproducible, well-tested code that works with AI systems.

## Labs

| Lab | Topic | Week |
|---|---|---|
| [lab01](./lab01) | Building Your AI Development Environment | 1 |
| [lab02](./lab02) | Python 2 & Your First Module | 2 |
| [lab03](lab03.ipynb) | Environments, Project Structure & Reliable | 3 |

## Smart University Resource Optimizer (CSC 305, Group 5MA2 Team 6)

A desktop app for booking university labs and study rooms: plain-English search (NL2SQL), conflict-free booking with role-based cancel rights, GPU/display hardware matching, peak-load forecasting and an SQL-trigger audit log. Python 3.10+, standard library only (Tkinter + SQLite).

```
python -m app                  # open the desktop app (Windows, macOS, Linux)
python -m app --self-test      # headless 5-suite check
python -m app --db my.db       # use a specific database file
python -m pytest               # full test suite (pip install -e ".[dev]" first)
```

After `pip install -e .` the app is also available as `smart-university-optimizer`. By default the database lives in `~/.smart_university_optimizer/optimizer.db` (override with `--db` or the `SURO_DB_PATH` environment variable). On Linux, `python3-tk` must be installed.

The desktop app has a light and a dark theme (toggle in the header or with Ctrl+D, Cmd+D on macOS), sidebar navigation (Ctrl+1 to Ctrl+7), a clickable room-by-slot timetable, CSV export for bookings, search results and the audit log, and remembers your theme, window size and last page.

![Dashboard](docs/screenshots/light_dashboard.png)
![Timetable, dark mode](docs/screenshots/dark_timetable.png)

| Path | Contents |
|---|---|
| `app/database.py` | SQLite schema, triggers, ACID booking and cancel (MySQL reference DDL too) |
| `app/nl2sql.py` | Natural language to parameterized SQL, with guardrails |
| `app/matcher.py` | Hardware matcher and peak-utilization forecaster |
| `app/gui.py` | Desktop GUI: sidebar app with dashboard, visual timetable, bookings, AI search, matcher, forecast and audit log; dark/light theme |
| `app/selftest.py`, `tests/` | Self-test suite and unit tests (run in CI on Windows, macOS and Linux) |
| `schema/schema_mysql.sql` | MySQL 8 production DDL |
| `docs/diagrams/` | PlantUML ER, use-case, class and sequence diagrams |

## How to use this repo

**Students** — your instructor will share the link to the relevant lab folder each week. Clone or download that folder, follow the `README.md` inside it, and submit via your own repository as instructed.

---

Maintained by [hindalzahrani10](https://github.com/hindalzahrani10)
  