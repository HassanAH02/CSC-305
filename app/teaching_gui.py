"""Teaching portal page (Dr./teacher accounts) and the faculty directory.

* Faculty see **My teaching**: an overview with their next class, their
  sections and class lists (CSV export), a weekly schedule of classes and
  office hours, and an office-hours editor.
* Administrators see the same portal for any teacher they pick, and can assign
  a teacher to a section or remove one.
* Everyone sees the **Faculty directory**: departments, offices, emails,
  courses this term and office hours. Students can limit it to their own
  teachers.
"""

from __future__ import annotations

import datetime
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any, Dict, List, Optional

from . import gui as ui
from .academics import DAY_NAMES, DAY_SHORT, TEACHING_DAYS
from .accounts import ADMIN_ROLE, TEACHER_ROLE, AdminPermissionError, ValidationError
from .people import TITLES, display_name
from .teaching import OFFICE_HOUR_MODES, TeachingService

TEACHING_ICON = "✎"  # pencil (BMP, renders everywhere on Tk 8.6)
_ERRORS = (ValidationError, AdminPermissionError, ValueError)


class WeekCanvas(tk.Canvas):
    """Sunday-to-Thursday grid with class meetings and office hours as blocks."""

    START, END = 8 * 60, 20 * 60

    def __init__(self, master: tk.Misc, app: "ui.ResourceOptimizerApp"):
        super().__init__(master, highlightthickness=0, height=420)
        self.app = app
        self.items: List[Dict[str, Any]] = []
        self.bind("<Configure>", lambda _e: self.redraw())
        app.on_theme_change(self.redraw)

    def set_items(self, items: List[Dict[str, Any]]) -> None:
        self.items = items
        self.redraw()

    @staticmethod
    def _m(hhmm: str) -> int:
        h, m = hhmm.split(":")
        return int(h) * 60 + int(m)

    def redraw(self) -> None:
        p = self.app.palette
        f = self.app.fonts
        self.delete("all")
        self.configure(bg=p["surface"])
        w, h = max(self.winfo_width(), 300), max(self.winfo_height(), 200)
        left, top = 58, 30
        days = list(TEACHING_DAYS)
        col = (w - left - 8) / len(days)
        span = self.END - self.START
        scale = (h - top - 8) / span
        for i, d in enumerate(days):
            x = left + i * col
            self.create_text(x + col / 2, top / 2, text=DAY_NAMES[d], fill=p["muted"], font=f["small_bold"])
            self.create_line(x, top, x, h - 8, fill=p["border"])
        for minute in range(self.START, self.END + 1, 60):
            y = top + (minute - self.START) * scale
            self.create_line(left, y, w - 8, y, fill=p["border"])
            self.create_text(left - 8, y, text=f"{minute // 60:02d}:00", anchor="e", fill=p["muted"], font=f["small"])
        now = datetime.datetime.now()
        if now.weekday() in days:
            minute = now.hour * 60 + now.minute
            if self.START <= minute <= self.END:
                i = days.index(now.weekday())
                y = top + (minute - self.START) * scale
                self.create_line(left + i * col, y, left + (i + 1) * col, y, fill=p["danger"], width=2)
        for item in self.items:
            if item["weekday"] not in days or not item["start"]:
                continue
            i = days.index(item["weekday"])
            s = max(self._m(item["start"]), self.START)
            e = min(self._m(item["end"]), self.END)
            if e <= s:
                continue
            x0, x1 = left + i * col + 3, left + (i + 1) * col - 3
            y0, y1 = top + (s - self.START) * scale + 1, top + (e - self.START) * scale - 1
            office = item["kind"] == "Office hours"
            fill = p["grid_free"] if office else p["grid_class"]
            fg = p["grid_free_text"] if office else p["grid_class_text"]
            self.create_rectangle(x0, y0, x1, y1, fill=fill, outline=fg)
            text = f"{item['label']}\n{item['start']}-{item['end']}\n{item['where']}"
            self.create_text(x0 + 6, y0 + 4, text=text, anchor="nw", fill=fg, font=f["small"], width=x1 - x0 - 10)


