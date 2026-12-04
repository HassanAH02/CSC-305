"""Smart Campus Occupancy Intelligence - Streamlit app (ARTI 303 final project).

Run:  streamlit run app.py

Merges the ARTI 303 AI workflow (sensor-based occupancy detection) with the
CSC 305 Smart University Resource Optimizer (room booking database).
"""

from __future__ import annotations

import datetime as dt
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from occupancy import visualize as viz  # noqa: E402
from occupancy.campus import (  # noqa: E402
    TIME_SLOTS,
    WindowLibrary,
    audit_day,
    detection_accuracy,
    energy_impact,
    fill_demo_bookings,
    get_bookings,
    open_campus_db,
)
from occupancy.config import load_config  # noqa: E402
from occupancy.data_pipeline import DataValidationError, export_json, run_pipeline  # noqa: E402
from occupancy.logger import get_logger, setup_logging  # noqa: E402
from occupancy.model import MODEL_LABELS, ModelNotTrainedError, TrainedModel  # noqa: E402

st.set_page_config(page_title="Smart Campus Occupancy Intelligence", page_icon="🏫", layout="wide")

CFG = load_config()
setup_logging(CFG.path("paths.log_file"), CFG.get("logging.level", "INFO"))
log = get_logger("app")

st.markdown(
    """
    <style>
      .block-container {padding-top: 1.6rem; max-width: 1250px;}
      [data-testid="stSidebar"] {background: linear-gradient(180deg,#0f172a 0%,#1e293b 100%);}
      [data-testid="stSidebar"] * {color: #e2e8f0 !important;}
      .hero {background: linear-gradient(120deg,#1d4ed8,#0ea5e9); color: white; padding: 1.4rem 1.6rem;
             border-radius: 14px; margin-bottom: 1.2rem;}
      .hero h1 {color: white; margin: 0 0 .3rem 0; font-size: 1.9rem;}
      .hero p {margin: 0; opacity: .92;}
      div[data-testid="stMetric"] {background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 12px;
             padding: .7rem .9rem;}
      .tag {display:inline-block; padding:.15rem .55rem; border-radius:999px; font-size:.78rem; margin-right:.3rem;
            background:#e0e7ff; color:#3730a3;}
    </style>
    """,
    unsafe_allow_html=True,
)


def hero(title: str, subtitle: str) -> None:
    st.markdown(f"<div class='hero'><h1>{title}</h1><p>{subtitle}</p></div>", unsafe_allow_html=True)


# ----------------------------------------------------------------------------- cached resources
@st.cache_resource(show_spinner="Training the occupancy model (first run only, ~40 s)...")
def get_model() -> TrainedModel:
    try:
        return TrainedModel.load(CFG.path("paths.model_file"))
    except ModelNotTrainedError:
        log.info("No saved model; running the training pipeline")
        sys.path.insert(0, str(ROOT / "scripts"))
        from run_pipeline import main as run_main

        run_main([])
        return TrainedModel.load(CFG.path("paths.model_file"))


@st.cache_data(show_spinner=False)
def builtin_pipeline(file_key: str) -> dict:
    return run_pipeline(CFG.root / file_key, CFG)


@st.cache_resource(show_spinner=False)
def get_window_library() -> WindowLibrary:
    featured = builtin_pipeline("data/raw/datatest2.txt")["features"]
    return WindowLibrary.from_featured(featured, CFG.target)


@st.cache_resource(show_spinner=False)
def get_campus_db():
    return open_campus_db(CFG.path("paths.output_dir") / "campus.db")


def load_metrics() -> dict | None:
    p = CFG.path("paths.metrics_file")
    return json.loads(p.read_text()) if p.exists() else None


def fig(f) -> None:
    st.pyplot(f, width="stretch")


DATASETS = {
    "Training period (Feb 4-10, 2015)": "data/raw/datatraining.txt",
    "Test period A, door closed (Feb 2-4)": "data/raw/datatest.txt",
    "Test period B, door open (Feb 11-18)": "data/raw/datatest2.txt",
    "Sample: dirty file with errors": "data/sample/dirty_sample.csv",
}

# ----------------------------------------------------------------------------- sidebar
with st.sidebar:
    st.markdown("## 🏫 Smart Campus")
    st.caption("Occupancy Intelligence · ARTI 303 × CSC 305")
    page = st.radio(
        "Navigate",
        ["Overview", "Data workflow", "AI model", "Predict occupancy", "Smart campus audit", "Bookings & NL search"],
        label_visibility="collapsed",
    )
    st.divider()
    st.caption("Data: UCI Occupancy Detection (Candanedo & Feldheim, 2016), CC BY 4.0.")


