# AI Usage Report

**Project:** Smart Campus Occupancy Intelligence (ARTI 303 Final Project, merged with CSC 305 Smart University Resource Optimizer)
**Date:** December 2026

## 1. Tools used

| Tool | Version / model | Used for |
|---|---|---|
| Claude Code (Anthropic) | Claude Opus 5.5 | Generating the project structure, Python modules, Streamlit app, tests, README, report and slides |
| scikit-learn, pandas, matplotlib, seaborn, Streamlit | see `requirements.txt` | Libraries (not generative AI) |

No AI model is called at run time. The occupancy classifier is a scikit-learn model trained locally on the UCI dataset.
The CSC 305 NL2SQL engine is rule-based and was written by the CSC 305 team before this project.

## 2. Prompt log

| # | Prompt (summary) | What the AI produced |
|---|---|---|
| 1 | "Make this project [ARTI 303 final project guidelines PDF] and then mix it with the CSC project. Then make report and repository." | Read the guidelines and the CSC 305 code, proposed the topic (sensor-based room occupancy detection joined with room bookings, Sustainability area), selected the UCI Occupancy Detection dataset |
| 2 | (same session) Build the data workflow | `data_pipeline.py`, `features.py` with load, validate, clean, explore, transform, export, summary |
| 3 | (same session) Build and evaluate the AI model | `model.py`: baseline + 3 classifiers, time-ordered cross-validation, held-out evaluation, ablation, error analysis |
| 4 | (same session) Build the Streamlit app and connect it to the booking system | `app.py`, `campus.py` |
| 5 | (same session) Tests, README, report, AI usage report, presentation | `tests/`, `README.md`, `docs/` |

## 3. Verification and corrections

Every generated part was executed and checked. Problems found and fixed during development:

1. **Cross-validation F1 was misleadingly low (0.71–0.77).** Some time-ordered folds fell on the weekend
   with no occupied minutes, where F1 is 0 by definition. Fixed by pooling out-of-fold predictions before
   scoring. Pooled CV F1 is 0.88–0.96.
2. **Feature-set check.** Different feature sets (sensor only, no time features, all features) were compared
   on CV. The full set gave the best CV F1 for Random Forest and was kept. Logistic Regression does better on
   the held-out test sets; this is reported as a finding instead of hand-picking the model on test data.
3. **Sample-file generation failed** (pandas refused to write the text "error" into a float column). Fixed by
   casting to `object` before injecting deliberate errors.
4. **Streamlit deprecation**: `use_container_width` replaced by `width="stretch"`.
5. **Truncated model name** on the overview card; layout changed.
6. **Python Playwright was not installed** for screenshots; switched to the Node version.

Checks run:

* `pytest`: 25 tests pass (pipeline, model, campus integration, CSC guardrail).
* Streamlit `AppTest` on all six pages: no exceptions.
* Screenshots of every page reviewed by eye (`docs/screenshots/`).
* Metrics in the report are copied from `outputs/metrics.json` and `outputs/campus_evaluation.json`,
  produced by `scripts/run_pipeline.py` and `scripts/evaluate_campus.py`.

## 4. AI assistance in the CSC 305 app in the same repository

The repository also holds the CSC 305 Smart University Resource Optimizer (folder `app/`), which the ARTI 303 project
reuses. Its upgrade (package restructure and CI, new GUI with dark/light themes, sign-in and admin screens, macOS and
Linux builds, campus map, Blackboard connector and timetable, AI study planner, AI Search for people and courses,
Security Center, sign-up and teacher portal, My Courses, Student Records and the web version) was also developed with
Claude Code (Claude Opus 5.5), through pull requests #1 to #15. Each change came with automated tests run in GitHub
Actions on Windows, macOS and Linux.

The AI Search page can *optionally* send a question to Claude (`claude-opus-5-5`, file `app/llm_sql.py`) when an
Anthropic API key is configured. Claude returns one SQL `SELECT` statement, which still passes the app's read-only
guardrail. Without a key the built-in rule-based engine (`app/nl2sql.py`) is used. The ARTI 303 Streamlit app does not
call any external AI service.

## 5. What the team implemented and verified

The ARTI 303 group is the same as CSC 305 Group 5MA2, Team 6. Each member reviewed, ran and is able to explain the
parts below, and checked the AI-generated code against the tests and the guidelines.

| Member | Responsibility |
|---|---|
| Hassan Adnan ALHashim | Project lead, integration of ARTI 303 and CSC 305, Streamlit app |
| Anas Almaghshi | Booking database and campus audit data join |
| Mishary Al-Khalb | NL2SQL page, AI usage report |
| Hilan Alajmi | Model training, evaluation, ablation |
| Turki Al Sugair | Streamlit UI design, visualizations |
| Salman Al Safwan | Tests, data validation, README |
