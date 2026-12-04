// Build docs/ARTI303_Presentation.pptx (run: node scripts/build_slides.js)
const path = require("path");
const fs = require("fs");
const pptxgen = require("pptxgenjs");
const SKILL = process.env.PPTX_SKILL_DIR;
const ROOT = path.resolve(__dirname, "..");
const M = JSON.parse(fs.readFileSync(path.join(ROOT, "outputs/metrics.json")));
const CE = JSON.parse(fs.readFileSync(path.join(ROOT, "outputs/campus_evaluation.json")));
const FIG = (f) => path.join(ROOT, "docs/figures", f);

const THEME = {
  name: "Smart Campus", headFontFace: "Cambria", bodyFontFace: "Calibri",
  colors: { dk1: "0F2A2E", lt1: "FFFFFF", dk2: "0B4F55", lt2: "EEF6F5", accent1: "0E7C7B", accent2: "17BEBB",
            accent3: "F2A541", accent4: "D1495B", accent5: "5C6B73", accent6: "94C9A9", hlink: "0E7C7B", folHlink: "5C6B73" },
};
const pres = new pptxgen();
pres.layout = "LAYOUT_WIDE"; // 13.33 x 7.5
pres.theme = { headFontFace: THEME.headFontFace, bodyFontFace: THEME.bodyFontFace };
pres.title = "Smart Campus Occupancy Intelligence";
const C = pres.SchemeColor;

pres.defineSlideMaster({
  title: "DARK", background: { color: C.text2 },
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: 0.8, y: 2.2, w: 11.7, h: 1.6, fontSize: 44, bold: true, color: C.background1, valign: "bottom" }, text: "" } },
    { placeholder: { options: { name: "body", type: "body", x: 0.8, y: 3.9, w: 11.7, h: 1.4, fontSize: 20, color: C.background2, valign: "top" }, text: "" } },
  ],
});
pres.defineSlideMaster({
  title: "CONTENT", background: { color: C.background1 },
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: 0.6, y: 0.35, w: 12.1, h: 0.9, fontSize: 34, bold: true, color: C.text2, valign: "middle" }, text: "" } },
    { text: { text: "ARTI 303 · Smart Campus Occupancy Intelligence", options: { x: 0.6, y: 7.0, w: 8, h: 0.3, fontSize: 10, color: "5C6B73" } } },
  ],
  slideNumber: { x: 12.2, y: 7.0, w: 0.6, h: 0.3, fontSize: 10, color: "5C6B73" },
});

function slide(title, section) {
  const s = pres.addSlide({ masterName: "CONTENT", sectionTitle: section });
  s.addText(title, { placeholder: "title" });
  return s;
}
function card(s, x, y, w, h, head, body, name) {
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y, w, h, rectRadius: 0.12, fill: { color: C.background2 }, line: { color: C.background2 }, objectName: name });
  s.addText([{ text: head, options: { bold: true, fontSize: 18, color: C.accent1, breakLine: true } },
             { text: body, options: { fontSize: 14, color: C.text1 } }],
            { x: x + 0.2, y: y + 0.15, w: w - 0.4, h: h - 0.3, valign: "top", isTextBox: true, paraSpaceAfter: 6, objectName: name + " text" });
}
function stat(s, x, y, value, label, name) {
  s.addText(value, { x, y, w: 2.9, h: 0.9, fontSize: 40, bold: true, color: C.accent1, fontFace: "Cambria", isTextBox: true, margin: 0, objectName: name });
  s.addText(label, { x, y: y + 0.9, w: 2.9, h: 0.6, fontSize: 13, color: C.accent5, isTextBox: true, margin: 0, objectName: name + " label" });
}
const pct = (v) => (v * 100).toFixed(1) + "%";
const tc = M.test.test_door_closed.metrics, to = M.test.test_door_open.metrics;

// 1 title
pres.addSection({ title: "Introduction" });
let s = pres.addSlide({ masterName: "DARK", sectionTitle: "Introduction" });
s.addText("Smart Campus Occupancy Intelligence", { placeholder: "title" });
s.addText("AI room-occupancy detection joined with the CSC 305 Smart University Resource Optimizer\nARTI 303 Final Project · Sustainability", { placeholder: "body" });
s.addNotes("Introduce the team and the one-line idea: bookings say a room is reserved, sensors and AI tell us whether it is really used.");

// 2 problem
s = slide("Booked is not the same as used", "Introduction");
card(s, 0.6, 1.5, 3.9, 2.4, "Ghost bookings", "Rooms reserved and left empty block other students.", "card ghost");
card(s, 4.72, 1.5, 3.9, 2.4, "Wasted energy", "Lights and air-conditioning run in empty rooms.", "card energy");
card(s, 8.84, 1.5, 3.9, 2.4, "Blind spots", "Facilities teams cannot see real use, only the booking calendar.", "card blind");
s.addText([{ text: "Target users: ", options: { bold: true } }, { text: "facilities managers, timetabling staff, students and faculty." }],
          { x: 0.6, y: 4.3, w: 12.1, h: 0.5, fontSize: 16, color: C.text1, isTextBox: true });