# ============================================================================= OVERVIEW
if page == "Overview":
    hero(
        "Smart Campus Occupancy Intelligence",
        "Detect whether a room is really in use from environmental sensors, and compare it with "
        "the university booking system to cut ghost bookings and wasted energy.",
    )
    m = load_metrics()
    if m:
        st.markdown(f"<span class='tag'>Model: {m['selected_model']}</span><span class='tag'>Topic: Sustainability</span>"
                    "<span class='tag'>Data: UCI Occupancy Detection</span>", unsafe_allow_html=True)
    c1, c2, c3, c4 = st.columns(4)
    if m:
        c1.metric("Sensor readings", "20,560", help=f"Selected model: {m['selected_model']}")
        c2.metric("Held-out accuracy (door open)", f"{m['test']['test_door_open']['metrics']['accuracy']:.1%}")
        c3.metric("Held-out F1 (door closed)", f"{m['test']['test_door_closed']['metrics']['f1']:.3f}")
        c4.metric("ROC AUC (door open)", f"{m['test']['test_door_open']['metrics']['roc_auc']:.3f}")
    else:
        st.info("Model not trained yet. Open **AI model** to train it.")

    left, right = st.columns([3, 2])
    with left:
        st.subheader("Problem")
        st.write(
            "Universities book rooms that then sit empty (*ghost bookings*), while other rooms are used "
            "without a reservation. Facilities teams cannot see the difference, so rooms stay locked for "
            "no one and lights and air-conditioning run in empty spaces."
        )
        st.subheader("Solution")
        st.markdown(
            "1. **Data workflow** loads, validates and cleans minute-level readings of temperature, humidity, "
            "light, CO₂ and humidity ratio.\n"
            "2. **AI model** (scikit-learn) classifies each minute as *occupied* or *empty*.\n"
            "3. **Smart campus audit** runs the model for each room and slot and joins it with bookings from "
            "the CSC 305 *Smart University Resource Optimizer* to flag ghost bookings and estimate wasted energy."
        )
    with right:
        st.subheader("Target users")
        st.markdown(
            "- **Facilities managers**: release ghost-booked rooms, schedule HVAC.\n"
            "- **Timetabling / admin staff**: no-show statistics per room.\n"
            "- **Students & faculty**: find rooms that are really free."
        )
        st.subheader("Why AI?")
        st.write(
            "No single threshold works: CO₂ lags people by minutes, light depends on daylight and blinds. "
            "A learned model combines all signals and their recent trends."
        )

# ============================================================================= DATA WORKFLOW
elif page == "Data workflow":
    hero("Data workflow", "Load → Validate → Clean → Explore → Visualize → Transform → Export → Summary")
    src = st.radio("Data source", ["Built-in dataset", "Upload a CSV file"], horizontal=True)
    result = None
    try:
        if src == "Built-in dataset":
            choice = st.selectbox("Dataset", list(DATASETS))
            result = builtin_pipeline(DATASETS[choice])
        else:
            up = st.file_uploader("CSV with columns date, Temperature, Humidity, Light, CO2, HumidityRatio[, Occupancy]", type=["csv", "txt"])
            if up is None:
                st.info("Upload a file, or try `data/sample/invalid_sample.csv` to see input checking.")
            else:
                result = run_pipeline(up.getvalue(), CFG, require_target=False)
    except DataValidationError as exc:
        st.error(f"❌ The file was rejected: {exc}")
        log.warning("Rejected upload: %s", exc)

    if result:
        rep, s, clean = result["report"], result["summary"], result["clean"]
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Rows loaded", f"{s['rows_loaded']:,}")
        c2.metric("Rows after cleaning", f"{s['rows_after_cleaning']:,}", delta=-s["rows_removed"] or None)
        c3.metric("Occupied share", f"{s['occupied_share']:.1%}" if s.get("occupied_share") is not None else "n/a")
        c4.metric("Validation", "Passed ✅" if rep.is_valid else "Failed")

        t1, t2, t3, t4, t5 = st.tabs(["1 · Validate", "2 · Clean", "3 · Explore", "4 · Visualize", "5 · Transform & export"])
        with t1:
            for w in rep.warnings:
                st.warning(w)
            if not rep.warnings:
                st.success("No problems found: all columns present, values in range, timestamps unique.")
            v = pd.DataFrame({
                "missing": rep.missing_values, "non-numeric": rep.non_numeric, "out of range": rep.out_of_range
            }).fillna(0).astype(int)
            st.dataframe(v, width="stretch")
            st.caption(f"Valid ranges from config: {CFG.valid_ranges}")
        with t2:
            st.markdown(
                "- unreadable timestamps dropped, rows sorted by time, duplicate timestamps removed\n"
                "- non-numeric and out-of-range values set to missing\n"
                "- gaps of up to 5 minutes filled by linear interpolation (time-series adaptation)\n"
                "- labels other than 0/1 dropped"
            )
            st.dataframe(clean.head(200), width="stretch", height=280)
        with t3:
            st.dataframe(clean[["Temperature", "Humidity", "Light", "CO2", "HumidityRatio"]].describe().round(2), width="stretch")
            if "Occupancy" in clean:
                st.write("Mean sensor value by class")
                st.dataframe(clean.groupby("Occupancy")[["Temperature", "Humidity", "Light", "CO2"]].mean().round(1).rename(index={0: "Empty", 1: "Occupied"}))
        with t4:
            if "Occupancy" in clean:
                a, b = st.columns(2)
                with a:
                    fig(viz.plot_class_balance(clean))
                with b:
                    fig(viz.plot_hourly_profile(clean))
                fig(viz.plot_distributions(clean))
                fig(viz.plot_correlation(clean))
            fig(viz.plot_timeseries(clean, title="Sensor time series"))
        with t5:
            feats = result["features"]
            st.write(f"Engineered **{feats.shape[1] - clean.shape[1]}** features: rolling means, rates of change, CO₂ slope, hour-of-day (sin/cos), weekend flag.")
            st.dataframe(feats.head(50), width="stretch", height=240)
            a, b = st.columns(2)
            a.download_button("⬇️ Download cleaned + engineered CSV", feats.to_csv(index=False), "clean_features.csv", "text/csv")
            b.download_button("⬇️ Download pipeline summary (JSON)", json.dumps(s, indent=2, default=str), "pipeline_summary.json", "application/json")

