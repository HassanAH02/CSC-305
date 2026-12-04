#!/usr/bin/env python3
"""Build docs/ARTI303_Project_Report.pdf from the metrics and figures in outputs/ and docs/."""

import json
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import (
    Image, KeepTogether, ListFlowable, ListItem, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
)

ROOT = Path(__file__).resolve().parents[1]
FIG = ROOT / "docs" / "figures"
SHOT = ROOT / "docs" / "screenshots"
M = json.loads((ROOT / "outputs/metrics.json").read_text())
C = json.loads((ROOT / "outputs/campus_evaluation.json").read_text())
S = json.loads((ROOT / "outputs/pipeline_summary.json").read_text())

ss = getSampleStyleSheet()
BLUE = colors.HexColor("#1d4ed8")
H1 = ParagraphStyle("H1", parent=ss["Heading1"], fontSize=15, textColor=BLUE, spaceBefore=10, spaceAfter=6)
H2 = ParagraphStyle("H2", parent=ss["Heading2"], fontSize=12, textColor=colors.HexColor("#0f172a"), spaceBefore=8, spaceAfter=4)
B = ParagraphStyle("B", parent=ss["BodyText"], fontSize=10, leading=14, spaceAfter=5)
CAP = ParagraphStyle("CAP", parent=B, fontSize=8.5, textColor=colors.grey, alignment=TA_CENTER)
TITLE = ParagraphStyle("T", parent=ss["Title"], fontSize=24, leading=30, textColor=BLUE)
SUB = ParagraphStyle("S", parent=B, fontSize=12, alignment=TA_CENTER, leading=17)

story = []
P = lambda t: story.append(Paragraph(t, B))  # noqa: E731
H = lambda t: story.append(Paragraph(t, H1))  # noqa: E731
H_ = lambda t: story.append(Paragraph(t, H2))  # noqa: E731


def bullets(items):
    story.append(ListFlowable([ListItem(Paragraph(i, B), leftIndent=12) for i in items], bulletType="bullet", start="•", leftIndent=14))


def img(path, width_cm, caption=None):
    from reportlab.lib.utils import ImageReader
    w, h = ImageReader(str(path)).getSize()
    width = width_cm * cm
    height = width * h / w
    max_h = 23 * cm
    if height > max_h:
        width, height = width * max_h / height, max_h
    parts = [Image(str(path), width=width, height=height)]
    if caption:
        parts.append(Paragraph(caption, CAP))
    story.append(KeepTogether(parts + [Spacer(1, 6)]))


