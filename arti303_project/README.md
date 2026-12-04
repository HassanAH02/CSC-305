# Smart Campus Occupancy Intelligence

**ARTI 303 Programming for Artificial Intelligence, Final Project**
Merged with the **CSC 305 Smart University Resource Optimizer** (room booking system).

Topic area: **Sustainability** (with Education / campus operations).

The app detects whether a university room is really in use from environmental sensor readings
(temperature, humidity, light, CO₂), then joins that with the CSC 305 booking database to find
**ghost bookings** (booked but empty), **unbooked use**, and the energy wasted on empty rooms.

| | |
|---|---|
| AI task | Binary classification (occupied / empty), scikit-learn |
| Models compared | Majority baseline, Logistic Regression, Random Forest, Gradient Boosting |
| Selected model | Random Forest (best time-ordered CV F1 = 0.965) |
| Held-out results | Accuracy 95.5 % / 98.4 %, F1 0.939 / 0.961, ROC AUC 0.985 / 0.998 |
| Interface | Streamlit, 6 pages |
| Tests | 25 pytest tests |

## Quick start

```bash
cd arti303_project
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python scripts/run_pipeline.py      # data workflow + training + evaluation (~40 s), writes outputs/
streamlit run app.py                # opens http://localhost:8501
pytest                              # 25 tests
```

The app also trains the model automatically on first start if `outputs/occupancy_model.joblib` is missing.
Requires Python 3.10+.

## App pages

| Page | What it does |
|---|---|
| Overview | Problem, users, solution, headline metrics |
| Data workflow | Pick a built-in dataset or upload a CSV; see validation, cleaning, EDA, charts, engineered features; download cleaned data and summary |
| AI model | Model comparison, confusion matrices, ROC, feature importance, light-sensor ablation, most confident mistakes, retrain button |
| Predict occupancy | Upload a sensor CSV (or use the sample) for minute-by-minute predictions, or enter a single reading |
| Smart campus audit | For a chosen day, runs the model on every room and slot of the CSC 305 booking system, colours each cell (confirmed use / ghost booking / unbooked use / idle), estimates wasted kWh, SAR and CO₂, and lists rooms to release |
| Bookings & NL search | The CSC 305 engine on the web: make bookings (double-booking blocked), ask questions in plain English (NL2SQL with guardrails), hardware matcher |

## Project structure

```
arti303_project/
├── app.py                      Streamlit entry point
├── config.example.yaml         Configuration example (copy to config.yaml)
├── config.yaml
├── requirements.txt
├── pytest.ini
├── data/
│   ├── raw/                    UCI Occupancy Detection files (CC BY 4.0)
│   └── sample/                 sample, unlabelled, dirty and invalid input files
├── src/
│   ├── occupancy/              ARTI 303 package
│   │   ├── config.py           YAML config loader
│   │   ├── logger.py           logging (console + outputs/app.log)
│   │   ├── data_pipeline.py    load, validate, clean, explore, transform, export, summary
│   │   ├── features.py         rolling means, rates of change, time of day
│   │   ├── visualize.py        all charts
│   │   ├── model.py            training, time-ordered CV, evaluation, persistence
│   │   └── campus.py           integration with the CSC 305 booking system
│   └── campus_core/            CSC 305 booking engine (database, NL2SQL, hardware matcher)
├── scripts/
│   ├── run_pipeline.py         full reproducible run
│   └── evaluate_campus.py      30-day evaluation of the campus audit
├── tests/                      pytest suite
├── outputs/                    metrics.json, model comparison, figures, cleaned data
└── docs/
    ├── ARTI303_Project_Report.pdf
    ├── AI_Usage_Report.md
    ├── ARTI303_Presentation.pptx
    └── screenshots/
```

## Dataset

**Occupancy Detection** — L. M. Candanedo and V. Feldheim, UCI Machine Learning Repository, 2016.
<https://archive.ics.uci.edu/dataset/357/occupancy+detection> · License: **CC BY 4.0** ·
Files mirrored from the authors' repository <https://github.com/LuisM78/Occupancy-detection-data>.

20,560 minute-level readings from one office in Mons, Belgium (February 2015): Temperature (°C),
Humidity (%), Light (lux), CO₂ (ppm), HumidityRatio, and a ground-truth Occupancy label from time-stamped
pictures. Split by the authors into training (Feb 4–10), test A (Feb 2–4, door closed) and test B
(Feb 11–18, door mostly open). No personal data.

**Limitations:** one room, one season, one country; the CSC 305 campus has no sensors yet, so the
campus audit replays *real held-out* two-hour windows from test B for each room and slot
(clearly marked as simulation in the app).

## Example inputs and expected behaviour

| Input | Expected |
|---|---|
| `data/sample/sample_sensor_readings.csv` | 720 rows, predictions and accuracy against the labels in the file |
| `data/sample/sample_unlabelled.csv` | Predictions only (no label column needed) |
| `data/sample/dirty_sample.csv` | Warnings for 1 missing, 2 out-of-range, 1 non-numeric value, 1 duplicate and 1 bad timestamp; cleaned to 300 rows |
| `data/sample/invalid_sample.csv` | Rejected with a clear "Missing required columns" message, app keeps running |
| Booking the same room and slot twice | Second booking refused with "CONFLICT DETECTED" |
| "DROP TABLE bookings" in NL search | Blocked by the guardrail |

## Configuration

All settings (file paths, valid sensor ranges, feature options, model hyper-parameters, energy
model, thresholds) live in `config.yaml`. See `config.example.yaml` for the documented defaults.

## Reports

* Project report: [`docs/ARTI303_Project_Report.pdf`](docs/ARTI303_Project_Report.pdf)
* AI usage report: [`docs/AI_Usage_Report.md`](docs/AI_Usage_Report.md)
* Presentation: [`docs/ARTI303_Presentation.pptx`](docs/ARTI303_Presentation.pptx)
