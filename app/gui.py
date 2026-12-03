"""Desktop GUI (Owner: Turki Al Sugair). Tkinter / ttk, stdlib only."""

import datetime
from typing import Any, Dict, Optional

from .database import TIME_SLOTS, ResourceDatabase, default_db_path
from .matcher import HardwareAndMLEngine
from .nl2sql import NL2SQLEngine

def launch_desktop_gui(db_path: Optional[str] = None) -> None:
    """Opens the desktop window. ``db_path`` defaults to :func:`default_db_path`."""
    import tkinter as tk
    from tkinter import messagebox, ttk

    db = ResourceDatabase(db_path or default_db_path())
    nl2sql = NL2SQLEngine(db)
    ml_engine = HardwareAndMLEngine(db)

    root = tk.Tk()
    root.title("Smart University Resource Optimizer — IAU CCSIT (Group 5MA2 - Team 6)")
    root.geometry("1180x760")
    root.configure(bg="#F0F4F8")

    style = ttk.Style()
    try:
        style.theme_use("clam")
    except Exception:
        pass
    style.configure("Treeview.Heading", font=("Calibri", 10, "bold"), background="#1B365D", foreground="white")
    style.configure("Treeview", font=("Calibri", 10), rowheight=26)
    style.configure("TNotebook.Tab", font=("Calibri", 11, "bold"), padding=[14, 6])

    # Top Header Banner & RBAC Selector
    header_frame = tk.Frame(root, bg="#1B365D", padx=18, pady=12)
    header_frame.pack(fill=tk.X)

    tk.Label(
        header_frame,
        text="Smart University Resource Optimizer",
        font=("Calibri", 18, "bold"),
        bg="#1B365D",
        fg="white",
    ).pack(side=tk.LEFT)

    tk.Label(
        header_frame,
        text="   |   AI-Driven NL2SQL & Lab Scheduling (Group 5MA2 - Team 6)",
        font=("Calibri", 11),
        bg="#1B365D",
        fg="#CBD5E1",
    ).pack(side=tk.LEFT)

    users = db.execute_readonly_sql("SELECT user_id, username, full_name, role FROM users ORDER BY user_id")
    user_options = [f"{u['user_id']}: {u['full_name']} [{u['role']}]" for u in users]
    current_user_var = tk.StringVar(value=user_options[0])

    rbac_frame = tk.Frame(header_frame, bg="#1B365D")
    rbac_frame.pack(side=tk.RIGHT)
    tk.Label(rbac_frame, text="Active RBAC Profile: ", font=("Calibri", 10, "bold"), bg="#1B365D", fg="white").pack(side=tk.LEFT)
    user_combo = ttk.Combobox(rbac_frame, textvariable=current_user_var, values=user_options, state="readonly", width=36)
    user_combo.pack(side=tk.LEFT)

    def get_active_user() -> Dict[str, Any]:
        uid = int(current_user_var.get().split(":")[0])
        for u in users:
            if u["user_id"] == uid:
                return u
        return users[0]

    # Main Tabbed Notebook
    notebook = ttk.Notebook(root)
    notebook.pack(fill=tk.BOTH, expand=True, padx=14, pady=12)

    # -------------------------------------------------------------------------
    # TAB 1: Conversational AI Search (NL2SQL)
    # -------------------------------------------------------------------------
    tab_nl2sql = tk.Frame(notebook, bg="white", padx=14, pady=14)
    notebook.add(tab_nl2sql, text="1. AI Natural Language Search (NL2SQL)")

    prompt_frame = tk.Frame(tab_nl2sql, bg="white")
    prompt_frame.pack(fill=tk.X, pady=(0, 8))
    tk.Label(
        prompt_frame,
        text="Ask in Plain English (e.g., 'Show labs with at least 16GB VRAM and IPS displays' or 'Show active bookings'):",
        font=("Calibri", 11, "bold"),
        bg="white",
        fg="#1B365D",
    ).pack(anchor=tk.W)

    search_bar_frame = tk.Frame(prompt_frame, bg="white")
    search_bar_frame.pack(fill=tk.X, pady=6)
    nl_entry = tk.Entry(search_bar_frame, font=("Calibri", 11), relief=tk.SOLID, bd=1)
    nl_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=5, padx=(0, 8))
    nl_entry.insert(0, "Show me labs with at least 16GB VRAM and IPS displays")

    sql_display = tk.Label(
        tab_nl2sql,
        text="Generated SQL: (Click 'Run NL2SQL Query' to translate and execute)",
        font=("Consolas", 9),
        bg="#F8FAFC",
        fg="#0F172A",
        anchor=tk.W,
        justify=tk.LEFT,
        padx=10,
        pady=6,
        relief=tk.SOLID,
        bd=1,
    )
    sql_display.pack(fill=tk.X, pady=(0, 8))

    nl_tree = ttk.Treeview(tab_nl2sql, show="headings", height=14)
    nl_tree.pack(fill=tk.BOTH, expand=True)

    def execute_nl2sql_ui() -> None:
        query_text = nl_entry.get().strip()
        if not query_text:
            return
        try:
            sql, exp, rows = nl2sql.query(query_text)
            clean_sql = " ".join(sql.split())
            sql_display.config(text=f"AI Translation ({exp}):\n{clean_sql}", fg="#0F172A")
            nl_tree.delete(*nl_tree.get_children())
            if not rows:
                nl_tree["columns"] = ("Result",)
                nl_tree.heading("Result", text="Result")
                nl_tree.insert("", tk.END, values=("No matching records found for query.",))
                return
            cols = list(rows[0].keys())
            nl_tree["columns"] = cols
            for c in cols:
                nl_tree.heading(c, text=c.upper())
                nl_tree.column(c, width=max(90, int(1050 / len(cols))), anchor=tk.W)
            for r in rows:
                nl_tree.insert("", tk.END, values=[r[c] for c in cols])
        except Exception as exc:
            sql_display.config(text=f"NL2SQL Security / Validation Alert: {exc}", fg="#DC2626")
            messagebox.showwarning("NL2SQL Guardrail", str(exc))

    tk.Button(
        search_bar_frame,
        text="Run NL2SQL Query",
        command=execute_nl2sql_ui,
        bg="#1B365D",
        fg="white",
        font=("Calibri", 10, "bold"),
        padx=14,
        pady=5,
    ).pack(side=tk.LEFT)

    # -------------------------------------------------------------------------
    # TAB 2: Real-Time Availability Timetable & Conflict-Free Booking
    # -------------------------------------------------------------------------
    tab_booking = tk.Frame(notebook, bg="white", padx=14, pady=14)
    notebook.add(tab_booking, text="2. Timetable & Conflict-Free Booking")

    form_frame = tk.LabelFrame(
        tab_booking, text="Reserve Facility (ACID Concurrency Lock Enabled)", font=("Calibri", 11, "bold"), bg="white", fg="#1B365D", padx=12, pady=10
    )
    form_frame.pack(fill=tk.X, pady=(0, 10))

    fac_list = db.execute_readonly_sql("SELECT facility_id, room_code, facility_name, gpu_model, gpu_vram_gb FROM facilities ORDER BY room_code")
    fac_options = [f"{f['facility_id']}: {f['room_code']} - {f['facility_name']} ({f['gpu_model']} {f['gpu_vram_gb']}GB)" for f in fac_list]

    tk.Label(form_frame, text="Facility:", bg="white", font=("Calibri", 10, "bold")).grid(row=0, column=0, sticky=tk.W, padx=4, pady=4)
    fac_var = tk.StringVar(value=fac_options[0])
    ttk.Combobox(form_frame, textvariable=fac_var, values=fac_options, state="readonly", width=48).grid(row=0, column=1, padx=6, pady=4)

    tk.Label(form_frame, text="Date (YYYY-MM-DD):", bg="white", font=("Calibri", 10, "bold")).grid(row=0, column=2, sticky=tk.W, padx=4, pady=4)
    date_var = tk.StringVar(value=datetime.date.today().isoformat())
    tk.Entry(form_frame, textvariable=date_var, width=15, font=("Calibri", 10)).grid(row=0, column=3, padx=6, pady=4)

    tk.Label(form_frame, text="Time Slot:", bg="white", font=("Calibri", 10, "bold")).grid(row=1, column=0, sticky=tk.W, padx=4, pady=4)
    slot_var = tk.StringVar(value=TIME_SLOTS[1])
    ttk.Combobox(form_frame, textvariable=slot_var, values=TIME_SLOTS, state="readonly", width=22).grid(row=1, column=1, sticky=tk.W, padx=6, pady=4)

    tk.Label(form_frame, text="Course / Purpose:", bg="white", font=("Calibri", 10, "bold")).grid(row=1, column=2, sticky=tk.W, padx=4, pady=4)
    purpose_var = tk.StringVar(value="CSC 305 Software Engineering Lab Session")
    tk.Entry(form_frame, textvariable=purpose_var, width=32, font=("Calibri", 10)).grid(row=1, column=3, padx=6, pady=4)

    booking_tree = ttk.Treeview(
        tab_booking,
        columns=("ID", "Room", "Facility Name", "Booked By", "Role", "Date", "Time Slot", "Purpose", "Status"),
        show="headings",
        height=12,
    )
    for col, w in [
        ("ID", 45), ("Room", 85), ("Facility Name", 180), ("Booked By", 160),
        ("Role", 95), ("Date", 95), ("Time Slot", 110), ("Purpose", 220), ("Status", 85)
    ]:
        booking_tree.heading(col, text=col)
        booking_tree.column(col, width=w, anchor=tk.W)
    booking_tree.pack(fill=tk.BOTH, expand=True)

    def refresh_bookings_ui() -> None:
        booking_tree.delete(*booking_tree.get_children())
        rows = db.execute_readonly_sql(
            """SELECT b.booking_id, f.room_code, f.facility_name, u.full_name, u.role,
                      b.booking_date, b.time_slot, b.purpose, b.status
               FROM bookings b
               JOIN facilities f ON b.facility_id = f.facility_id
               JOIN users u ON b.user_id = u.user_id
               ORDER BY b.booking_id DESC"""
        )
        for r in rows:
            booking_tree.insert(
                "", tk.END,
                values=(
                    r["booking_id"], r["room_code"], r["facility_name"], r["full_name"],
                    r["role"], r["booking_date"], r["time_slot"], r["purpose"], r["status"]
                ),
            )

    def submit_booking_ui() -> None:
        user = get_active_user()
        fac_id = int(fac_var.get().split(":")[0])
        ok, msg = db.create_booking(fac_id, user["user_id"], date_var.get().strip(), slot_var.get(), purpose_var.get())
        refresh_bookings_ui()
        refresh_audit_ui()
        if ok:
            messagebox.showinfo("Reservation Confirmed", msg)
        else:
            messagebox.showerror("Double-Booking Prevented", msg)

    def cancel_selected_ui() -> None:
        sel = booking_tree.selection()
        if not sel:
            messagebox.showinfo("Select Booking", "Please select a reservation row to cancel.")
            return
        b_id = int(booking_tree.item(sel[0], "values")[0])
        user = get_active_user()
        ok, msg = db.cancel_booking(b_id, user["user_id"], user["role"])
        refresh_bookings_ui()
        refresh_audit_ui()
        if ok:
            messagebox.showinfo("Booking Cancelled", msg)
        else:
            messagebox.showwarning("RBAC / Cancellation Alert", msg)

    btn_frame = tk.Frame(form_frame, bg="white")
    btn_frame.grid(row=0, column=4, rowspan=2, padx=12)
    tk.Button(btn_frame, text="Reserve Slot", command=submit_booking_ui, bg="#0D9488", fg="white", font=("Calibri", 10, "bold"), width=16, pady=4).pack(pady=2)
    tk.Button(btn_frame, text="Cancel Selected", command=cancel_selected_ui, bg="#DC2626", fg="white", font=("Calibri", 10, "bold"), width=16, pady=4).pack(pady=2)

    # -------------------------------------------------------------------------
    # TAB 3: Intelligent Hardware Matcher & ML Peak Forecaster
    # -------------------------------------------------------------------------
    tab_ml = tk.Frame(notebook, bg="white", padx=14, pady=14)
    notebook.add(tab_ml, text="3. Hardware Matcher & ML Peak Forecaster")

    hw_frame = tk.LabelFrame(tab_ml, text="Multi-Criteria Hardware Matcher (GPU VRAM / Display Panel)", font=("Calibri", 11, "bold"), bg="white", fg="#1B365D", padx=10, pady=8)
    hw_frame.pack(fill=tk.X, pady=(0, 10))

    tk.Label(hw_frame, text="Min GPU VRAM (GB):", bg="white", font=("Calibri", 10, "bold")).grid(row=0, column=0, padx=4, pady=4)
    vram_var = tk.StringVar(value="12")
    ttk.Combobox(hw_frame, textvariable=vram_var, values=["4", "6", "8", "12", "16", "24"], width=8, state="readonly").grid(row=0, column=1, padx=4, pady=4)

    tk.Label(hw_frame, text="Display Panel:", bg="white", font=("Calibri", 10, "bold")).grid(row=0, column=2, padx=4, pady=4)
    panel_var = tk.StringVar(value="IPS")
    ttk.Combobox(hw_frame, textvariable=panel_var, values=["Any", "IPS", "OLED", "TN"], width=10, state="readonly").grid(row=0, column=3, padx=4, pady=4)

    tk.Label(hw_frame, text="Required Software:", bg="white", font=("Calibri", 10, "bold")).grid(row=0, column=4, padx=4, pady=4)
    sw_var = tk.StringVar(value="Python")
    tk.Entry(hw_frame, textvariable=sw_var, width=20, font=("Calibri", 10)).grid(row=0, column=5, padx=4, pady=4)

    hw_tree = ttk.Treeview(
        tab_ml,
        columns=("Score", "Room", "Name", "GPU Model", "VRAM (GB)", "Panel", "RAM (GB)", "Capacity", "Software"),
        show="headings",
        height=6,
    )
    for col, w in [
        ("Score", 75), ("Room", 85), ("Name", 175), ("GPU Model", 130),
        ("VRAM (GB)", 85), ("Panel", 70), ("RAM (GB)", 80), ("Capacity", 75), ("Software", 290)
    ]:
        hw_tree.heading(col, text=col)
        hw_tree.column(col, width=w, anchor=tk.W)
    hw_tree.pack(fill=tk.X, pady=(0, 10))

    def run_hw_matcher_ui() -> None:
        hw_tree.delete(*hw_tree.get_children())
        results = ml_engine.match_hardware(
            min_vram_gb=int(vram_var.get()),
            preferred_panel=panel_var.get(),
            min_capacity=1,
            required_software=sw_var.get(),
        )
        for r in results:
            hw_tree.insert(
                "", tk.END,
                values=(
                    f"{r['match_score']} / 100", r["room_code"], r["facility_name"],
                    r["gpu_model"], r["gpu_vram_gb"], r["display_panel"],
                    r["ram_gb"], r["capacity"], r["installed_software"]
                ),
            )

    tk.Button(hw_frame, text="Match Hardware", command=run_hw_matcher_ui, bg="#2B6CB0", fg="white", font=("Calibri", 10, "bold"), padx=12).grid(row=0, column=6, padx=10)

    ml_frame = tk.LabelFrame(tab_ml, text="Machine Learning Peak Lab Utilization Forecaster", font=("Calibri", 11, "bold"), bg="white", fg="#1B365D", padx=10, pady=8)
    ml_frame.pack(fill=tk.BOTH, expand=True)

    ml_tree = ttk.Treeview(
        ml_frame,
        columns=("Time Slot", "Active Reservations", "Predicted Peak Load (%)", "AI Scheduling Recommendation"),
        show="headings",
        height=6,
    )
    for col, w in [("Time Slot", 140), ("Active Reservations", 160), ("Predicted Peak Load (%)", 180), ("AI Scheduling Recommendation", 480)]:
        ml_tree.heading(col, text=col)
        ml_tree.column(col, width=w, anchor=tk.W)
    ml_tree.pack(fill=tk.BOTH, expand=True)

    def refresh_ml_forecast_ui() -> None:
        ml_tree.delete(*ml_tree.get_children())
        for f in ml_engine.forecast_peak_utilization(date_var.get().strip()):
            ml_tree.insert(
                "", tk.END,
                values=(f["time_slot"], f["active_bookings"], f"{f['predicted_utilization_pct']}%", f["status_recommendation"]),
            )

    # -------------------------------------------------------------------------
    # TAB 4: SQL Trigger Audit Logs & System Analytics
    # -------------------------------------------------------------------------
    tab_audit = tk.Frame(notebook, bg="white", padx=14, pady=14)
    notebook.add(tab_audit, text="4. SQL Trigger Audit Logs (Admin)")

    audit_tree = ttk.Treeview(
        tab_audit,
        columns=("Log ID", "Event Type", "Booking ID", "Facility ID", "User ID", "Audit Details", "Timestamp"),
        show="headings",
        height=16,
    )
    for col, w in [
        ("Log ID", 65), ("Event Type", 150), ("Booking ID", 85), ("Facility ID", 85),
        ("User ID", 75), ("Audit Details", 430), ("Timestamp", 150)
    ]:
        audit_tree.heading(col, text=col)
        audit_tree.column(col, width=w, anchor=tk.W)
    audit_tree.pack(fill=tk.BOTH, expand=True)

    def refresh_audit_ui() -> None:
        audit_tree.delete(*audit_tree.get_children())
        for row in db.execute_readonly_sql("SELECT * FROM audit_logs ORDER BY log_id DESC"):
            audit_tree.insert(
                "", tk.END,
                values=(row["log_id"], row["event_type"], row["booking_id"], row["facility_id"], row["user_id"], row["details"], row["logged_at"]),
            )

    # Populate initial views
    execute_nl2sql_ui()
    refresh_bookings_ui()
    run_hw_matcher_ui()
    refresh_ml_forecast_ui()
    refresh_audit_ui()

    root.mainloop()