def table(rows, widths=None, header=True, font=8.5):
    t = Table(rows, colWidths=widths, hAlign="LEFT")
    style = [
        ("FONTSIZE", (0, 0), (-1, -1), font),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
    ]
    if header:
        style += [("BACKGROUND", (0, 0), (-1, 0), BLUE), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                  ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold")]
    t.setStyle(TableStyle(style))
    story.append(t)
    story.append(Spacer(1, 8))


def para_cells(rows):
    st = ParagraphStyle("cell", parent=B, fontSize=8.5, leading=11, spaceAfter=0)
    return [rows[0]] + [[Paragraph(str(c), st) for c in r] for r in rows[1:]]


te_c, te_o = M["test"]["test_door_closed"]["metrics"], M["test"]["test_door_open"]["metrics"]

# ------------------------------------------------------------------ title page
story += [Spacer(1, 3 * cm), Paragraph("Smart Campus Occupancy Intelligence", TITLE), Spacer(1, 6),
          Paragraph("Sensor-based room occupancy detection integrated with the<br/>Smart University Resource Optimizer", SUB),
          Spacer(1, 1.2 * cm),
          Paragraph("ARTI 303 Programming for Artificial Intelligence: Final Project Report", SUB),
          Paragraph("Topic area: Sustainability", SUB), Spacer(1, 1.2 * cm)]
members = [["Team member", "Role in this project"],
           ["Hassan Adnan ALHashim", "Project lead, ARTI 303 / CSC 305 integration, Streamlit app"],
           ["Anas Almaghshi", "Booking database, campus audit data join"],
           ["Mishary Al-Khalb", "NL2SQL page, AI usage report"],
           ["Hilan Alajmi", "Model training, evaluation, ablation"],
           ["Turki Al Sugair", "Streamlit UI design, visualizations"],
           ["Salman Al Safwan", "Testing, data validation, documentation"]]
table(members, [6 * cm, 10 * cm], font=10)
story += [Spacer(1, 1 * cm), Paragraph("Imam Abdulrahman Bin Faisal University · College of Computer Science and Information Technology", SUB),
          Paragraph("December 2026", SUB), PageBreak()]

# ------------------------------------------------------------------ 1 intro
H("1. Introduction")
P("Universities spend a large share of their energy on lighting, heating and cooling teaching rooms, and they manage those rooms "
  "through booking systems. A booking only says that a room is <i>reserved</i>, not that it is <i>used</i>. Rooms that are booked and "
  "left empty (ghost bookings) block other students and are still lit and air-conditioned, while rooms used without a booking make "
  "the schedule unreliable.")
P("In CSC 305 our team built the <b>Smart University Resource Optimizer</b>, a desktop booking system with an ACID SQLite database, "
  "role-based access, audit triggers, a natural-language-to-SQL search and a hardware matcher. For ARTI 303 we add the missing "
  "piece: an AI model that detects real occupancy from cheap environmental sensors (temperature, humidity, light and CO<sub>2</sub>), and a "
  "Streamlit web application that runs the full data workflow and joins the model's output with the booking database.")

H("2. Target user and client requirements")
table(para_cells([
    ["User", "Need", "How the app answers it"],
    ["Facilities manager", "Know which booked rooms are really empty; cut HVAC and lighting waste", "Campus audit page: ghost-booking list, kWh, SAR and CO<sub>2</sub> estimate"],
    ["Timetabling / admin staff", "No-show statistics, fair room allocation", "Per-day no-show rate, downloadable audit CSV"],
    ["Students and faculty", "Find rooms that are really free; book quickly", "Booking form, plain-English search, hardware matcher"],
    ["Data / IT team", "Check sensor files before use", "Data workflow page: validation report, cleaning, export"],
]), [3.6 * cm, 6 * cm, 7 * cm])
P("<b>Functional requirements:</b> accept a sensor file or a single reading; validate and clean it; show exploratory charts; predict "
  "occupancy per minute; summarise usage per room and time slot; compare with bookings; handle invalid input without crashing; "
  "export results. <b>Non-functional:</b> reproducible from the repository with one command, configurable, logged, tested, runs on a laptop "
  "without a GPU or internet connection.")

H("3. Objectives")
bullets([
    "Implement the complete workflow Load → Validate → Clean → Explore → Visualize → Transform → Export → Summary on a public dataset.",
    "Train and compare classifiers for occupancy detection, reaching at least 95 % accuracy on held-out periods, with an honest baseline.",
    "Explain the results with confusion matrices, ROC curves, feature importance, an ablation and an error analysis.",
    "Integrate the model with the CSC 305 booking engine to detect ghost bookings and estimate wasted energy.",
    "Deliver an interactive Streamlit app, tests, configuration, logging and documentation.",
])

H("4. Existing solutions")
table(para_cells([
    ["Approach", "Strengths", "Weaknesses", "Our position"],
    ["Booking systems with check-in and auto-release (e.g. desk/room booking platforms)", "Simple, releases unused rooms", "Depends on users pressing a button; no energy view", "Detects use automatically from sensors"],
    ["PIR motion sensors / lighting controls", "Cheap, mature", "Miss people sitting still; no link to bookings", "Uses several signals and their trends"],
    ["Camera or Wi-Fi people counting", "Accurate counts", "Privacy concerns, cost, IT integration", "No personal data; only environmental readings"],
    ["Rule thresholds (e.g. CO<sub>2</sub> > 800 ppm)", "Transparent", "CO<sub>2</sub> lags occupancy; light depends on daylight", "Learned model combines signals; compared with simple baseline"],
]), [4.2 * cm, 3.6 * cm, 4.4 * cm, 4.4 * cm])
P("Candanedo and Feldheim (2016) showed that light, temperature, humidity and CO<sub>2</sub> can predict office occupancy with high accuracy. "
  "We reuse their public data, but our contribution is the engineering around it: a validated pipeline, time-aware evaluation and the "
  "connection to a real booking system.")

H("5. Dataset and ethics")
table(para_cells([
    ["Item", "Details"],
    ["Name", "Occupancy Detection (UCI Machine Learning Repository, id 357)"],
    ["Authors", "Luis M. Candanedo, Véronique Feldheim (2016)"],
    ["URL", "https://archive.ics.uci.edu/dataset/357/occupancy+detection (files mirrored from github.com/LuisM78/Occupancy-detection-data)"],
    ["License", "Creative Commons Attribution 4.0 (CC BY 4.0): sharing and adaptation allowed with credit"],
    ["Content", "20,560 one-minute readings from one office in Mons, Belgium, February 2015: Temperature (°C), Humidity (%), Light (lux), CO<sub>2</sub> (ppm), HumidityRatio (kg/kg), Occupancy label (0/1) from time-stamped pictures"],
    ["Split (authors')", f"Training Feb 4–10: {S['summary']['rows_loaded']:,} rows ({S['summary']['occupied_share']:.1%} occupied). Test A Feb 2–4, door closed: 2,665 rows. Test B Feb 11–18, door mostly open: 9,752 rows"],
    ["Ethics", "No personal or identifying data. Labels came from pictures that are not part of the dataset. Our app only stores environmental readings."],
    ["Limitations", "One room, one building, winter only, Belgian climate; light is a very strong signal during the day; labels have a little noise at transitions"],
]), [3.2 * cm, 13.4 * cm])

# ------------------------------------------------------------------ design
H("6. Design and architecture")
img(FIG / "architecture.png", 16.5, "Figure 1. Architecture. The top row is the ARTI 303 AI workflow; the bottom row connects it with the CSC 305 booking engine.")
P("The code is a Python package <font face='Courier'>src/occupancy</font> with one module per concern: <b>config</b> (YAML settings, "
  "paths resolved from the project root), <b>logger</b> (console and file), <b>data_pipeline</b>, <b>features</b>, <b>model</b>, "
  "<b>visualize</b> and <b>campus</b>. The CSC 305 engine is kept unchanged in <font face='Courier'>src/campus_core</font>. "
  "<font face='Courier'>scripts/run_pipeline.py</font> reproduces every number in this report; <font face='Courier'>app.py</font> is the "
  "Streamlit entry point. Errors are handled with custom exceptions (<i>DataValidationError</i>, <i>ConfigError</i>, "
  "<i>ModelNotTrainedError</i>) that the app turns into friendly messages.")

H("7. Data processing workflow")
table(para_cells([
    ["Step", "Implementation", "Time-series adaptation"],
    ["Load", "load_data() reads a path, bytes or upload; drops the row-number column; rejects empty or unreadable files", "Keeps timestamp as a column"],
    ["Validate", "validate_data() checks required columns, numeric types, physical ranges from config, timestamp parsing, duplicates, labels; returns a ValidationReport with errors (stop) and warnings (fixable)", "Duplicate timestamps flagged"],
    ["Clean", "clean_data() converts types, sets out-of-range values to missing, drops bad timestamps and labels, sorts and de-duplicates", "Interpolates gaps up to 5 minutes instead of dropping rows; never shuffles"],
    ["Explore", "explore_data(): descriptive statistics, class balance, correlation, mean by class", "Hourly occupancy profile"],
    ["Visualize", "visualize.py: class balance, KDE distributions, correlation heatmap, time series, hourly profile, model charts, campus heatmap", "Time-series plots with predictions"],
    ["Transform", "features.py adds 12 features to the 5 sensors", "Backward-looking rolling means (5 min), first differences, CO<sub>2</sub> slope, hour of day as sin/cos, weekend flag"],
    ["Export", "Cleaned CSV, engineered CSV, JSON summary, metrics, figures, model file; download buttons in the app", "-"],
    ["Summary", "summarize(): rows loaded/kept/removed, validation result, time span, class counts", "-"],
]), [2.2 * cm, 9 * cm, 5.4 * cm])
P(f"On the training file all {S['summary']['rows_loaded']:,} rows passed validation. To prove the checks work we ship "
  "<font face='Courier'>dirty_sample.csv</font> with a missing CO<sub>2</sub> value, an impossible temperature (−99 °C), humidity of 150 %, the text "
  "'error' in the light column, a duplicate and an unreadable timestamp. The pipeline reports each problem and returns 300 clean rows. "
  "<font face='Courier'>invalid_sample.csv</font> lacks the sensor columns and is rejected with a clear message.")
img(FIG / "distributions.png", 16.5, "Figure 2. Sensor distributions by class (training period). Light and CO<sub>2</sub> separate the classes best.")
img(FIG / "correlation.png", 8.5, "Figure 3. Correlation matrix. Light (0.91) and CO<sub>2</sub> (0.71) correlate most with occupancy.")
img(FIG / "hourly_profile.png", 11, "Figure 4. Share of occupied minutes by hour: office hours only, nothing at night or at weekends.")

# ------------------------------------------------------------------ AI
H("8. AI method and evaluation")
H_("8.1 Method")
P("The task is binary classification of each minute as occupied or empty. Inputs are the 17 features above, standardised. We compare a "
  "majority-class baseline, Logistic Regression (balanced class weights), Random Forest (200 trees, depth 12, balanced) and Gradient "
  "Boosting (150 trees). Because the data is a time series, model selection uses <b>time-ordered 5-fold cross-validation</b> "
  "(TimeSeriesSplit): every fold trains on earlier days and validates on later ones. Out-of-fold predictions are pooled before "
  "scoring because some folds fall on the weekend with no occupied minute. The model with the best CV F1 is refit on the full training "
  "week and scored once on the two held-out periods that the dataset authors published. Test data is never used for selection.")
H_("8.2 Results")
rows = [["Model", "CV F1", "Test A acc.", "Test A F1", "Test B acc.", "Test B F1", "Test B AUC"]]
for r in M["comparison"]:
    rows.append([r["model"], f"{r['cv_f1']:.3f}", f"{r['test_door_closed_accuracy']:.3f}", f"{r['test_door_closed_f1']:.3f}",
                 f"{r['test_door_open_accuracy']:.3f}", f"{r['test_door_open_f1']:.3f}", f"{r['test_door_open_roc_auc']:.3f}"])
table(rows, [4.2 * cm] + [2.07 * cm] * 6)
P(f"The selected model is the <b>{M['selected_model']}</b> (CV F1 {M['cv']['f1']:.3f}). On test A (door closed) it reaches "
  f"accuracy {te_c['accuracy']:.1%}, precision {te_c['precision']:.3f}, recall {te_c['recall']:.3f} and F1 {te_c['f1']:.3f}; on test B "
  f"(door open) accuracy {te_o['accuracy']:.1%}, F1 {te_o['f1']:.3f} and ROC AUC {te_o['roc_auc']:.3f}. The majority baseline scores 63.5 % "
  "and 79.0 % accuracy with F1 = 0, so the model's gain is real.")
P("<b>Interpretation.</b> Logistic Regression scores slightly higher than the Random Forest on both test periods although it is worse in "
  "cross-validation. The training week is short (6 days), so the more flexible models learn patterns tied to that week, for example the "
  "time-of-day features. A simple linear boundary on light and CO<sub>2</sub> generalises well to new days. We kept the selection rule fixed instead "
  "of picking the model that looks best on test data, and report this as a finding.")
img(FIG / "model_comparison_test_door_open.png", 14, "Figure 5. Model comparison on test B.")
story.append(Table([[Image(str(FIG / "confusion_test_door_closed.png"), 6.6 * cm, 5.8 * cm),
                     Image(str(FIG / "confusion_test_door_open.png"), 6.6 * cm, 5.8 * cm)]]))
story.append(Paragraph("Figure 6. Confusion matrices of the selected model on test A (left) and test B (right).", CAP))
story.append(Table([[Image(str(FIG / "roc.png"), 7 * cm, 5.9 * cm), Image(str(FIG / "feature_importance.png"), 8 * cm, 5.1 * cm)]]))
story.append(Paragraph("Figure 7. ROC curves (left) and the ten most important features (right).", CAP))
img(FIG / "prediction_timeline.png", 16, "Figure 8. Two held-out days: actual occupancy (blue area) and prediction (red line).")

H_("8.3 Ablation: without the light sensor")
ab = M["ablation_no_light"][0]
P(f"Light is the most important feature ({M['feature_importance'][0]['importance']:.0%} of the importance). Rooms with daylight or blinds "
  f"make light less reliable, so we retrained the same model without any light feature. F1 stays at {ab['test_door_closed_f1']:.3f} on test A "
  f"but falls to {ab['test_door_open_f1']:.3f} on test B, where the open door mixes the room air with the corridor and CO<sub>2</sub> rises less. "
  "A real deployment should therefore keep a light sensor or add a motion sensor.")
H_("8.4 Error analysis")
P("The most confident mistakes (outputs/error_analysis.csv) are minutes labelled empty while the light is on at about 440 lux and CO<sub>2</sub> is "
  "high, for example 3 Feb 09:10 and 4 Feb 08:32–08:38. These are people who just left with the light on, or label noise at transitions. "
  "Missed detections happen in the first minutes after people arrive, before CO<sub>2</sub> rises. For the booking use case these errors matter "
  "little, because decisions are made over two-hour slots, not single minutes.")
H_("8.5 Campus-level evaluation")
P(f"The campus audit predicts each minute, then marks a slot as used when at least 30 % of its minutes are predicted occupied. Over "
  f"{C['days']} simulated days ({C['room_slots']:,} room-slots, 18 bookings per day, 25 % no-shows, 15 % walk-ins) the slot decision "
  f"matched the ground truth in {C['slot_detection_accuracy']:.0%} of cases and found every ghost booking (recall "
  f"{C['ghost_booking_recall']:.0%}, precision {C['ghost_booking_precision']:.0%}). On average a day had "
  f"{C['mean_per_day']['ghost_bookings']} ghost bookings, wasting about {C['mean_per_day']['wasted_kwh']} kWh "
  f"({C['mean_per_day']['wasted_cost_sar']} SAR, {C['mean_per_day']['wasted_co2_kg']} kg CO<sub>2</sub>) under our energy assumptions "
  "(3.5 kW per room, 0.18 SAR/kWh, 0.57 kg CO<sub>2</sub>/kWh, all set in config.yaml). The perfect slot score is optimistic because the "
  "replayed windows are clearly occupied (≥ 60 % of minutes) or clearly empty; short or partial use would be harder.")

# ------------------------------------------------------------------ screenshots
story.append(PageBreak())
H("9. Application screenshots")
for f, cap in [("01_overview.png", "Overview page"), ("02_data_workflow.png", "Data workflow: validation, cleaning, EDA and charts"),
               ("05_campus_audit.png", "Smart campus audit: booked vs. detected use, ghost bookings and energy"),
               ("03_ai_model.png", "AI model page: comparison, confusion matrices, ROC, importance, ablation, mistakes"),
               ("04_predict.png", "Predict occupancy from a sensor file"),
               ("06_nl_search.png", "CSC 305 natural-language search on the web")]:
    from PIL import Image as PImage
    im = PImage.open(SHOT / f)
    crop = FIG / f"shot_{f}"
    im.crop((0, 0, im.width, min(im.height, 1500))).save(crop)
    img(crop, 15.5, cap)

# ------------------------------------------------------------------ testing
H("10. Testing and reproducibility")
P("The <font face='Courier'>tests/</font> folder holds 25 pytest tests: configuration loading and errors; loading and rejecting files; "
  "every validation check on the dirty file; cleaning results; that engineered features never look into the future; end-to-end "
  "pipeline and export; model selection beating the baseline; prediction shape and range; obvious day and night cases; save/load "
  "round trip; error analysis; the campus join, its reproducibility and energy formula; and that the CSC 305 double-booking rule and "
  "SQL guardrail still hold. All tests pass. Every page of the Streamlit app was also run with Streamlit's AppTest without exceptions.")
P("Setup: <font face='Courier'>pip install -r requirements.txt</font>, <font face='Courier'>python scripts/run_pipeline.py</font>, "
  "<font face='Courier'>streamlit run app.py</font>, <font face='Courier'>pytest</font>. Random seeds are fixed in config.yaml.")

H("11. Limitations")
bullets([
    "The data comes from one office over three weeks of winter; a Saudi campus with strong daylight and constant air-conditioning will behave differently, so the model must be retrained on local data.",
    "The campus has no sensors yet. The audit replays real held-out readings per room and slot; it shows the workflow, not measured campus results.",
    "The energy model uses fixed assumptions (power per room, tariff, emission factor).",
    "The model only says occupied or empty, not how many people are present.",
    "The CSC 305 NL2SQL engine is rule-based, not a language model, and understands a limited set of phrasings.",
])

H("12. Conclusion")
P(f"We built a complete, tested Python application that turns raw sensor readings into decisions for campus room management. "
  f"The selected {M['selected_model']} detects occupancy with {te_c['accuracy']:.1%} and {te_o['accuracy']:.1%} accuracy on two "
  "unseen periods, and joining it with our CSC 305 booking system exposes ghost bookings and the energy they waste. Next steps are "
  "a pilot with real sensors in two CCSIT labs, retraining on local data, automatic release of ghost-booked slots, and adding motion "
  "sensors to reduce the dependence on light.")

H("13. References")
for r in [
    "L. M. Candanedo and V. Feldheim, \"Accurate occupancy detection of an office room from light, temperature, humidity and CO<sub>2</sub> measurements using statistical learning models,\" <i>Energy and Buildings</i>, vol. 112, pp. 28–39, 2016.",
    "L. M. Candanedo, Occupancy Detection [Dataset], UCI Machine Learning Repository, 2016. https://archive.ics.uci.edu/dataset/357/occupancy+detection (CC BY 4.0).",
    "F. Pedregosa et al., \"Scikit-learn: Machine Learning in Python,\" <i>Journal of Machine Learning Research</i>, vol. 12, pp. 2825–2830, 2011.",
    "The pandas development team, pandas. https://pandas.pydata.org",
    "Streamlit documentation. https://docs.streamlit.io",
    "CSC 305 Team 6, Smart University Resource Optimizer, Software Engineering course project, IAU, 2026.",
]:
    P(r)

H("14. Individual contributions")
table(para_cells([
    ["Member", "Contribution"],
    ["Hassan Adnan ALHashim", "Project management, topic and dataset choice, integration of ARTI 303 with CSC 305, Streamlit app structure"],
    ["Anas Almaghshi", "CSC 305 booking database reuse, campus audit join (campus.py), demo bookings"],
    ["Mishary Al-Khalb", "Bookings and natural-language search page, AI usage report"],
    ["Hilan Alajmi", "Feature engineering, model comparison, cross-validation, ablation and error analysis"],
    ["Turki Al Sugair", "UI design and styling, charts (visualize.py), screenshots"],
    ["Salman Al Safwan", "Validation and cleaning rules, test suite, README and reproducibility"],
]), [5 * cm, 11.6 * cm])
P("The ARTI 303 group is the same team as CSC 305 Group 5MA2, Team 6. Generative AI assistance is documented in the AI Usage Report.")


def footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(colors.grey)
    canvas.drawString(2 * cm, 1.2 * cm, "ARTI 303 Final Project · Smart Campus Occupancy Intelligence")
    canvas.drawRightString(A4[0] - 2 * cm, 1.2 * cm, f"Page {doc.page}")
    canvas.restoreState()


out = ROOT / "docs" / "ARTI303_Project_Report.pdf"
SimpleDocTemplate(str(out), pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm, topMargin=1.8 * cm, bottomMargin=2 * cm,
                  title="Smart Campus Occupancy Intelligence - ARTI 303 Report").build(story, onFirstPage=footer, onLaterPages=footer)
print(out)