s.addText([{ text: "Why AI: ", options: { bold: true } }, { text: "no single threshold works. CO2 lags people by minutes, light depends on daylight. A learned model combines all signals and their trends." }],
          { x: 0.6, y: 4.9, w: 12.1, h: 0.9, fontSize: 16, color: C.text1, isTextBox: true });

// 3 architecture
pres.addSection({ title: "Solution" });
s = slide("One pipeline from sensor file to campus decision", "Solution");
s.addImage({ path: FIG("architecture.png"), x: 0.9, y: 1.4, w: 11.5, h: 5.0, sizing: { type: "contain", w: 11.5, h: 5.0 }, altText: "Architecture diagram" });

// 4 dataset & workflow
s = slide("Public data and an eight-step workflow", "Solution");
card(s, 0.6, 1.5, 5.6, 4.9, "UCI Occupancy Detection",
     "20,560 one-minute readings, one office, Feb 2015\nTemperature, humidity, light, CO2, humidity ratio\nLabel: occupied / empty\nLicense CC BY 4.0 · no personal data\nTrain Feb 4-10 · Test A (door closed) · Test B (door open)", "card data");
const steps = ["Load", "Validate", "Clean", "Explore", "Visualize", "Transform", "Export", "Summary"];
steps.forEach((t, i) => {
  const y = 1.5 + i * 0.6;
  s.addShape(pres.shapes.OVAL, { x: 6.7, y, w: 0.45, h: 0.45, fill: { color: C.accent1 }, line: { color: C.accent1 }, objectName: "step dot " + (i + 1) });
  s.addText(String(i + 1), { x: 6.7, y, w: 0.45, h: 0.45, fontSize: 13, bold: true, color: C.background1, align: "center", valign: "middle", margin: 0, isTextBox: true });
  s.addText(t, { x: 7.35, y, w: 1.8, h: 0.45, fontSize: 16, bold: true, color: C.text2, valign: "middle", margin: 0, isTextBox: true });
});
s.addText("Range checks from config · 5-minute gap interpolation · backward-looking rolling features · hour of day as sin/cos · CSV and JSON exports",
          { x: 9.3, y: 1.5, w: 3.5, h: 4.6, fontSize: 14, color: C.accent5, valign: "top", isTextBox: true });

// 5 EDA
s = slide("Light and CO2 separate the classes", "Solution");
s.addImage({ path: FIG("distributions.png"), x: 0.6, y: 1.4, w: 12.1, h: 3.0, sizing: { type: "contain", w: 12.1, h: 3.0 }, altText: "Sensor distributions" });
s.addImage({ path: FIG("hourly_profile.png"), x: 0.6, y: 4.5, w: 5.5, h: 2.4, sizing: { type: "contain", w: 5.5, h: 2.4 }, altText: "Hourly profile" });
s.addText("21% of training minutes are occupied, only during office hours. Correlation with occupancy: light 0.91, CO2 0.71.",
          { x: 6.6, y: 4.8, w: 6.1, h: 1.6, fontSize: 16, color: C.text1, isTextBox: true });

// 6 AI results (native chart)
pres.addSection({ title: "Results" });
s = slide("Random Forest beats the baseline on unseen days", "Results");
const comp = M.comparison;
s.addChart(pres.charts.BAR, [
  { name: "Test A F1", labels: comp.map((r) => r.model.replace("Majority-class ", "")), values: comp.map((r) => r.test_door_closed_f1) },
  { name: "Test B F1", labels: comp.map((r) => r.model.replace("Majority-class ", "")), values: comp.map((r) => r.test_door_open_f1) },
], { x: 0.6, y: 1.4, w: 7.4, h: 5.3, barDir: "col", chartColors: [THEME.colors.accent1, THEME.colors.accent3],
     showValue: true, dataLabelPosition: "outEnd", dataLabelFormatCode: "0.00", dataLabelFontSize: 10, dataLabelFontFace: "+mn-lt",
     valAxisMinVal: 0, valAxisMaxVal: 1.1, valAxisHidden: true, valGridLine: { style: "none" }, catGridLine: { style: "none" },
     catAxisLabelFontSize: 11, catAxisLabelFontFace: "+mn-lt", catAxisLabelColor: "5C6B73",
     showLegend: true, legendPos: "b", legendFontSize: 11, legendFontFace: "+mn-lt", showTitle: true, title: "F1 on held-out periods",
     titleFontSize: 14, titleFontFace: "+mn-lt", titleColor: THEME.colors.dk2 });
stat(s, 8.6, 1.5, pct(tc.accuracy), "accuracy, test A (door closed)", "stat acc A");
stat(s, 8.6, 3.1, pct(to.accuracy), "accuracy, test B (door open)", "stat acc B");
stat(s, 8.6, 4.7, to.roc_auc.toFixed(3), "ROC AUC, test B", "stat auc");
s.addNotes("Selection used time-ordered 5-fold CV on the training week only. Logistic Regression is slightly better on the test periods; we kept the fixed rule and report it as a finding.");