class TeachingPage(ui.Page):
    title = "Teaching"
    subtitle = "Sections, class lists, weekly schedule and office hours."

    TEACHER_TABS = (("overview", "Overview"), ("sections", "Sections & class lists"), ("schedule", "Weekly schedule"),
                    ("office", "Office hours"), ("directory", "Faculty directory"))

    def __init__(self, master: tk.Misc, app: "ui.ResourceOptimizerApp"):
        super().__init__(master, app)
        self.svc = TeachingService(app.db)
        self.teacher_id: Optional[int] = None
        self.tab = "overview"
        self._sections: List[Dict[str, Any]] = []
        self._students: List[Dict[str, Any]] = []
        self._hours: List[Dict[str, Any]] = []

        bar = ttk.Frame(self, style="Page.TFrame")
        bar.pack(fill=tk.X, pady=(0, 12))
        self.tab_buttons: Dict[str, ttk.Button] = {}
        for key, label in self.TEACHER_TABS:
            btn = ttk.Button(bar, text=label, style="Seg.TButton", command=lambda k=key: self.show_tab(k))
            self.tab_buttons[key] = btn
        self.picker_box = ttk.Frame(bar, style="Page.TFrame")
        ttk.Label(self.picker_box, text="Teacher", style="PageMuted.TLabel").pack(side=tk.LEFT, padx=(0, 6))
        self.teacher_var = tk.StringVar(master=self)
        self.picker = ttk.Combobox(self.picker_box, textvariable=self.teacher_var, state="readonly", width=34)
        self.picker.pack(side=tk.LEFT)
        self.picker.bind("<<ComboboxSelected>>", lambda _e: self._pick_teacher())
        app.register_combo(self.picker)
        self._teachers: List[Dict[str, Any]] = []
        self.tab_bar = bar

        self.body = ttk.Frame(self, style="Page.TFrame")
        self.body.pack(fill=tk.BOTH, expand=True)
        self.body.rowconfigure(0, weight=1)
        self.body.columnconfigure(0, weight=1)
        self.frames: Dict[str, ttk.Frame] = {}
        for key, _label in self.TEACHER_TABS:
            frame = ttk.Frame(self.body, style="Page.TFrame")
            frame.grid(row=0, column=0, sticky="nsew")
            self.frames[key] = frame
        self._build_overview(self.frames["overview"])
        self._build_sections(self.frames["sections"])
        self._build_schedule(self.frames["schedule"])
        self._build_office(self.frames["office"])
        self._build_directory(self.frames["directory"])

    # ---------------------------------------------------------------- plumbing
    @property
    def user(self) -> Dict[str, Any]:
        return self.app.current_user or {}

    @property
    def role(self) -> str:
        return self.user.get("role", "")

    def _layout_for_role(self) -> None:
        for btn in self.tab_buttons.values():
            btn.pack_forget()
        self.picker_box.pack_forget()
        if self.role in (TEACHER_ROLE, ADMIN_ROLE):
            for key, _label in self.TEACHER_TABS:
                self.tab_buttons[key].pack(side=tk.LEFT, padx=(0, 6))
        if self.role == ADMIN_ROLE:
            self.picker_box.pack(side=tk.RIGHT)
        mine = self.role == TEACHER_ROLE
        heading = "My teaching" if mine else ("Teaching" if self.role == ADMIN_ROLE else "Faculty directory")
        self.heading.configure(text=heading)
        subtitle = self.head.winfo_children()[1] if len(self.head.winfo_children()) > 1 else None
        if subtitle is not None:
            subtitle.configure(text=self.subtitle if self.role in (TEACHER_ROLE, ADMIN_ROLE) else
                               "Your teachers' offices, emails and office hours, and every faculty member's courses.")
        nav = self.app.nav_items.get("teaching")
        if nav:
            nav["text"].configure(text="My teaching" if mine else ("Teaching" if self.role == ADMIN_ROLE else "Faculty"))
        if self.role not in (TEACHER_ROLE, ADMIN_ROLE):
            self.tab = "directory"
        elif self.tab not in self.frames:
            self.tab = "overview"

    def show_tab(self, key: str) -> None:
        self.tab = key
        self.frames[key].tkraise()
        for k, btn in self.tab_buttons.items():
            btn.configure(style="SegActive.TButton" if k == key else "Seg.TButton")
        self._refresh_tab()

    def refresh(self) -> None:
        self._layout_for_role()
        if self.role == ADMIN_ROLE:
            self._teachers = self.svc.teachers()
            labels = [self._teacher_label(t) for t in self._teachers]
            self.picker["values"] = labels
            if self.teacher_id not in {t["user_id"] for t in self._teachers}:
                busy = [t for t in self._teachers if self.svc.sections(t["user_id"])]
                first = (busy or self._teachers or [None])[0]
                self.teacher_id = first["user_id"] if first else None
            current = next((t for t in self._teachers if t["user_id"] == self.teacher_id), None)
            self.teacher_var.set(self._teacher_label(current) if current else "")
        elif self.role == TEACHER_ROLE:
            self.teacher_id = self.user.get("user_id")
        else:
            self.teacher_id = None
        self.show_tab(self.tab)

    @staticmethod
    def _teacher_label(t: Optional[Dict[str, Any]]) -> str:
        if not t:
            return ""
        return f"{display_name(t)}" + (f"  ·  {t['department']}" if t.get("department") else "")

    def _pick_teacher(self) -> None:
        label = self.teacher_var.get()
        t = next((t for t in self._teachers if self._teacher_label(t) == label), None)
        if t:
            self.teacher_id = t["user_id"]
            self._refresh_tab()

    def _refresh_tab(self) -> None:
        if self.tab != "directory" and not self.teacher_id:
            return
        getattr(self, f"_refresh_{self.tab}")()

    def _stat_row(self, parent: tk.Misc, specs: List[tuple]) -> Dict[str, tk.StringVar]:
        row = ttk.Frame(parent, style="Page.TFrame")
        row.pack(fill=tk.X, pady=(0, 14))
        out: Dict[str, tk.StringVar] = {}
        for i, (key, label) in enumerate(specs):
            c = self.card(row, padding=(18, 12))
            c.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 14, 0))
            row.columnconfigure(i, weight=1, uniform="tstat")
            out[key] = tk.StringVar(master=self, value="0")
            out[key + "_hint"] = tk.StringVar(master=self)
            ttk.Label(c, text=label.upper(), style="CardCaption.TLabel").pack(anchor=tk.W)
            ttk.Label(c, textvariable=out[key], style="Stat.TLabel").pack(anchor=tk.W, pady=(2, 0))
            ttk.Label(c, textvariable=out[key + "_hint"], style="CardMuted.TLabel").pack(anchor=tk.W)
        return out

    # ---------------------------------------------------------------- overview
    def _build_overview(self, frame: ttk.Frame) -> None:
        self.stats = self._stat_row(frame, [("sections", "Sections this term"), ("students", "Students"),
                                            ("teaching", "Teaching hours / week"), ("office", "Office hours / week")])
        body = ttk.Frame(frame, style="Page.TFrame")
        body.pack(fill=tk.BOTH, expand=True)
        body.columnconfigure(0, weight=3, uniform="tov")
        body.columnconfigure(1, weight=2, uniform="tov")
        body.rowconfigure(0, weight=1)
        left = self.card(body)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        ttk.Label(left, text="Next class", style="CardCaption.TLabel").pack(anchor=tk.W)
        self.next_var = tk.StringVar(master=self)
        ttk.Label(left, textvariable=self.next_var, style="CardTitle.TLabel", wraplength=520,
                  justify=tk.LEFT).pack(anchor=tk.W, pady=(4, 12))
        ttk.Label(left, text="This week", style="CardCaption.TLabel").pack(anchor=tk.W, pady=(0, 6))
        self.week_tree = ui.make_tree(self.app, left, (("Day", 88), ("Time", 96), ("What", 110), ("Title", 160),
                                                        ("Where", 90)), height=9, stretch_col="Title")
        right = self.card(body)
        right.grid(row=0, column=1, sticky="nsew")
        head = ttk.Frame(right, style="CardBody.TFrame")
        head.pack(fill=tk.X)
        ttk.Label(head, text="Profile", style="CardCaption.TLabel").pack(side=tk.LEFT)
        self.edit_profile_btn = ttk.Button(head, text="Edit profile", style="Ghost.TButton", command=self.edit_profile)
        self.edit_profile_btn.pack(side=tk.RIGHT)
        self.profile_name = tk.StringVar(master=self)
        ttk.Label(right, textvariable=self.profile_name, style="CardTitle.TLabel", wraplength=360,
                  justify=tk.LEFT).pack(anchor=tk.W, pady=(8, 8))
        self.profile_vars: Dict[str, tk.StringVar] = {}
        for key, label in (("department", "Department"), ("office", "Office"), ("email", "Email"),
                           ("phone", "Phone"), ("hours", "Office hours")):
            ttk.Label(right, text=label.upper(), style="Field.TLabel").pack(anchor=tk.W, pady=(6, 0))
            var = tk.StringVar(master=self)
            ttk.Label(right, textvariable=var, style="Card.TLabel", wraplength=360, justify=tk.LEFT).pack(anchor=tk.W)
            self.profile_vars[key] = var

    def _refresh_overview(self) -> None:
        tid = self.teacher_id
        s = self.svc.summary(tid)
        self.stats["sections"].set(str(s["sections"]))
        self.stats["sections_hint"].set(f"{s['courses']} course{'s' * (s['courses'] != 1)}")
        self.stats["students"].set(str(s["students"]))
        self.stats["students_hint"].set("registered in your sections" if self.role == TEACHER_ROLE else "registered")
        self.stats["teaching"].set(f"{s['teaching_hours']:g}")
        self.stats["teaching_hint"].set("in class")
        self.stats["office"].set(f"{s['office_hours']:g}")
        self.stats["office_hint"].set(f"{s['office_slots']} block{'s' * (s['office_slots'] != 1)}"
                                      if s["office_slots"] else "none set yet")
        nxt = self.svc.next_class(tid)
        if nxt:
            day = datetime.date.fromisoformat(nxt["date"])
            when = "Today" if day == datetime.date.today() else (
                "Tomorrow" if day == datetime.date.today() + datetime.timedelta(days=1) else f"{nxt['day_name']} {day:%d %b}")
            self.next_var.set(f"{nxt['label']} · {nxt['title']}\n{when}, {nxt['start']}-{nxt['end']} in {nxt['where']}")
        else:
            self.next_var.set("No classes coming up this term.")
        ui.fill_tree(self.week_tree, [(DAY_NAMES[i["weekday"]], f"{i['start']}-{i['end']}", i["label"], i["title"],
                                       i["where"]) for i in self.svc.schedule(tid)],
                     lambda _i, v: ("optimal",) if v[2] == "Office hours" else ())
        p = self.svc.teachers(include_inactive=True)
        t = next((x for x in p if x["user_id"] == tid), {})
        self.profile_name.set(display_name(t) if t else "")
        for key in ("department", "office", "email", "phone"):
            self.profile_vars[key].set(t.get(key) or "Not set")
        self.profile_vars["hours"].set("\n".join(
            f"{o['when']}  ·  {o['location'] or o['mode']}" for o in self.svc.office_hours(tid)) or "Not set")

    def edit_profile(self) -> None:
        from .admin_gui import FormDialog
        from .people import PeopleService

        if self.app.accounts is None or not self.teacher_id:
            return
        people = PeopleService(self.app.accounts)
        prof = people.get_profile(self.teacher_id) or {}
        admin = self.role == ADMIN_ROLE
        fields = [("title", "Title", "combo", ("",) + TITLES), ("department", "Department", "entry", ()),
                  ("office", "Office (building and room)", "entry", ()), ("phone", "Phone", "entry", ())]
        if admin:
            fields += [("email", "Email", "entry", ()), ("university_id", "Employee / university ID", "entry", ())]

        def submit(v: Dict[str, Any]) -> None:
            people.update_profile(self.user, self.teacher_id, **v)

        dialog = FormDialog(self.app.root, f"Profile: {prof.get('full_name', '')}", fields, prof, on_submit=submit,
                            intro="Shown to students in the faculty directory.", palette=self.app.palette)
        dialog.wait_window()
        if dialog.result is not None:
            self.app.toast("Profile saved")
            self.refresh()

    # ---------------------------------------------------------------- sections
    def _build_sections(self, frame: ttk.Frame) -> None:
        frame.rowconfigure(1, weight=1)
        bar = ttk.Frame(frame, style="Page.TFrame")
        bar.pack(fill=tk.X, pady=(0, 10))
        self.sections_info = tk.StringVar(master=self)
        ttk.Label(bar, textvariable=self.sections_info, style="PageMuted.TLabel").pack(side=tk.LEFT)
        self.assign_box = ttk.Frame(bar, style="Page.TFrame")
        ttk.Button(self.assign_box, text="Remove from section", style="Ghost.TButton",
                   command=self.unassign).pack(side=tk.RIGHT, padx=(8, 0))
        ttk.Button(self.assign_box, text="+  Assign a section", style="Accent.TButton",
                   command=self.assign).pack(side=tk.RIGHT)
        top = self.card(frame)
        top.pack(fill=tk.BOTH, expand=True, pady=(0, 14))
        self.sec_tree = ui.make_tree(self.app, top, (("Course", 90), ("Sec", 50), ("Title", 260), ("Type", 80),
                                                      ("Schedule", 260), ("Room", 90), ("Students", 80)),
                                     height=6, stretch_col="Title")
        self.sec_tree.configure(selectmode="browse")
        self.sec_tree.bind("<<TreeviewSelect>>", lambda _e: self._fill_class_list())
        bottom = self.card(frame)
        bottom.pack(fill=tk.BOTH, expand=True)
        head = ttk.Frame(bottom, style="CardBody.TFrame")
        head.pack(fill=tk.X, pady=(0, 8))
        self.class_title = tk.StringVar(master=self, value="Class list")
        ttk.Label(head, textvariable=self.class_title, style="CardTitleSmall.TLabel").pack(side=tk.LEFT)
        ttk.Button(head, text="Export CSV", style="Ghost.TButton", command=self.export_class_list).pack(side=tk.RIGHT)
        self.class_tree = ui.make_tree(self.app, bottom, (("#", 40), ("University ID", 110), ("Name", 240),
                                                          ("Program", 80), ("Email", 230), ("Registered", 150)),
                                       height=9, stretch_col="Name")

    def _refresh_sections(self) -> None:
        if self.role == ADMIN_ROLE:
            self.assign_box.pack(side=tk.RIGHT)
        else:
            self.assign_box.pack_forget()
        previous = self._selected_section()
        self._sections = self.svc.sections(self.teacher_id)
        term = self.svc.term()
        self.sections_info.set(f"{term['name'] if term else 'No term'} · {len(self._sections)} section"
                               f"{'s' * (len(self._sections) != 1)} · select one to see who is registered")
        ui.fill_tree(self.sec_tree, [(c["course_code"], c["section"], c["title"], c["kind"], c["schedule"], c["rooms"],
                                      f"{c['registered']}" + (f" / {c['seats']}" if c["seats"] else ""))
                                     for c in self._sections])
        children = self.sec_tree.get_children()
        index = next((i for i, c in enumerate(self._sections)
                      if previous and c["course_id"] == previous["course_id"]), 0)
        if children:
            self.sec_tree.selection_set(children[index])
        self._fill_class_list()

    def _selected_section(self) -> Optional[Dict[str, Any]]:
        sel = self.sec_tree.selection()
        if not sel:
            return None
        i = self.sec_tree.index(sel[0])
        return self._sections[i] if i < len(self._sections) else None

    def _fill_class_list(self) -> None:
        c = self._selected_section()
        if not c:
            self._students = []
            self.class_title.set("Class list")
            ui.fill_tree(self.class_tree, [])
            return
        try:
            self._students = self.svc.class_list(self.user, c["course_id"])
        except _ERRORS as exc:
            self._students = []
            self.class_title.set(str(exc))
            ui.fill_tree(self.class_tree, [])
            return
        self.class_title.set(f"{c['course_code']}-{c['section']} {c['title']} · {len(self._students)} students")
        ui.fill_tree(self.class_tree, [(i + 1, s["university_id"] or s["username"], s["full_name"], s["program"],
                                        s["email"], (s["registered_at"] or "")[:16])
                                       for i, s in enumerate(self._students)])

    def export_class_list(self) -> None:
        c = self._selected_section()
        if c:
            ui.export_tree_csv(self.app, self.class_tree,
                               f"class_list_{c['course_code'].replace(' ', '')}_{c['section']}.csv")

    def assign(self) -> None:
        from .admin_gui import FormDialog

        term = self.svc.term()
        if not term or not self.teacher_id:
            return
        courses = self.app.academics.list_courses(term["term_id"])
        labels = [f"{c['course_code']}-{c['section']}  {c['title']}  ({c['instructor'] or 'no teacher'})"
                  for c in courses]
        by_label = dict(zip(labels, courses))

        def submit(v: Dict[str, Any]) -> None:
            course = by_label.get(v["section"])
            if not course:
                raise ValidationError("Pick a section.")
            self.svc.assign(self.user, course["course_id"], self.teacher_id)

        dialog = FormDialog(self.app.root, "Assign a section", [("section", "Section", "combo", labels)], {},
                            on_submit=submit, submit_text="Assign", palette=self.app.palette,
                            intro=f"Make {self.teacher_var.get().split('  ·')[0]} a teacher of a section in {term['name']}.")
        dialog.wait_window()
        if dialog.result is not None:
            self.app.toast("Section assigned")
            self.app.refresh_all()

    def unassign(self) -> None:
        c = self._selected_section()
        if not c:
            messagebox.showinfo("Nothing selected", "Select a section first.", parent=self.app.root)
            return
        if messagebox.askyesno("Remove teacher", f"Remove this teacher from {c['course_code']}-{c['section']}?",
                               parent=self.app.root):
            try:
                self.svc.unassign(self.user, c["course_id"], self.teacher_id)
            except _ERRORS as exc:
                messagebox.showwarning("Not allowed", str(exc), parent=self.app.root)
                return
            self.app.toast("Teacher removed from the section")
            self.app.refresh_all()

    # ---------------------------------------------------------------- schedule
    def _build_schedule(self, frame: ttk.Frame) -> None:
        legend = ttk.Frame(frame, style="Page.TFrame")
        legend.pack(fill=tk.X, pady=(0, 10))
        self.schedule_info = tk.StringVar(master=self)
        ttk.Label(legend, textvariable=self.schedule_info, style="PageMuted.TLabel").pack(side=tk.LEFT)
        c = self.card(frame, padding=10)
        c.pack(fill=tk.BOTH, expand=True)
        self.week = WeekCanvas(c, self.app)
        self.week.pack(fill=tk.BOTH, expand=True)

    def _refresh_schedule(self) -> None:
        items = self.svc.schedule(self.teacher_id)
        classes = sum(1 for i in items if i["kind"] != "Office hours")
        self.schedule_info.set(f"{classes} classes and {len(items) - classes} office-hour blocks a week "
                               "(purple: classes, green: office hours)")
        self.week.set_items(items)

    # ------------------------------------------------------------ office hours
    def _build_office(self, frame: ttk.Frame) -> None:
        bar = ttk.Frame(frame, style="Page.TFrame")
        bar.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(bar, text="Students see these in the faculty directory. They can't overlap your classes.",
                  style="PageMuted.TLabel").pack(side=tk.LEFT)
        ttk.Button(bar, text="Delete", style="Danger.TButton", command=self.delete_hour).pack(side=tk.RIGHT, padx=(8, 0))
        ttk.Button(bar, text="Edit", style="Ghost.TButton", command=self.edit_hour).pack(side=tk.RIGHT, padx=(8, 0))
        ttk.Button(bar, text="+  Add office hours", style="Accent.TButton", command=self.add_hour).pack(side=tk.RIGHT)
        c = self.card(frame)
        c.pack(fill=tk.BOTH, expand=True)
        self.hours_tree = ui.make_tree(self.app, c, (("Day", 110), ("From", 70), ("To", 70), ("Mode", 140),
                                                     ("Location", 220), ("Note", 260)), height=12, stretch_col="Note")
        self.hours_tree.configure(selectmode="browse")
        self.hours_tree.bind("<Double-1>", lambda _e: self.edit_hour())

    def _refresh_office(self) -> None:
        self._hours = self.svc.office_hours(self.teacher_id)
        ui.fill_tree(self.hours_tree, [(o["day"], o["start_time"], o["end_time"], o["mode"], o["location"], o["note"])
                                       for o in self._hours])

    HOUR_FIELDS = (("day", "Day", "combo", tuple(DAY_NAMES[d] for d in TEACHING_DAYS)),
                   ("start_time", "From (HH:MM)", "entry", ()), ("end_time", "To (HH:MM)", "entry", ()),
                   ("mode", "Mode", "combo", OFFICE_HOUR_MODES), ("location", "Location", "entry", ()),
                   ("note", "Note for students (optional)", "entry", ()))

    def _hour_form(self, title: str, values: Dict[str, Any], save) -> None:
        from .admin_gui import FormDialog

        dialog = FormDialog(self.app.root, title, self.HOUR_FIELDS, values, on_submit=save, palette=self.app.palette)
        dialog.wait_window()
        if dialog.result is not None:
            self.app.toast("Office hours saved")
            self._refresh_office()

    def _selected_hour(self) -> Optional[Dict[str, Any]]:
        sel = self.hours_tree.selection()
        if not sel:
            messagebox.showinfo("Nothing selected", "Select office hours first.", parent=self.app.root)
            return None
        i = self.hours_tree.index(sel[0])
        return self._hours[i] if i < len(self._hours) else None

    def add_hour(self) -> None:
        prof = next((t for t in self.svc.teachers() if t["user_id"] == self.teacher_id), {})
        self._hour_form("Add office hours", {"day": "Sunday", "start_time": "10:00", "end_time": "11:00",
                                             "mode": "In person", "location": prof.get("office", "")},
                        lambda v: self.svc.add_office_hour(self.user, self.teacher_id, v["day"], v["start_time"],
                                                           v["end_time"], v["location"], v["mode"], v["note"]))

    def edit_hour(self) -> None:
        o = self._selected_hour()
        if o:
            self._hour_form("Edit office hours", o,
                            lambda v: self.svc.update_office_hour(self.user, o["office_hour_id"], v["day"],
                                                                  v["start_time"], v["end_time"], v["location"],
                                                                  v["mode"], v["note"]))

    def delete_hour(self) -> None:
        o = self._selected_hour()
        if o and messagebox.askyesno("Delete office hours", f"Delete office hours on {o['when']}?",
                                     parent=self.app.root):
            try:
                self.svc.delete_office_hour(self.user, o["office_hour_id"])
            except _ERRORS as exc:
                messagebox.showwarning("Not allowed", str(exc), parent=self.app.root)
                return
            self._refresh_office()

    # --------------------------------------------------------------- directory
    def _build_directory(self, frame: ttk.Frame) -> None:
        bar = ttk.Frame(frame, style="Page.TFrame")
        bar.pack(fill=tk.X, pady=(0, 10))
        self.dir_search = tk.StringVar(master=self)
        self.dir_search.trace_add("write", lambda *_: self._refresh_directory())
        ttk.Label(bar, text=ui.ICONS["search"], style="PageMuted.TLabel").pack(side=tk.LEFT, padx=(0, 6))
        ttk.Entry(bar, textvariable=self.dir_search, width=30).pack(side=tk.LEFT, ipady=3)
        self.only_mine = tk.BooleanVar(master=self, value=True)
        self.only_mine_box = ttk.Checkbutton(bar, text="Only my teachers", variable=self.only_mine,
                                             command=self._refresh_directory)
        self.dir_count = tk.StringVar(master=self)
        ttk.Label(bar, textvariable=self.dir_count, style="PageMuted.TLabel").pack(side=tk.RIGHT)
        c = self.card(frame)
        c.pack(fill=tk.BOTH, expand=True)
        self.dir_tree = ui.make_tree(self.app, c, (("Name", 200), ("Department", 150), ("Office", 160),
                                                   ("Email", 190), ("Courses this term", 170),
                                                   ("Office hours", 300)), height=16, stretch_col="Office hours")

    def _refresh_directory(self) -> None:
        student = self.role not in (TEACHER_ROLE, ADMIN_ROLE)
        if student:
            self.only_mine_box.pack(side=tk.LEFT, padx=(14, 0))
        else:
            self.only_mine_box.pack_forget()
        mine_only = student and self.only_mine.get()
        rows = self.svc.directory(self.dir_search.get(), student_id=self.user.get("user_id") if mine_only else None)
        note = ""
        if mine_only and not rows and not self.dir_search.get().strip():
            rows = self.svc.directory()
            note = " (no courses of yours this term, so everyone is shown)"
        rows = [r for r in rows if r["courses"] or r["office_hours"] or r["title"]]
        self.dir_count.set(f"{len(rows)} faculty member{'s' * (len(rows) != 1)}{note}")
        ui.fill_tree(self.dir_tree, [(r["display_name"], r["department"], r["office"], r["email"] or "",
                                      r["courses"], r["office_hours"] or "By appointment") for r in rows])