# ============================================================================= AI MODEL
elif page == "AI model":
    hero("AI model & evaluation", "Binary classification: is the room occupied this minute?")
    model = get_model()
    m = load_metrics()
    figs = CFG.path("paths.figures_dir")
    if m is None:
        st.warning("metrics.json not found; run `python scripts/run_pipeline.py`.")
    else:
        st.markdown(
            f"<span class='tag'>Selected: {m['selected_model']}</span>"
            f"<span class='tag'>{len(m['features'])} features</span>"
            f"<span class='tag'>Time-ordered 5-fold CV</span><span class='tag'>2 held-out periods</span>",
            unsafe_allow_html=True,
        )
        st.subheader("Model comparison")
        comp = pd.DataFrame(m["comparison"]).set_index("model").drop(columns="key")
        show = comp[[c for c in comp.columns if c.endswith(("_f1", "_accuracy", "_roc_auc"))]]
        st.dataframe(show.style.format("{:.3f}").highlight_max(axis=0, color="#dbeafe"), width="stretch")
        st.caption("Selection uses cross-validated F1 on the training period only; the test periods are never used to choose.")
        a, b = st.columns(2)
        for col, name in zip((a, b), ("test_door_closed", "test_door_open")):
            with col:
                p = figs / f"confusion_{name}.png"
                if p.exists():
                    st.image(str(p), caption=f"Confusion matrix · {name}")
        a, b = st.columns(2)
        with a:
            if (figs / "roc.png").exists():
                st.image(str(figs / "roc.png"))
        with b:
            fig(viz.plot_importance(model.feature_importance()))
        if (figs / "prediction_timeline.png").exists():
            st.image(str(figs / "prediction_timeline.png"), caption="Two held-out days: actual (blue area) vs. predicted (red line)")

        st.subheader("Ablation: no light sensor")
        st.dataframe(pd.DataFrame(m["ablation_no_light"]).set_index("model")[["test_door_closed_f1", "test_door_open_f1"]].round(3))
        st.caption("Light is the strongest signal. Without it, F1 drops, mainly in period B where the door was open and CO₂ mixes with the corridor.")

        err_p = CFG.path("paths.output_dir") / "error_analysis.csv"
        if err_p.exists():
            st.subheader("Most confident mistakes")
            st.dataframe(pd.read_csv(err_p), width="stretch", height=260)

    with st.expander("Retrain the model"):
        st.write("Runs the full pipeline (≈40 s) and overwrites the saved model, metrics and figures.")
        if st.button("Retrain now", type="primary"):
            with st.spinner("Training..."):
                sys.path.insert(0, str(ROOT / "scripts"))
                from run_pipeline import main as run_main

                run_main([])
                get_model.clear()
            st.success("Model retrained.")
            st.rerun()