// 7 evaluation evidence
s = slide("What the model gets right and wrong", "Results");
s.addImage({ path: FIG("confusion_test_door_open.png"), x: 0.6, y: 1.4, w: 3.9, h: 3.4, sizing: { type: "contain", w: 3.9, h: 3.4 }, altText: "Confusion matrix" });
s.addImage({ path: FIG("feature_importance.png"), x: 4.7, y: 1.4, w: 4.4, h: 3.4, sizing: { type: "contain", w: 4.4, h: 3.4 }, altText: "Feature importance" });
const ab = M.ablation_no_light[0];
card(s, 9.4, 1.4, 3.3, 5.3, "Ablation and errors",
     `Without the light sensor, F1 on test B drops from ${to.f1.toFixed(2)} to ${ab.test_door_open_f1.toFixed(2)}.\n\nTop mistakes: light left on after people leave, and the first minutes after arrival before CO2 rises.`, "card ablation");
s.addText("Light is the strongest signal, CO2 and its rolling mean follow.", { x: 0.6, y: 5.1, w: 8.5, h: 0.8, fontSize: 16, color: C.text1, isTextBox: true });

// 8 campus audit
s = slide("Merged with CSC 305: the campus audit", "Results");
s.addImage({ path: FIG("shot_05_campus_audit.png"), x: 0.6, y: 1.4, w: 7.6, h: 5.4, sizing: { type: "contain", w: 7.6, h: 5.4 }, altText: "Campus audit screenshot" });
stat(s, 8.8, 1.5, String(CE.mean_per_day.ghost_bookings), "ghost bookings per day (simulated)", "stat ghosts");
stat(s, 8.8, 3.1, CE.mean_per_day.wasted_kwh + " kWh", "wasted per day, ≈ " + CE.mean_per_day.wasted_co2_kg + " kg CO2", "stat kwh");
stat(s, 8.8, 4.7, Math.round(CE.ghost_booking_recall * 100) + "%", "ghost bookings found over " + CE.days + " days", "stat recall");

// 9 demo
s = slide("Live demo: six Streamlit pages", "Results");
const pages = [["Overview", "Problem, users, metrics"], ["Data workflow", "Upload, validate, clean, charts, export"], ["AI model", "Comparison, ROC, ablation, retrain"],
               ["Predict", "Sensor file or single reading"], ["Campus audit", "Bookings vs. detected use"], ["Bookings & NL search", "CSC 305 engine on the web"]];
pages.forEach((p, i) => card(s, 0.6 + (i % 3) * 4.12, 1.5 + Math.floor(i / 3) * 2.5, 3.9, 2.2, p[0], p[1], "card page " + (i + 1)));
s.addNotes("Demo path: upload dirty_sample.csv to show validation, invalid_sample.csv to show graceful rejection, then the campus audit with demo bookings.");

// 10 limitations
pres.addSection({ title: "Wrap-up" });
s = slide("Limitations", "Wrap-up");
card(s, 0.6, 1.5, 5.9, 2.4, "Data", "One office, three winter weeks in Belgium. A Saudi campus needs local retraining.", "card lim data");
card(s, 6.8, 1.5, 5.9, 2.4, "Simulation", "No campus sensors yet: the audit replays real held-out readings per room and slot.", "card lim sim");
card(s, 0.6, 4.2, 5.9, 2.4, "Energy model", "Fixed assumptions: 3.5 kW per room, 0.18 SAR/kWh, 0.57 kg CO2/kWh.", "card lim energy");
card(s, 6.8, 4.2, 5.9, 2.4, "Scope", "Occupied or empty only, not head count. NL search is rule-based.", "card lim scope");

// 11 team
s = slide("Team contributions", "Wrap-up");
const team = [["Hassan Adnan ALHashim", "Lead, integration, Streamlit app"], ["Anas Almaghshi", "Booking DB, campus audit join"], ["Mishary Al-Khalb", "NL search page, AI usage report"],
              ["Hilan Alajmi", "Model training and evaluation"], ["Turki Al Sugair", "UI design, visualizations"], ["Salman Al Safwan", "Validation, tests, docs"]];
team.forEach((t, i) => card(s, 0.6 + (i % 3) * 4.12, 1.5 + Math.floor(i / 3) * 2.5, 3.9, 2.2, t[0], t[1], "card team " + (i + 1)));

// 12 close
s = pres.addSlide({ masterName: "DARK", sectionTitle: "Wrap-up" });
s.addText("From reserved to really used", { placeholder: "title" });
s.addText("Next: pilot sensors in two CCSIT labs, retrain on local data, auto-release ghost bookings\nRepository: github.com/HassanAH02/CSC-305 · arti303_project/", { placeholder: "body" });

(async () => {
  const out = path.join(ROOT, "docs/ARTI303_Presentation.pptx");
  await pres.writeFile({ fileName: out });
  if (SKILL) { const { applyTheme } = require(path.join(SKILL, "scripts/apply_theme.js")); await applyTheme(out, THEME); }
  console.log(out);
})();
