"""Courses & Terms page: Blackboard courses, the two-term calendar and room timetables."""

from __future__ import annotations

import datetime
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any, Dict, List, Optional

from . import gui as ui
from .academics import (
    DAY_NAMES, TEACHING_DAYS, AcademicError, AcademicPermissionError, AcademicService, week_of_term,
)
from .blackboard import SAMPLE_URL, BlackboardClient, BlackboardConfig, BlackboardError, sample_transport

SOURCES = ("Sample catalogue (offline)", "Live Blackboard Learn server")


class CoursesPage(ui.Page):
    title = "Courses & Terms"
    subtitle = ("Course sections from Blackboard, scheduled into every room for each term. "
                "Time without classes stays open for study bookings.")

    def __init__(self, master: tk.Misc, app: "ui.ResourceOptimizerApp"):
        super().__init__(master, app)
        self.svc: AcademicService = app.academics
        self.terms: List[Dict[str, Any]] = []
        self.term_id: Optional[int] = None
        self.courses: List[Dict[str, Any]] = []
        self.rooms: List[Dict[str, Any]] = []

        # term switcher in the page header
        self.term_bar = ttk.Frame(self.head, style="Page.TFrame")
        self.term_bar.place(relx=1.0, rely=0.0, anchor="ne")
        self.term_buttons: Dict[int, ttk.Button] = {}

        bar = ttk.Frame(self, style="Page.TFrame")
        bar.pack(fill=tk.X, pady=(0, 12))
        self.search_var = tk.StringVar(master=self)
        self.search_var.trace_add("write", lambda *_: self._fill_courses())
        ttk.Label(bar, text=ui.ICONS["search"], style="PageMuted.TLabel").pack(side=tk.LEFT, padx=(0, 6))
        ttk.Entry(bar, textvariable=self.search_var, width=30).pack(side=tk.LEFT, ipady=3)
        self.term_info = tk.StringVar(master=self)
        ttk.Label(bar, textvariable=self.term_info, style="PageMuted.TLabel").pack(side=tk.LEFT, padx=(14, 0))
        self.admin_bar = ttk.Frame(bar, style="Page.TFrame")
        self.admin_bar.pack(side=tk.RIGHT)
        ttk.Button(self.admin_bar, text="Term dates", style="Ghost.TButton", command=self.edit_term).pack(side=tk.RIGHT, padx=(8, 0))
        ttk.Button(self.admin_bar, text="Rebuild schedule", style="Ghost.TButton", command=self.rebuild).pack(side=tk.RIGHT, padx=(8, 0))
        ttk.Button(self.admin_bar, text="Sync with Blackboard", style="Accent.TButton", command=self.sync).pack(side=tk.RIGHT)

        # stat cards
        stats = ttk.Frame(self, style="Page.TFrame")
        stats.pack(fill=tk.X, pady=(0, 14))
        self.stat_vars: Dict[str, tk.StringVar] = {}
        specs = [("sections", "Course sections"), ("rooms", "Rooms with classes"),
                 ("classes", "Weekly classes"), ("study", "Open for study")]
        self.stat_hints: Dict[str, tk.StringVar] = {}
        for i, (key, label) in enumerate(specs):
            c = self.card(stats, padding=(18, 12))
            c.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 14, 0))
            stats.columnconfigure(i, weight=1, uniform="cstat")
            self.stat_vars[key] = tk.StringVar(master=self, value="0")
            self.stat_hints[key] = tk.StringVar(master=self)
            ttk.Label(c, text=label.upper(), style="CardCaption.TLabel").pack(anchor=tk.W)
            ttk.Label(c, textvariable=self.stat_vars[key], style="Stat.TLabel").pack(anchor=tk.W, pady=(2, 0))
            ttk.Label(c, textvariable=self.stat_hints[key], style="CardMuted.TLabel").pack(anchor=tk.W)

        body = ttk.Frame(self, style="Page.TFrame")
        body.pack(fill=tk.BOTH, expand=True)
        body.columnconfigure(0, weight=7, uniform="cbody")
        body.columnconfigure(1, weight=4, uniform="cbody")
        body.rowconfigure(0, weight=1)

        left = self.card(body)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        self.count_var = tk.StringVar(master=self)
        head = ttk.Frame(left, style="CardBody.TFrame")
        head.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(head, textvariable=self.count_var, style="CardMuted.TLabel").pack(side=tk.LEFT)
        ttk.Button(head, text="Export CSV", style="Ghost.TButton",
                   command=lambda: ui.export_tree_csv(app, self.tree, "courses.csv")).pack(side=tk.RIGHT)
        self.tree = ui.make_tree(app, left, [
            ("Course", 78), ("Sec", 38), ("Title", 190), ("Instructor", 140), ("Size", 46),
            ("Room", 78), ("Meets", 170)], height=14, stretch_col="Title")
        self.tree.configure(selectmode="browse")
        self.tree.bind("<<TreeviewSelect>>", self._on_course_select)

        right = self.card(body)
        right.grid(row=0, column=1, sticky="nsew")
        top = ttk.Frame(right, style="CardBody.TFrame")
        top.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(top, text="Room week", style="CardTitle.TLabel").pack(side=tk.LEFT)
        self.room_var = tk.StringVar(master=self)
        self.room_combo = ttk.Combobox(top, textvariable=self.room_var, state="readonly", width=30)
        self.room_combo.pack(side=tk.RIGHT)
        self.room_combo.bind("<<ComboboxSelected>>", lambda _e: self._fill_room())
        app.register_combo(self.room_combo)
        self.room_info = tk.StringVar(master=self)
        ttk.Label(right, textvariable=self.room_info, style="CardMuted.TLabel", wraplength=420,
                  justify=tk.LEFT).pack(anchor=tk.W, pady=(0, 8))
        days = [DAY_NAMES[d][:3] for d in TEACHING_DAYS]
        self.week = ui.make_tree(app, right, [("Time", 58)] + [(d, 70) for d in days], height=8)
        self.week.bind("<Double-1>", self._book_from_week)
        ttk.Label(right, text="Double-click a 'Study' cell to book it on the timetable.",
                  style="CardMuted.TLabel").pack(anchor=tk.W, pady=(8, 0))

    # ------------------------------------------------------------------ data
    def refresh(self) -> None:
        self.terms = self.svc.academic_year_terms()
        if self.term_id not in {t["term_id"] for t in self.terms}:
            current = self.svc.default_term()
            self.term_id = current["term_id"] if current else (self.terms[0]["term_id"] if self.terms else None)
        self._build_term_buttons()
        if self.app._is_admin():
            self.admin_bar.pack(side=tk.RIGHT)
        else:
            self.admin_bar.pack_forget()
        term = self.term
        if term is None:
            return
        today = datetime.date.today()
        start, end = (datetime.date.fromisoformat(term[k]) for k in ("start_date", "end_date"))
        week = week_of_term(term, today)
        if week:
            when = f"week {week} now"
        elif today < start:
            when = f"starts in {(start - today).days} days"
        else:
            when = "finished"
        last = self.app.settings.get("blackboard_last_sync") or {}
        if last.get("source"):
            source = f"synced from {last['source']} on {last.get('at', '?')}"
        elif term.get("bb_term_id"):
            source = "Blackboard sample catalogue"
        else:
            source = "not linked to Blackboard yet"
        self.term_info.set(f"{start:%d %b %Y} to {end:%d %b %Y}  ·  {when}")
        self.source = source
        self.courses = self.svc.list_courses(term["term_id"])
        usage = self.svc.room_usage(term["term_id"])
        self.rooms = usage
        classes = sum(u["class_slots"] for u in usage)
        total = sum(u["total_slots"] for u in usage)
        teaching = sum(1 for u in usage if u["class_slots"])
        scheduled = sum(1 for c in self.courses if c["scheduled"])
        self.stat_vars["sections"].set(str(len(self.courses)))
        self.stat_hints["sections"].set(f"{scheduled} scheduled" + (
            f", {len(self.courses) - scheduled} waiting for a room" if scheduled < len(self.courses) else ""))
        self.stat_vars["rooms"].set(f"{teaching}/{len(usage)}")
        self.stat_hints["rooms"].set("open rooms teaching this term")
        self.stat_vars["classes"].set(str(classes))
        self.stat_hints["classes"].set("room-slots a week, Sun to Thu")
        self.stat_vars["study"].set(f"{(total - classes) * 100 // total if total else 0}%")
        self.stat_hints["study"].set(f"{total - classes} room-slots a week for study")
        labels = [f"{u['room_code']}  ·  {u['facility_name']}" for u in usage]
        self.room_combo["values"] = labels
        if self.room_var.get() not in labels and labels:
            self.room_var.set(labels[0])
        self._fill_courses()
        self._fill_room()

    @property
    def term(self) -> Optional[Dict[str, Any]]:
        return next((t for t in self.terms if t["term_id"] == self.term_id), None)

    def _build_term_buttons(self) -> None:
        ids = [t["term_id"] for t in self.terms]
        if list(self.term_buttons) != ids:
            for b in self.term_buttons.values():
                b.destroy()
            self.term_buttons = {}
            for t in self.terms:
                b = ttk.Button(self.term_bar, text=t["name"], style="Seg.TButton",
                               command=lambda tid=t["term_id"]: self.set_term(tid))
                b.pack(side=tk.LEFT, padx=(4, 0))
                self.term_buttons[t["term_id"]] = b
        for tid, b in self.term_buttons.items():
            b.configure(style="SegActive.TButton" if tid == self.term_id else "Seg.TButton")

    def set_term(self, term_id: int) -> None:
        self.term_id = term_id
        self.refresh()

    def _visible_courses(self) -> List[Dict[str, Any]]:
        needle = self.search_var.get().strip().lower()
        rows = self.courses
        if needle:
            rows = [c for c in rows if needle in " ".join(str(v) for v in (
                c["course_code"], c["section"], c["title"], c["instructor"], c["department"], c["kind"],
                " ".join(c["rooms"]), c["schedule"])).lower()]
        return rows

    def _fill_courses(self) -> None:
        rows = self._visible_courses()
        self._shown = rows
        ui.fill_tree(self.tree, [(c["course_code"], c["section"], c["title"], c["instructor"] or "TBA",
                                  c["enrolled"], ", ".join(c["rooms"]) or "Not placed", c["schedule"] or "-")
                                 for c in rows],
                     lambda i, _v: () if rows[i]["scheduled"] else ("cancelled",))
        n = len(rows)
        self.count_var.set(f"{n} course section{'s' if n != 1 else ''}  ·  " +
                           (getattr(self, "source", "") if self.courses
                            else "none yet: an administrator can sync with Blackboard"))

    def _room(self) -> Optional[Dict[str, Any]]:
        code = self.room_var.get().split("  ·  ")[0]
        return next((r for r in self.rooms if r["room_code"] == code), None)

    def _fill_room(self) -> None:
        room = self._room()
        if room is None or self.term_id is None:
            ui.fill_tree(self.week, [])
            self.room_info.set("")
            return
        grid = self.svc.room_week(self.term_id, room["facility_id"])
        slots = self.app.time_slots()
        rows = []
        for slot in slots:
            row = [slot.split(" - ")[0]]
            for d in TEACHING_DAYS:
                lesson = grid.get((d, slot))
                row.append(lesson["course_code"] if lesson else "Study")
            rows.append(row)
        ui.fill_tree(self.week, rows)
        kind = "Study room: kept mostly for study bookings. " if room["facility_type"] == "Study Room" else ""
        self.room_info.set(f"{kind}{room['courses']} course section(s), {room['class_slots']} class slots and "
                           f"{room['study_slots']} study slots a week.")

    def _on_course_select(self, _e: Any = None) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        course = self._shown[self.tree.index(sel[0])]
        if course["rooms"]:
            for label in self.room_combo["values"]:
                if label.startswith(course["rooms"][0] + "  ·  "):
                    self.room_var.set(label)
                    self._fill_room()
                    break

    def _book_from_week(self, event: Any) -> None:
        """Open the timetable on the next date this free room-slot falls on in the term."""
        item = self.week.identify_row(event.y)
        col = self.week.identify_column(event.x)
        room = self._room()
        term = self.term
        if not item or not room or not term or col in ("", "#0", "#1"):
            return
        day_index = int(col[1:]) - 2
        values = self.week.item(item, "values")
        if values[day_index + 1] != "Study":
            self.app.toast("That slot is a class. Pick a 'Study' cell.", "info")
            return
        weekday = TEACHING_DAYS[day_index]
        start = max(datetime.date.today(), datetime.date.fromisoformat(term["start_date"]))
        date = start + datetime.timedelta(days=(weekday - start.weekday()) % 7)
        if date.isoformat() > term["end_date"]:
            self.app.toast("This term has ended. Switch to the other term.", "info")
            return
        timetable = self.app.pages.get("timetable")
        self.app.date_var.set(date.isoformat())
        self.app.show_page("timetable")
        if timetable is not None:
            timetable.select_facility(room["facility_id"])
            timetable.slot_var.set(next((s for s in self.app.time_slots() if s.startswith(values[0])), values[0]))
            timetable.purpose_var.set("Study session")

    # --------------------------------------------------------------- actions
    def _done(self, message: str) -> None:
        self.app.refresh_all()
        self.app.toast(message, "success")

    def rebuild(self) -> None:
        term = self.term
        if term is None:
            return
        if not messagebox.askyesno("Rebuild schedule", f"Re-assign every course of {term['name']} to rooms?\n\n"
                                   "Existing study bookings keep their slots.", parent=self.app.root):
            return
        try:
            self.svc._require_admin(self.app.current_user)
            report = self.svc.schedule_term(term["term_id"])
        except (AcademicError, AcademicPermissionError) as exc:
            messagebox.showwarning("Not allowed", str(exc), parent=self.app.root)
            return
        self._done(report.summary())

    def edit_term(self) -> None:
        from .admin_gui import FormDialog

        term = self.term
        if term is None:
            return

        def submit(v: Dict[str, Any]) -> None:
            try:
                self.svc.update_term(self.app.current_user or {}, term["term_id"], v["name"], v["start_date"], v["end_date"])
            except AcademicPermissionError as exc:
                raise ValueError(str(exc))

        dialog = FormDialog(self.app.root, f"Edit {term['name']}", [
            ("name", "Term name", "entry", ()), ("start_date", "First day of classes (YYYY-MM-DD)", "entry", ()),
            ("end_date", "Last day of the term (YYYY-MM-DD)", "entry", ())],
            term, on_submit=submit, intro="Classes repeat weekly between these dates. Outside both terms every room is open for study.",
            palette=self.app.palette)
        dialog.wait_window()
        if dialog.result is not None:
            self._done("Term dates saved")

    def sync(self) -> None:
        from .admin_gui import FormDialog

        settings = self.app.settings
        live = bool(settings.get("blackboard_url"))
        values = {"source": SOURCES[1] if live else SOURCES[0], "url": settings.get("blackboard_url", ""),
                  "key": settings.get("blackboard_app_key", ""), "secret": "", "schedule": True}
        outcome: Dict[str, Any] = {}

        def submit(v: Dict[str, Any]) -> None:
            if v["source"] == SOURCES[0]:
                client = BlackboardClient(BlackboardConfig(SAMPLE_URL, "sample-key", "sample-secret"),
                                          transport=sample_transport())
            else:
                config = BlackboardConfig(v["url"].strip(), v["key"].strip(), v["secret"].strip())
                try:
                    if not config.app_secret:
                        config = BlackboardConfig.from_settings({"blackboard_url": config.base_url,
                                                                 "blackboard_app_key": config.app_key})
                    client = BlackboardClient(config)
                except BlackboardError as exc:
                    raise ValueError(str(exc))
                settings["blackboard_url"] = config.base_url
                settings["blackboard_app_key"] = config.app_key
            self.app.root.configure(cursor="watch")
            self.app.root.update_idletasks()
            try:
                outcome["report"] = self.svc.sync_from_blackboard(client, self.app.current_user or {},
                                                                  schedule=bool(v["schedule"]))
            except (BlackboardError, AcademicPermissionError) as exc:
                raise ValueError(str(exc))
            else:
                where = "the sample catalogue" if client.config.is_sample else client.config.base_url
                settings["blackboard_last_sync"] = {"source": where,
                                                    "at": datetime.datetime.now().strftime("%d %b %Y %H:%M")}
            finally:
                self.app.root.configure(cursor="")

        dialog = FormDialog(self.app.root, "Sync with Blackboard", [
            ("source", "Source", "combo", SOURCES),
            ("url", "Blackboard address (https://…)", "entry", ()),
            ("key", "REST application key", "entry", ()),
            ("secret", "Application secret (not saved)", "password", ()),
            ("schedule", "Rebuild the room schedule for both terms", "check", ())],
            values, on_submit=submit, submit_text="Sync now",
            intro=("Imports the terms, courses, instructors and class sizes of this academic year. "
                   "A live server needs a REST application registered in the Blackboard Developer Portal; "
                   "the secret can also come from the BLACKBOARD_APP_SECRET environment variable."),
            palette=self.app.palette)
        dialog.wait_window()
        report = outcome.get("report")
        if dialog.result is not None and report is not None:
            text = report.summary()
            if report.schedules:
                text += " " + " ".join(s.summary() for s in report.schedules)
            messagebox.showinfo("Blackboard sync finished", text, parent=self.app.root)
            self._done("Blackboard courses imported")