# ============================================================================= PREDICT
elif page == "Predict occupancy":
    hero("Predict occupancy", "Upload sensor readings or enter a single reading")
    model = get_model()
    tab_file, tab_manual = st.tabs(["📄 Upload a sensor file", "🎛️ Single reading"])
    with tab_file:
        use_sample = st.checkbox("Use the bundled sample (12 hours of held-out readings)", value=True)
        up = None if use_sample else st.file_uploader("Sensor CSV", type=["csv", "txt"], key="pred_up")
        data = (CFG.root / "data/sample/sample_sensor_readings.csv").read_bytes() if use_sample else (up.getvalue() if up else None)
        if data is not None:
            try:
                res = run_pipeline(data, CFG, require_target=False)
                feats = res["features"]
                prob = model.predict_proba(feats)
                feats = feats.assign(probability=prob.round(3), predicted=(prob >= model.threshold).astype(int))
                c1, c2, c3 = st.columns(3)
                c1.metric("Readings", f"{len(feats):,}")
                c2.metric("Predicted occupied", f"{feats['predicted'].mean():.1%}")
                if "Occupancy" in feats:
                    c3.metric("Accuracy vs. labels in file", f"{(feats['predicted'] == feats['Occupancy']).mean():.1%}")
                fig(viz.plot_timeseries(feats, pred=feats["predicted"].values, title="Readings and predictions"))
                st.download_button("⬇️ Download predictions", feats.to_csv(index=False), "predictions.csv", "text/csv")
                for w in res["report"].warnings:
                    st.warning(w)
            except DataValidationError as exc:
                st.error(f"❌ Cannot use this file: {exc}")
    with tab_manual:
        with st.form("manual"):
            c1, c2, c3 = st.columns(3)
            temp = c1.number_input("Temperature (°C)", 10.0, 40.0, 21.5, 0.1)
            hum = c1.number_input("Relative humidity (%)", 0.0, 100.0, 27.0, 0.5)
            light = c2.number_input("Light (lux)", 0.0, 2000.0, 420.0, 10.0)
            co2 = c2.number_input("CO₂ (ppm)", 300.0, 5000.0, 750.0, 10.0)
            when = c3.time_input("Time of day", dt.time(11, 0))
            weekday = c3.selectbox("Day", ["Weekday", "Weekend"])
            submitted = st.form_submit_button("Predict", type="primary")
        if submitted:
            # humidity ratio from temperature and RH (Magnus formula), as in the original dataset
            p_ws = 6.112 * np.exp(17.62 * temp / (243.12 + temp))
            hr = 0.622 * (hum / 100 * p_ws) / (1013.25 - hum / 100 * p_ws)
            day = "2015-02-10" if weekday == "Weekday" else "2015-02-08"
            row = pd.DataFrame([{"date": f"{day} {when.strftime('%H:%M')}:00", "Temperature": temp, "Humidity": hum,
                                 "Light": light, "CO2": co2, "HumidityRatio": hr}])
            res = run_pipeline(row.to_csv(index=False).encode(), CFG, require_target=False)
            p = float(model.predict_proba(res["features"])[0])
            st.metric("Probability the room is occupied", f"{p:.1%}")
            st.progress(p)
            (st.success if p >= 0.5 else st.info)("Occupied" if p >= 0.5 else "Empty")
            st.caption("A single reading has no trend information (rates of change = 0), so file input is more reliable.")

# ============================================================================= CAMPUS AUDIT
elif page == "Smart campus audit":
    hero("Smart campus audit", "AI occupancy detection × CSC 305 room bookings")
    model = get_model()
    db = get_campus_db()
    lib = get_window_library()
    c1, c2, c3 = st.columns([2, 2, 2])
    date = c1.date_input("Day to audit", dt.date.today())
    no_show = c2.slider("Simulated no-show rate", 0.0, 0.8, 0.25, 0.05)
    walk_in = c3.slider("Simulated walk-in rate", 0.0, 0.5, 0.15, 0.05)
    date_s = date.isoformat()
    if len(get_bookings(db, date_s)) < 6:
        if st.button("➕ Add demo bookings for this day"):
            n = fill_demo_bookings(db, date_s)
            st.toast(f"Added {n} demo bookings")
            st.rerun()
    st.caption(
        "ℹ️ The campus has no sensors yet. Each room-slot gets a *real* two-hour window of held-out UCI readings, "
        "chosen reproducibly; booked slots are empty with the no-show probability, unbooked ones are used with the walk-in probability."
    )
    audit = audit_day(db, date_s, model, lib, CFG, no_show, walk_in, CFG.target)
    e = energy_impact(audit, CFG)
    k = st.columns(5)
    k[0].metric("Booked slots", e["booked_slots"])
    k[1].metric("Ghost bookings", e["ghost_bookings"], delta=f"{e['no_show_rate']:.0%} no-show", delta_color="inverse")
    k[2].metric("Unbooked use", e["unbooked_use"])
    k[3].metric("Wasted energy", f"{e['wasted_kwh']} kWh", delta=f"{e['wasted_cost_sar']} SAR", delta_color="off")
    k[4].metric("Detection accuracy", f"{detection_accuracy(audit):.0%}" if detection_accuracy(audit) is not None else "n/a")
    fig(viz.plot_campus_heatmap(audit))
    st.subheader("Action list")
    ghosts = audit[audit["status"] == "Ghost booking"][["room_code", "time_slot", "booked_by", "purpose", "predicted_occupied_share", "mean_co2"]]
    if ghosts.empty:
        st.success("No ghost bookings detected for this day.")
    else:
        st.write("Rooms booked but detected empty. Suggested action: release the slot after 15 minutes and switch HVAC to eco mode.")
        st.dataframe(ghosts, width="stretch", hide_index=True)
    st.download_button("⬇️ Download full audit (CSV)", audit.to_csv(index=False), f"campus_audit_{date_s}.csv", "text/csv")
    st.caption(f"Energy model: {CFG.get('campus.hvac_lighting_kw_per_room')} kW per room × {CFG.get('campus.slot_hours')} h per slot; "
               f"≈ {e['wasted_co2_kg']} kg CO₂ for this day.")

# ============================================================================= BOOKINGS
elif page == "Bookings & NL search":
    hero("Bookings & natural-language search", "The CSC 305 booking engine, now on the web")
    sys.path.insert(0, str(ROOT / "src"))
    from campus_core import HardwareAndMLEngine, NL2SQLEngine

    db = get_campus_db()
    t1, t2, t3 = st.tabs(["📅 Book a room", "💬 Ask in plain English", "🧠 Hardware matcher"])
    rooms = pd.DataFrame(db.execute_readonly_sql("SELECT facility_id, room_code, facility_name, capacity, gpu_model, display_panel FROM facilities"))
    users = pd.DataFrame(db.execute_readonly_sql("SELECT user_id, full_name, role FROM users"))
    with t1:
        with st.form("book"):
            c1, c2 = st.columns(2)
            room = c1.selectbox("Room", rooms["room_code"] + " · " + rooms["facility_name"])
            user = c2.selectbox("Booked by", users["full_name"] + " (" + users["role"] + ")")
            day = c1.date_input("Date", dt.date.today(), key="bk_date")
            slot = c2.selectbox("Time slot", TIME_SLOTS)
            purpose = st.text_input("Purpose", "Study session")
            go = st.form_submit_button("Book", type="primary")
        if go:
            if day < dt.date.today():
                st.error("Bookings cannot be made in the past.")
            else:
                fid = int(rooms.loc[(rooms["room_code"] + " · " + rooms["facility_name"]) == room, "facility_id"].iloc[0])
                uid = int(users.loc[(users["full_name"] + " (" + users["role"] + ")") == user, "user_id"].iloc[0])
                ok, msg = db.create_booking(fid, uid, day.isoformat(), slot, purpose)
                (st.success if ok else st.error)(msg)
        st.dataframe(get_bookings(db, dt.date.today().isoformat()), width="stretch", hide_index=True)
    with t2:
        q = st.text_input("Question", "Show me labs with at least 16GB VRAM and IPS displays")
        if st.button("Search"):
            try:
                sql, explanation, rows = NL2SQLEngine(db).query(q)
                st.caption(explanation)
                st.code(" ".join(sql.split()), language="sql")
                st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
            except PermissionError as exc:
                st.error(f"Blocked: {exc}")
    with t3:
        c1, c2, c3 = st.columns(3)
        vram = c1.slider("Min GPU VRAM (GB)", 0, 24, 8)
        panel = c2.selectbox("Display panel", ["Any", "IPS", "OLED", "TN"])
        cap = c3.number_input("Min seats", 1, 60, 10)
        sw = st.text_input("Required software (comma-separated)", "Python")
        res = HardwareAndMLEngine(db).match_hardware(vram, panel, int(cap), sw)
        st.dataframe(pd.DataFrame(res)[["room_code", "facility_name", "match_score", "gpu_model", "gpu_vram_gb", "capacity"]] if res else pd.DataFrame(),
                     width="stretch", hide_index=True)
