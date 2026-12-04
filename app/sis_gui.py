"""Student Records page: the student system (registration, transcript, degree audit, fees, requests, exams)
for students, final grades and requests for instructors, and the registrar's tools."""

from __future__ import annotations

import datetime
import os
import tempfile
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Any, Dict, List, Optional, Tuple

from . import gui as ui
from .admin_gui import FormDialog
from .sis import (
    CARD_METHODS, EXAM_SLOTS, FEE_CATEGORIES, GRADE_POINTS, PAYMENT_METHODS, PERIOD_NAMES, PERIODS,
    REQUEST_KINDS, SisError, SisPermissionError, SisService, money,
)

SIS_ICON = "▤"
STUDENT_VIEWS = (("overview", "Overview"), ("register", "Registration"), ("transcript", "Transcript"),
                 ("audit", "Degree audit"), ("fees", "Fees"), ("requests", "Requests"), ("exams", "Exams"))
TEACHER_VIEWS = (("teaching", "Final grades"), ("inbox", "Requests to review"), ("exams", "Exams"))
REGISTRAR_VIEWS = (("periods", "Calendar & seats"),)
FEE_SHORT = {"Government sponsored": "Sponsored", "Self-funded (parallel program)": "Self-funded",
             "International scholarship": "Scholarship"}
_ERRORS = (SisError, SisPermissionError, ValueError)


def _gpa(v: Optional[float]) -> str:
    return "-" if v is None else f"{v:.2f}"


def _short(ts: Optional[str]) -> str:
    if not ts:
        return ""
    try:
        return datetime.datetime.fromisoformat(ts).strftime("%d %b %Y %H:%M")
    except ValueError:
        return ts


class StudentRecordsPage(ui.Page):
    title = "Student Records"
    subtitle = ("Registration with seat limits and waitlists, transcript and GPA, degree audit, fees, requests, "
                "final exams and grades.")

    def __init__(self, master: tk.Misc, app: "ui.ResourceOptimizerApp"):
        super().__init__(master, app)
        self.sis = SisService(app.db, app.academics)
        self.view = "overview"
        self.term_id: Optional[int] = None
        self.subject: Optional[Dict[str, Any]] = None       # the student whose records are shown
        self.sections_rows: Dict[str, Dict[str, Any]] = {}
        self.teach_rows: Dict[str, Dict[str, Any]] = {}
        self.roster_rows: Dict[str, Dict[str, Any]] = {}
        self.request_rows: Dict[str, Dict[str, Any]] = {}
        self.inbox_rows: Dict[str, Dict[str, Any]] = {}
        self.exam_rows: Dict[str, Dict[str, Any]] = {}
        self.balance_rows: Dict[str, Dict[str, Any]] = {}

        # ---- header: term and (for the registrar) the student
        bar = ttk.Frame(self.head, style="Page.TFrame")
        bar.place(relx=1.0, rely=0.0, anchor="ne")
        self.student_box = ttk.Frame(bar, style="Page.TFrame")
        ttk.Label(self.student_box, text="Student", style="PageMuted.TLabel").pack(side=tk.LEFT, padx=(0, 6))
        self.student_var = tk.StringVar(master=self)
        self.student_combo = ttk.Combobox(self.student_box, textvariable=self.student_var, width=34)
        self.student_combo.pack(side=tk.LEFT)
        self.student_combo.bind("<<ComboboxSelected>>", lambda _e: self._pick_student())
        self.student_combo.bind("<Return>", lambda _e: self._search_students())
        app.register_combo(self.student_combo)
        ttk.Label(bar, text="Term", style="PageMuted.TLabel").pack(side=tk.LEFT, padx=(16, 6))
        self.term_var = tk.StringVar(master=self)
        self.term_combo = ttk.Combobox(bar, textvariable=self.term_var, state="readonly", width=28)
        self.term_combo.pack(side=tk.LEFT)
        self.term_combo.bind("<<ComboboxSelected>>", lambda _e: self._pick_term())
        app.register_combo(self.term_combo)

        # ---- view switcher
        self.seg = ttk.Frame(self, style="Page.TFrame")
        self.seg.pack(fill=tk.X, pady=(0, 10))
        self.view_buttons: Dict[str, ttk.Button] = {}
        for key, label in STUDENT_VIEWS + TEACHER_VIEWS + REGISTRAR_VIEWS:
            if key in self.view_buttons:
                continue
            self.view_buttons[key] = ttk.Button(self.seg, text=label, style="Seg.TButton", width=-6,
                                                command=lambda k=key: self.set_view(k, user=True))
        self.banner_var = tk.StringVar(master=self)
        self.banner = ttk.Label(self.seg, textvariable=self.banner_var, style="PageMuted.TLabel")
        self.banner.pack(side=tk.RIGHT)

        self.stack = ttk.Frame(self, style="Page.TFrame")
        self.stack.pack(fill=tk.BOTH, expand=True)
        self.stack.rowconfigure(0, weight=1)
        self.stack.columnconfigure(0, weight=1)
        self.panels: Dict[str, ttk.Frame] = {
            "overview": self._build_overview(self.stack),
            "register": self._build_register(self.stack),
            "transcript": self._build_transcript(self.stack),
            "audit": self._build_audit(self.stack),
            "fees": self._build_fees(self.stack),
            "requests": self._build_requests(self.stack),
            "exams": self._build_exams(self.stack),
            "teaching": self._build_teaching(self.stack),
            "inbox": self._build_inbox(self.stack),
            "periods": self._build_periods(self.stack),
        }
        for p in self.panels.values():
            p.grid(row=0, column=0, sticky="nsew")

    # ------------------------------------------------------------- helpers
    @property
    def user(self) -> Optional[Dict[str, Any]]:
        return self.app.acting_user()

    def is_registrar(self) -> bool:
        return self.sis.is_registrar(self.user)

    def role(self) -> str:
        u = self.user
        if not u:
            return "none"
        if self.is_registrar():
            return "registrar"
        return "student" if u.get("role") == "Student" else "teacher"

    def views(self) -> List[str]:
        role = self.role()
        if role == "student":
            return [k for k, _ in STUDENT_VIEWS]
        if role == "teacher":
            return [k for k, _ in TEACHER_VIEWS]
        if role == "registrar":
            return [k for k, _ in STUDENT_VIEWS] + ["teaching", "inbox", "periods"]
        return []

    def _tile(self, parent: tk.Misc, caption: str) -> tk.StringVar:
        card = self.card(parent, padding=(16, 12))
        card.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 10))
        ttk.Label(card, text=caption.upper(), style="CardCaption.TLabel").pack(anchor=tk.W)
        var = tk.StringVar(master=self, value="-")
        ttk.Label(card, textvariable=var, style="Stat.TLabel").pack(anchor=tk.W, pady=(4, 0))
        return var

    def _act(self, fn, *args, ok: Optional[str] = None, **kwargs) -> Any:
        try:
            result = fn(*args, **kwargs)
        except _ERRORS as exc:
            self.app.toast(str(exc), "error")
            return None
        if ok:
            self.app.toast(ok, "success")
        return result

    def _selected(self, tree: ttk.Treeview, rows: Dict[str, Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        sel = tree.selection() or ((tree.focus(),) if tree.focus() else ())
        return rows.get(sel[0]) if sel else None

    @staticmethod
    def _fill(tree: ttk.Treeview, rows: List[Tuple[Any, ...]], data: Optional[List[Dict[str, Any]]] = None,
              store: Optional[Dict[str, Dict[str, Any]]] = None, tags=None) -> None:
        tree.delete(*tree.get_children())
        if store is not None:
            store.clear()
        for i, values in enumerate(rows):
            t = ["odd" if i % 2 else "even"] + (list(tags(i, values)) if tags else [])
            iid = tree.insert("", tk.END, values=list(values), tags=tuple(t))
            if store is not None and data is not None:
                store[iid] = data[i]

    # ------------------------------------------------------------ builders
    def _build_overview(self, parent: tk.Misc) -> ttk.Frame:
        panel = ttk.Frame(parent, style="Page.TFrame")
        tiles = ttk.Frame(panel, style="Page.TFrame")
        tiles.pack(fill=tk.X, pady=(0, 12))
        self.t_gpa = self._tile(tiles, "Cumulative GPA")
        self.t_standing = self._tile(tiles, "Academic standing")
        self.t_earned = self._tile(tiles, "Credits earned")
        self.t_term = self._tile(tiles, "Credits this term")
        self.t_balance = self._tile(tiles, "Balance due")
        info = self.card(panel, padding=(18, 12))
        info.pack(fill=tk.X, pady=(0, 12))
        self.ov_program = tk.StringVar(master=self)
        ttk.Label(info, textvariable=self.ov_program, style="CardTitleSmall.TLabel").pack(anchor=tk.W)
        self.ov_window = tk.StringVar(master=self)
        ttk.Label(info, textvariable=self.ov_window, style="Card.TLabel", wraplength=1000,
                  justify=tk.LEFT).pack(anchor=tk.W, pady=(4, 0))
        self.ov_holds = tk.StringVar(master=self)
        ttk.Label(info, textvariable=self.ov_holds, style="CardDanger.TLabel", wraplength=1000,
                  justify=tk.LEFT).pack(anchor=tk.W)
        cols = ttk.Frame(panel, style="Page.TFrame")
        cols.pack(fill=tk.BOTH, expand=True)
        cols.columnconfigure(0, weight=1, uniform="ov")
        cols.columnconfigure(1, weight=1, uniform="ov")
        cols.rowconfigure(0, weight=1)
        left = self.card(cols)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        ttk.Label(left, text="My final exams", style="CardTitle.TLabel").pack(anchor=tk.W, pady=(0, 8))
        self.ov_exams = ui.make_tree(self.app, left, [("Date", 110), ("Time", 110), ("Course", 80), ("Room", 140)],
                                     height=6, stretch_col="Room")
        right = self.card(cols)
        right.grid(row=0, column=1, sticky="nsew")
        top = ttk.Frame(right, style="CardBody.TFrame")
        top.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(top, text="Notifications", style="CardTitle.TLabel").pack(side=tk.LEFT)
        ttk.Button(top, text="Mark all read", style="Ghost.TButton",
                   command=lambda: (self.sis.mark_read(self.subject), self.refresh())).pack(side=tk.RIGHT)
        self.ov_notes = ui.make_tree(self.app, right, [("When", 130), ("Message", 400)], height=6,
                                     stretch_col="Message")
        return panel

    def _build_register(self, parent: tk.Misc) -> ttk.Frame:
        panel = ttk.Frame(parent, style="Page.TFrame")
        panel.columnconfigure(0, weight=7, uniform="reg")
        panel.columnconfigure(1, weight=4, uniform="reg")
        panel.rowconfigure(1, weight=1)
        self.reg_window = tk.StringVar(master=self)
        self.reg_window_lbl = ttk.Label(panel, textvariable=self.reg_window, style="PageMuted.TLabel")
        self.reg_window_lbl.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))

        left = self.card(panel)
        left.grid(row=1, column=0, sticky="nsew", padx=(0, 14))
        head = ttk.Frame(left, style="CardBody.TFrame")
        head.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(head, text="Course sections", style="CardTitle.TLabel").pack(side=tk.LEFT)
        self.sec_search = tk.StringVar(master=self)
        e = ttk.Entry(head, textvariable=self.sec_search, width=24)
        e.pack(side=tk.RIGHT)
        e.bind("<KeyRelease>", lambda _e: self._fill_sections())
        ttk.Label(head, text="Search", style="CardMuted.TLabel").pack(side=tk.RIGHT, padx=(0, 6))
        self.open_only = tk.BooleanVar(master=self, value=False)
        ttk.Checkbutton(head, text="Open seats only", variable=self.open_only, style="Card.TCheckbutton",
                        command=self._fill_sections).pack(side=tk.RIGHT, padx=(0, 12))
        self.sec_tree = ui.make_tree(self.app, left, [
            ("Course", 78), ("Sec", 36), ("Title", 190), ("Cr", 32), ("Meets", 150), ("Room", 80),
            ("Instructor", 150), ("Seats", 70), ("Wait", 44)], height=12, stretch_col="Title")
        self.sec_tree.bind("<Double-1>", lambda _e: self.add_selected())
        bar = ttk.Frame(left, style="CardBody.TFrame")
        bar.pack(fill=tk.X, pady=(10, 0))
        ttk.Button(bar, text="Add course", style="Accent.TButton", command=self.add_selected).pack(side=tk.RIGHT)
        self.seats_btn = ttk.Button(bar, text="Set seats…", style="Ghost.TButton", command=self.set_seats_dialog)
        self.waitlist_btn = ttk.Button(bar, text="Waitlist…", style="Ghost.TButton", command=self.show_waitlist)
        self.sec_count = tk.StringVar(master=self)
        ttk.Label(bar, textvariable=self.sec_count, style="CardMuted.TLabel").pack(side=tk.LEFT)

        right = ttk.Frame(panel, style="Page.TFrame")
        right.grid(row=1, column=1, sticky="nsew")
        right.rowconfigure(0, weight=3)
        right.rowconfigure(1, weight=2)
        right.columnconfigure(0, weight=1)
        mine = self.card(right)
        mine.grid(row=0, column=0, sticky="nsew", pady=(0, 12))
        top = ttk.Frame(mine, style="CardBody.TFrame")
        top.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(top, text="My courses", style="CardTitle.TLabel").pack(side=tk.LEFT)
        self.drop_btn = ttk.Button(top, text="Drop", style="Ghost.TButton", command=self.drop_selected)
        self.drop_btn.pack(side=tk.RIGHT)
        self.my_tree = ui.make_tree(self.app, mine, [("Course", 76), ("Sec", 34), ("Meets", 150), ("Cr", 30)],
                                    height=6, stretch_col="Meets")
        self.my_rows: Dict[str, Dict[str, Any]] = {}
        self.credit_var = tk.StringVar(master=self)
        ttk.Label(mine, textvariable=self.credit_var, style="CardMuted.TLabel").pack(anchor=tk.W, pady=(8, 0))
        wl = self.card(right)
        wl.grid(row=1, column=0, sticky="nsew")
        top = ttk.Frame(wl, style="CardBody.TFrame")
        top.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(top, text="My waitlists", style="CardTitle.TLabel").pack(side=tk.LEFT)
        ttk.Button(top, text="Leave", style="Ghost.TButton", command=self.leave_waitlist).pack(side=tk.RIGHT)
        self.wl_tree = ui.make_tree(self.app, wl, [("Course", 80), ("Sec", 36), ("Position", 70), ("Added", 120)],
                                    height=3, stretch_col="Added")
        self.wl_rows: Dict[str, Dict[str, Any]] = {}
        return panel

    def _build_transcript(self, parent: tk.Misc) -> ttk.Frame:
        panel = ttk.Frame(parent, style="Page.TFrame")
        tiles = ttk.Frame(panel, style="Page.TFrame")
        tiles.pack(fill=tk.X, pady=(0, 12))
        self.tr_gpa = self._tile(tiles, "Cumulative GPA (of 5)")
        self.tr_earned = self._tile(tiles, "Credits earned")
        self.tr_attempted = self._tile(tiles, "GPA credits")
        self.tr_standing = self._tile(tiles, "Standing")
        card = self.card(panel)
        card.pack(fill=tk.BOTH, expand=True)
        top = ttk.Frame(card, style="CardBody.TFrame")
        top.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(top, text="Academic record", style="CardTitle.TLabel").pack(side=tk.LEFT)
        ttk.Button(top, text="Request official transcript", style="Ghost.TButton",
                   command=self.request_official).pack(side=tk.RIGHT)
        ttk.Button(top, text="Open printable transcript", style="Accent.TButton",
                   command=self.open_transcript).pack(side=tk.RIGHT, padx=(0, 8))
        self.tr_tree = ui.make_tree(self.app, card, [("Title", 300), ("Credits", 70), ("Grade", 70),
                                                     ("Points", 70), ("Term GPA", 90), ("Cumulative", 90),
                                                     ("Standing", 160)], height=14, stretch_col="Title")
        self.tr_tree.configure(show="tree headings")
        self.tr_tree.heading("#0", text="Term / course", anchor=tk.W)
        self.tr_tree.column("#0", width=230, stretch=False)
        ttk.Label(card, text="A+ 5.0 · A 4.75 · B+ 4.5 · B 4.0 · C+ 3.5 · C 3.0 · D+ 2.5 · D 2.0 · F 1.0. "
                             "W = withdrawn and IP = in progress do not count. When a course is repeated, the "
                             "latest grade counts in the cumulative GPA.", style="CardMuted.TLabel").pack(
            anchor=tk.W, pady=(8, 0))
        return panel

    def _build_audit(self, parent: tk.Misc) -> ttk.Frame:
        panel = ttk.Frame(parent, style="Page.TFrame")
        head = self.card(panel, padding=(18, 12))
        head.pack(fill=tk.X, pady=(0, 12))
        self.au_title = tk.StringVar(master=self)
        ttk.Label(head, textvariable=self.au_title, style="CardTitle.TLabel").pack(anchor=tk.W)
        self.au_bar = ttk.Progressbar(head, maximum=100, length=400, style="Sis.Horizontal.TProgressbar")
        app_ = self.app

        def style_bar() -> None:
            p = app_.palette
            app_.style.configure("Sis.Horizontal.TProgressbar", background=p["primary"], troughcolor=p["surface_alt"],
                                 bordercolor=p["border"], lightcolor=p["primary"], darkcolor=p["primary"], thickness=10)

        style_bar()
        app_.on_theme_change(style_bar)
        self.au_bar.pack(fill=tk.X, pady=(8, 4))
        self.au_text = tk.StringVar(master=self)
        ttk.Label(head, textvariable=self.au_text, style="Card.TLabel", wraplength=1000,
                  justify=tk.LEFT).pack(anchor=tk.W)
        card = self.card(panel)
        card.pack(fill=tk.BOTH, expand=True)
        self.au_tree = ui.make_tree(self.app, card, [("Title", 320), ("Credits", 80), ("Status", 160),
                                                     ("Grade", 70), ("Year", 60)], height=14, stretch_col="Title")
        self.au_tree.configure(show="tree headings")
        self.au_tree.heading("#0", text="Requirement / course", anchor=tk.W)
        self.au_tree.column("#0", width=250, stretch=False)
        return panel

    def _build_fees(self, parent: tk.Misc) -> ttk.Frame:
        panel = ttk.Frame(parent, style="Page.TFrame")
        tiles = ttk.Frame(panel, style="Page.TFrame")
        tiles.pack(fill=tk.X, pady=(0, 12))
        self.f_balance = self._tile(tiles, "Balance")
        self.f_overdue = self._tile(tiles, "Overdue")
        self.f_due = self._tile(tiles, "Next due date")
        self.f_cat = self._tile(tiles, "Fee category")
        body = ttk.Frame(panel, style="Page.TFrame")
        body.pack(fill=tk.BOTH, expand=True)
        body.columnconfigure(0, weight=3)
        body.columnconfigure(1, weight=0)
        body.rowconfigure(0, weight=1)
        card = self.card(body)
        card.grid(row=0, column=0, sticky="nsew")
        top = ttk.Frame(card, style="CardBody.TFrame")
        top.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(top, text="Account statement", style="CardTitle.TLabel").pack(side=tk.LEFT)
        ttk.Button(top, text="Pay now…", style="Accent.TButton", command=self.pay_dialog).pack(side=tk.RIGHT)
        ttk.Button(top, text="Export CSV", style="Ghost.TButton",
                   command=lambda: ui.export_tree_csv(self.app, self.fee_tree, "statement.csv")).pack(
            side=tk.RIGHT, padx=(0, 8))
        self.charge_btn = ttk.Button(top, text="Charge…", style="Ghost.TButton",
                                     command=self.charge_dialog)
        self.cat_btn = ttk.Button(top, text="Category…", style="Ghost.TButton", command=self.category_dialog)
        self.fee_tree = ui.make_tree(self.app, card, [("Date", 90), ("Description", 330), ("Due", 90),
                                                      ("Amount", 110), ("Balance", 110), ("Ref", 100)],
                                     height=12, stretch_col="Description")
        self.fee_note = tk.StringVar(master=self)
        ttk.Label(card, textvariable=self.fee_note, style="CardMuted.TLabel", wraplength=800,
                  justify=tk.LEFT).pack(anchor=tk.W, pady=(8, 0))
        self.bal_card = self.card(body)
        ttk.Label(self.bal_card, text="Students with a balance", style="CardTitle.TLabel").pack(anchor=tk.W,
                                                                                              pady=(0, 8))
        self.bal_tree = ui.make_tree(self.app, self.bal_card, [("Student", 150), ("Balance", 112), ("Overdue", 112)],
                                     height=12, stretch_col="Student")
        self.bal_tree.bind("<Double-1>", lambda _e: self._open_balance())
        ttk.Label(self.bal_card, text="Double-click to open the account.", style="CardMuted.TLabel").pack(
            anchor=tk.W, pady=(8, 0))
        return panel

    def _build_requests(self, parent: tk.Misc) -> ttk.Frame:
        panel = ttk.Frame(parent, style="Page.TFrame")
        card = self.card(panel)
        card.pack(fill=tk.BOTH, expand=True)
        top = ttk.Frame(card, style="CardBody.TFrame")
        top.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(top, text="Requests and forms", style="CardTitle.TLabel").pack(side=tk.LEFT)
        ttk.Button(top, text="New request…", style="Accent.TButton", command=self.request_dialog).pack(side=tk.RIGHT)
        ttk.Button(top, text="Cancel request", style="Ghost.TButton", command=self.cancel_request).pack(
            side=tk.RIGHT, padx=(0, 8))
        self.req_tree = ui.make_tree(self.app, card, [("#", 44), ("Type", 150), ("Course", 80), ("Submitted", 130),
                                                      ("Goes to", 90), ("Status", 90), ("Decision", 320)],
                                     height=12, stretch_col="Decision")
        self.req_tree.bind("<<TreeviewSelect>>", lambda _e: self._show_request(self.req_tree, self.request_rows,
                                                                               self.req_detail))
        self.req_detail = tk.StringVar(master=self)
        ttk.Label(card, textvariable=self.req_detail, style="Card.TLabel", wraplength=1000,
                  justify=tk.LEFT).pack(anchor=tk.W, pady=(8, 0))
        return panel

    def _build_inbox(self, parent: tk.Misc) -> ttk.Frame:
        panel = ttk.Frame(parent, style="Page.TFrame")
        card = self.card(panel)
        card.pack(fill=tk.BOTH, expand=True)
        top = ttk.Frame(card, style="CardBody.TFrame")
        top.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(top, text="Student requests", style="CardTitle.TLabel").pack(side=tk.LEFT)
        ttk.Button(top, text="Approve", style="Accent.TButton",
                   command=lambda: self.decide_selected(True)).pack(side=tk.RIGHT)
        ttk.Button(top, text="Reject", style="Danger.TButton",
                   command=lambda: self.decide_selected(False)).pack(side=tk.RIGHT, padx=(0, 8))
        self.show_decided = tk.BooleanVar(master=self, value=False)
        ttk.Checkbutton(top, text="Show decided", variable=self.show_decided, style="Card.TCheckbutton",
                        command=self._fill_inbox).pack(side=tk.RIGHT, padx=(0, 12))
        self.inbox_tree = ui.make_tree(self.app, card, [("#", 44), ("Student", 170), ("Type", 150), ("Course", 80),
                                                        ("Submitted", 130), ("Goes to", 90), ("Status", 90)],
                                       height=12, stretch_col="Student")
        self.inbox_tree.bind("<<TreeviewSelect>>", lambda _e: self._show_request(self.inbox_tree, self.inbox_rows,
                                                                                 self.inbox_detail))
        self.inbox_detail = tk.StringVar(master=self)
        ttk.Label(card, textvariable=self.inbox_detail, style="Card.TLabel", wraplength=1000,
                  justify=tk.LEFT).pack(anchor=tk.W, pady=(8, 0))
        return panel

    def _build_exams(self, parent: tk.Misc) -> ttk.Frame:
        panel = ttk.Frame(parent, style="Page.TFrame")
        card = self.card(panel)
        card.pack(fill=tk.BOTH, expand=True)
        top = ttk.Frame(card, style="CardBody.TFrame")
        top.pack(fill=tk.X, pady=(0, 8))
        self.ex_title = tk.StringVar(master=self, value="Final exam timetable")
        ttk.Label(top, textvariable=self.ex_title, style="CardTitle.TLabel").pack(side=tk.LEFT)
        self.ex_admin = ttk.Frame(top, style="CardBody.TFrame")
        ttk.Button(self.ex_admin, text="Generate timetable", style="Accent.TButton",
                   command=self.generate_exams).pack(side=tk.RIGHT)
        ttk.Button(self.ex_admin, text="Publish", style="Ghost.TButton",
                   command=lambda: self.publish_exams(True)).pack(side=tk.RIGHT, padx=(0, 8))
        ttk.Button(self.ex_admin, text="Hide", style="Ghost.TButton",
                   command=lambda: self.publish_exams(False)).pack(side=tk.RIGHT, padx=(0, 8))
        ttk.Button(self.ex_admin, text="Move exam…", style="Ghost.TButton",
                   command=self.move_exam_dialog).pack(side=tk.RIGHT, padx=(0, 8))
        ttk.Button(top, text="Export CSV", style="Ghost.TButton",
                   command=lambda: ui.export_tree_csv(self.app, self.ex_tree, "final_exams.csv")).pack(
            side=tk.RIGHT, padx=(0, 8))
        self.ex_tree = ui.make_tree(self.app, card, [("Date", 100), ("Day", 96), ("Time", 110), ("Course", 80),
                                                     ("Title", 260), ("Rooms", 180), ("Students", 70),
                                                     ("Published", 80)], height=14, stretch_col="Title")
        self.ex_note = tk.StringVar(master=self)
        ttk.Label(card, textvariable=self.ex_note, style="CardMuted.TLabel", wraplength=1000,
                  justify=tk.LEFT).pack(anchor=tk.W, pady=(8, 0))
        return panel

    def _build_teaching(self, parent: tk.Misc) -> ttk.Frame:
        panel = ttk.Frame(parent, style="Page.TFrame")
        panel.columnconfigure(0, weight=5, uniform="tg")
        panel.columnconfigure(1, weight=6, uniform="tg")
        panel.rowconfigure(0, weight=1)
        left = self.card(panel)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        top = ttk.Frame(left, style="CardBody.TFrame")
        top.pack(fill=tk.X, pady=(0, 8))
        self.tg_title = tk.StringVar(master=self, value="My sections")
        ttk.Label(top, textvariable=self.tg_title, style="CardTitle.TLabel").pack(side=tk.LEFT)
        self.publish_bar = ttk.Frame(left, style="CardBody.TFrame")
        ttk.Button(self.publish_bar, text="Publish all submitted", style="Accent.TButton",
                   command=self.publish_all).pack(side=tk.RIGHT)
        ttk.Button(self.publish_bar, text="Publish selected", style="Ghost.TButton",
                   command=self.publish_selected).pack(side=tk.RIGHT, padx=(0, 8))
        self.publish_bar.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))
        self.tg_tree = ui.make_tree(self.app, left, [("Course", 78), ("Sec", 36), ("Title", 160), ("Students", 64),
                                                     ("Grades", 130)], height=12, stretch_col="Title")
        self.tg_tree.configure(selectmode="extended")
        self.tg_tree.bind("<<TreeviewSelect>>", lambda _e: self._fill_roster())

        right = self.card(panel)
        right.grid(row=0, column=1, sticky="nsew")
        top = ttk.Frame(right, style="CardBody.TFrame")
        top.pack(fill=tk.X, pady=(0, 8))
        self.ro_title = tk.StringVar(master=self, value="Class list")
        ttk.Label(top, textvariable=self.ro_title, style="CardTitle.TLabel").pack(side=tk.LEFT)
        ttk.Button(top, text="Submit to registrar", style="Accent.TButton",
                   command=self.submit_grades).pack(side=tk.RIGHT)
        ttk.Button(top, text="Import from LMS", style="Ghost.TButton",
                   command=self.import_grades).pack(side=tk.RIGHT, padx=(0, 8))
        entry = ttk.Frame(right, style="CardBody.TFrame")
        entry.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))
        ttk.Label(entry, text="Total /100", style="CardMuted.TLabel").pack(side=tk.LEFT)
        self.total_var = tk.StringVar(master=self)
        te = ttk.Entry(entry, textvariable=self.total_var, width=8)
        te.pack(side=tk.LEFT, padx=(6, 12))
        te.bind("<Return>", lambda _e: self.save_grade())
        ttk.Label(entry, text="or grade", style="CardMuted.TLabel").pack(side=tk.LEFT)
        self.letter_var = tk.StringVar(master=self)
        lc = ttk.Combobox(entry, textvariable=self.letter_var, state="readonly", width=6,
                          values=[""] + list(GRADE_POINTS) + ["IC"])
        lc.pack(side=tk.LEFT, padx=(6, 12))
        self.app.register_combo(lc)
        ttk.Button(entry, text="Save grade", style="Ghost.TButton", command=self.save_grade).pack(side=tk.LEFT)
        self.ro_tree = ui.make_tree(self.app, right, [("Student", 190), ("ID", 90), ("Program", 60), ("Total", 60),
                                                      ("Grade", 60), ("Status", 90)], height=12, stretch_col="Student")
        self.ro_tree.bind("<<TreeviewSelect>>", lambda _e: self._roster_pick())
        return panel

    def _build_periods(self, parent: tk.Misc) -> ttk.Frame:
        panel = ttk.Frame(parent, style="Page.TFrame")
        card = self.card(panel)
        card.pack(fill=tk.X)
        top = ttk.Frame(card, style="CardBody.TFrame")
        top.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(top, text="Registration calendar", style="CardTitle.TLabel").pack(side=tk.LEFT)
        ttk.Button(top, text="Change dates…", style="Accent.TButton", command=self.period_dialog).pack(side=tk.RIGHT)
        self.per_tree = ui.make_tree(self.app, card, [("Period", 220), ("Opens", 140), ("Closes", 140),
                                                      ("Now", 120)], height=5, stretch_col="Period")
        self.per_rows: Dict[str, Dict[str, Any]] = {}
        ttk.Label(card, text="Students can add and drop courses during Registration and Add / drop, withdraw with a W "
                             "until the withdrawal deadline, and see a financial or academic hold that blocks "
                             "registration. Seats and waitlists are set per section on the Registration tab.",
                  style="CardMuted.TLabel", wraplength=1000, justify=tk.LEFT).pack(anchor=tk.W, pady=(8, 0))
        stats = self.card(panel)
        stats.pack(fill=tk.BOTH, expand=True, pady=(12, 0))
        ttk.Label(stats, text="Full sections and waitlists", style="CardTitle.TLabel").pack(anchor=tk.W, pady=(0, 8))
        self.full_tree = ui.make_tree(self.app, stats, [("Course", 80), ("Sec", 40), ("Title", 240), ("Seats", 80),
                                                        ("Registered", 90), ("Waitlist", 80)], height=8,
                                      stretch_col="Title")
        return panel

    # --------------------------------------------------------------- views
    def set_view(self, key: str, user: bool = False) -> None:
        if key not in self.views():
            key = self.views()[0] if self.views() else "overview"
        if user and key != self.view and getattr(self, "terms", None):
            # each view opens on the term it is usually about
            wanted = self._default_term_id(self.terms) if key == "register" else self._current_term_id(self.terms)
            if wanted and wanted != self.term_id and key in ("register", "teaching", "exams", "overview"):
                self.term_id = wanted
                self.term_var.set(next(t["name"] for t in self.terms if t["term_id"] == wanted))
        self.view = key
        for k, b in self.view_buttons.items():
            b.configure(style="SegActive.TButton" if k == key else "Seg.TButton")
        self.panels[key].tkraise()
        self._fill_view()

    def _layout_for_role(self) -> None:
        views = self.views()
        for b in self.view_buttons.values():
            b.pack_forget()
        for k in views:
            self.view_buttons[k].pack(side=tk.LEFT, padx=(0, 4), before=self.banner)
        labels = {"teaching": "Final grades" if self.role() == "teacher" else "Grades",
                  "inbox": "Requests to review" if self.role() == "teacher" else "Inbox"}
        for k, text in labels.items():
            self.view_buttons[k].configure(text=text)
        registrar = self.role() == "registrar"
        if registrar:
            self.student_box.pack(side=tk.LEFT, before=self.term_combo.master.winfo_children()[1])
            self.seats_btn.pack(side=tk.RIGHT, padx=(0, 8))
            self.waitlist_btn.pack(side=tk.RIGHT, padx=(0, 8))
            self.charge_btn.pack(side=tk.RIGHT, padx=(0, 8))
            self.cat_btn.pack(side=tk.RIGHT, padx=(0, 8))
            self.bal_card.grid(row=0, column=1, sticky="nsew", padx=(14, 0))
            self.ex_admin.pack(side=tk.RIGHT)
            self.publish_bar.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))
        else:
            self.student_box.pack_forget()
            for w in (self.seats_btn, self.waitlist_btn, self.charge_btn, self.cat_btn, self.ex_admin,
                      self.publish_bar):
                w.pack_forget()
            self.bal_card.grid_forget()

    def refresh(self) -> None:
        user = self.user
        if not user:
            return
        terms = self.sis.academics.list_terms()
        self.terms = terms
        self.term_combo["values"] = [t["name"] for t in terms]
        if self.term_id not in {t["term_id"] for t in terms}:
            self.term_id = (self._default_term_id(terms) if self.view == "register"
                            else self._current_term_id(terms))
        current = next((t for t in terms if t["term_id"] == self.term_id), None)
        self.term_var.set(current["name"] if current else "")
        role = self.role()
        if role == "student":
            self.subject = user
        elif role == "registrar":
            if self.subject is None or self.subject.get("user_id") == user["user_id"]:
                students = self.sis.students()
                self.subject = students[0] if students else None
            self._fill_student_combo()
        else:
            self.subject = None
        self._layout_for_role()
        self.set_view(self.view)

    def _default_term_id(self, terms: List[Dict[str, Any]]) -> Optional[int]:
        """The term whose registration is open, else the current one."""
        for t in terms:
            if self.sis.registration_window(t["term_id"])[0] in ("registration", "add_drop"):
                return t["term_id"]
        d = self.sis.academics.default_term()
        return d["term_id"] if d else (terms[0]["term_id"] if terms else None)

    def _current_term_id(self, terms: List[Dict[str, Any]]) -> Optional[int]:
        d = self.sis.academics.default_term()
        return d["term_id"] if d else (terms[0]["term_id"] if terms else None)

    def _pick_term(self) -> None:
        name = self.term_var.get()
        t = next((t for t in self.terms if t["name"] == name), None)
        if t:
            self.term_id = t["term_id"]
            self._fill_view()

    def _fill_student_combo(self, search: str = "") -> None:
        students = self.sis.students(search)
        self._students = students
        self.student_combo["values"] = [f"{s['username']} · {s['full_name']}" for s in students[:400]]
        if self.subject:
            self.student_var.set(f"{self.subject['username']} · {self.subject['full_name']}")

    def _search_students(self) -> None:
        text = self.student_var.get().split(" · ")[0]
        self._fill_student_combo(text)
        if len(self._students) == 1:
            self.subject = self._students[0]
            self.student_var.set(f"{self.subject['username']} · {self.subject['full_name']}")
            self._fill_view()
        else:
            self.student_combo.event_generate("<Down>")

    def _pick_student(self) -> None:
        username = self.student_var.get().split(" · ")[0]
        s = next((s for s in getattr(self, "_students", []) if s["username"] == username), None)
        if s:
            self.select_student(s["user_id"])

    def select_student(self, user_id: int) -> None:
        s = next((s for s in self.sis.students() if s["user_id"] == user_id), None)
        if s:
            self.subject = s
            self.student_var.set(f"{s['username']} · {s['full_name']}")
            self._fill_view()

    def _fill_view(self) -> None:
        fill = {"overview": self._fill_overview, "register": self._fill_register, "transcript": self._fill_transcript,
                "audit": self._fill_audit, "fees": self._fill_fees, "requests": self._fill_requests,
                "exams": self._fill_exams, "teaching": self._fill_teaching, "inbox": self._fill_inbox,
                "periods": self._fill_periods}[self.view]
        needs_subject = self.view in dict(STUDENT_VIEWS) and self.view != "exams"
        if needs_subject and not self.subject:
            self.banner_var.set("No student selected.")
            return
        if self.term_id is None and self.view in ("register", "exams", "teaching", "periods"):
            self.banner_var.set("No term yet: add courses on the Courses & Terms page.")
            return
        who = ""
        if self.role() == "registrar" and needs_subject and self.subject:
            who = f"{self.subject['full_name']} · "
        st = self.sis.standing(self.subject) if self.subject and needs_subject else None
        self.banner_var.set(who + (f"GPA {_gpa(st['gpa'])} · {st['standing']}" if st else ""))
        fill()

    # ------------------------------------------------------------- overview
    def _fill_overview(self) -> None:
        ov = self.sis.overview(self.subject, self.sis.academics.default_term() and None)
        self.t_gpa.set(_gpa(ov["gpa"]) + (" / 5" if ov["gpa"] is not None else ""))
        self.t_standing.set(ov["standing"])
        self.t_earned.set(str(ov["earned"]))
        self.t_term.set(f"{ov['credits_now']} / {ov['max_credits']}")
        self.t_balance.set(money(max(ov["balance"], 0)))
        term = ov["term"]
        self.ov_program.set(f"{ov['program']} · {term['name'] if term else ''}")
        lines = []
        for t in self.terms:
            state, text = self.sis.registration_window(t["term_id"])
            if state != "closed":
                lines.append(f"{t['name']}: {text}")
        if ov["open_requests"]:
            lines.append(f"{ov['open_requests']} request(s) waiting for a decision.")
        self.ov_window.set("\n".join(lines) or "Registration is closed.")
        self.ov_holds.set("\n".join(f"{k}: {v}" for k, v in ov["holds"]))
        exams = self.sis.my_exams(self.subject, term["term_id"]) if term else []
        self._fill(self.ov_exams, [(f"{datetime.date.fromisoformat(e['exam_date']):%a %d %b}", e["time_slot"],
                                    e["course_code"], e["rooms"]) for e in exams])
        notes = self.sis.notifications(self.subject)
        self._fill(self.ov_notes, [(_short(n["created_at"]), ("● " if not n["is_read"] else "") + n["message"])
                                   for n in notes])

    # ---------------------------------------------------------- registration
    def _fill_register(self) -> None:
        state, text = self.sis.registration_window(self.term_id)
        block = self.sis.registration_block(self.subject, self.term_id)
        self.reg_window.set(text + (f"   {block}" if block and block != text else ""))
        self.drop_btn.configure(text="Withdraw (W)" if state == "withdrawal" else "Drop")
        self._fill_sections()
        regs = self.sis.schedule(self.subject, self.term_id)
        self._fill(self.my_tree, [(r["course_code"], r["section"], r["schedule"], r["credits"]) for r in regs],
                   regs, self.my_rows)
        used = sum(r["credits"] for r in regs)
        self.credit_var.set(f"{len(regs)} courses · {used} of {self.sis.max_credits(self.subject, self.term_id)} "
                            "credits")
        wl = self.sis.my_waitlists(self.subject, self.term_id)
        self._fill(self.wl_tree, [(w["course_code"], w["section"], f"#{w['position']}", _short(w["added_at"]))
                                  for w in wl], wl, self.wl_rows)

    def _fill_sections(self) -> None:
        if self.term_id is None:
            return
        rows = self.sis.sections(self.term_id, self.sec_search.get())
        if self.open_only.get():
            rows = [r for r in rows if r["seats_left"] > 0]
        mine = {r["course_id"] for r in self.sis.schedule(self.subject, self.term_id)} if self.subject else set()
        self._fill(self.sec_tree, [
            (r["course_code"], r["section"], r["title"], r["credits"], r["schedule"], ", ".join(r["rooms"]),
             r["instructor"], f"{max(r['seats_left'], 0)} / {r['seats']}", r["waitlist"] or "") for r in rows],
            rows, self.sections_rows,
            tags=lambda i, v: (("top",) if rows[i]["course_id"] in mine else
                               ("high",) if rows[i]["seats_left"] <= 0 else ()))
        full = sum(1 for r in rows if r["seats_left"] <= 0)
        self.sec_count.set(f"{len(rows)} sections · {full} full (adding a full one puts you on its waitlist)")

    def add_section(self, course_id: int) -> Optional[Dict[str, Any]]:
        res = self._act(self.sis.register, self.subject, course_id)
        if res:
            self.app.toast(res["message"], "success" if res["status"] == "registered" else "info")
            self._fill_view()
        return res

    def add_selected(self) -> None:
        row = self._selected(self.sec_tree, self.sections_rows)
        if not row:
            self.app.toast("Select a section first.", "info")
            return
        self.add_section(row["course_id"])

    def drop_selected(self) -> None:
        row = self._selected(self.my_tree, self.my_rows)
        if not row:
            self.app.toast("Select one of your courses first.", "info")
            return
        state, _t = self.sis.registration_window(self.term_id)
        if state == "withdrawal" and not messagebox.askyesno(
                "Withdraw", f"Withdraw from {row['course_code']}? It shows as W on your transcript and the fees are "
                            "not refunded.", parent=self.winfo_toplevel()):
            return
        self.drop_registration(row["registration_id"])

    def drop_registration(self, registration_id: int) -> Optional[Dict[str, Any]]:
        res = self._act(self.sis.drop, self.subject, registration_id)
        if res:
            self.app.toast(res["message"], "success")
            self._fill_view()
        return res

    def leave_waitlist(self) -> None:
        row = self._selected(self.wl_tree, self.wl_rows)
        if row and self._act(self.sis.leave_waitlist, self.subject, row["waitlist_id"], ok="Left the waitlist") \
                is None:
            pass
        self._fill_view()

    def set_seats_dialog(self) -> None:
        row = self._selected(self.sec_tree, self.sections_rows)
        if not row:
            self.app.toast("Select a section first.", "info")
            return

        def submit(v: Dict[str, Any]) -> None:
            try:
                limit = int(v["seats"])
            except ValueError:
                raise SisError("Seats must be a whole number.")
            promoted = self.sis.set_seat_limit(self.user, row["course_id"], limit)
            if promoted:
                self.app.toast("From the waitlist: " + ", ".join(promoted), "success")

        d = FormDialog(self.winfo_toplevel(), f"Seats in {row['course_code']}-{row['section']}",
                       [("seats", "Seats", "entry", ())], {"seats": row["seats"]}, on_submit=submit,
                       intro=f"{row['seats'] - row['seats_left']} students are registered and {row['waitlist']} are "
                             "waiting. Raising the limit registers waitlisted students in order.",
                       palette=self.app.palette)
        d.wait_window()
        self._fill_view()

    def show_waitlist(self) -> None:
        row = self._selected(self.sec_tree, self.sections_rows)
        if not row:
            return
        wl = self.sis.waitlist(row["course_id"])
        text = "\n".join(f"{i + 1}. {w['full_name']} ({w['username']}), since {_short(w['added_at'])}"
                         for i, w in enumerate(wl)) or "Nobody is waiting."
        messagebox.showinfo(f"Waitlist {row['course_code']}-{row['section']}", text, parent=self.winfo_toplevel())

    # ------------------------------------------------------------ transcript
    def _fill_transcript(self) -> None:
        t = self.sis.transcript(self.subject)
        self.tr_gpa.set(_gpa(t["gpa"]))
        self.tr_earned.set(f"{t['earned']}" + (f" (+{t['in_progress']} in progress)" if t["in_progress"] else ""))
        self.tr_attempted.set(str(t["attempted"]))
        self.tr_standing.set(t["standing"])
        tree = self.tr_tree
        tree.delete(*tree.get_children())
        for i, term in enumerate(reversed(t["terms"])):
            note = term["standing"] + (" · Honours list" if term["honours"] else "")
            parent = tree.insert("", tk.END, text=term["term_name"], open=i < 3,
                                 values=(f"{len(term['courses'])} courses", term["term_credits"] or "", "", "",
                                         _gpa(term["term_gpa"]), _gpa(term["cum_gpa"]), note),
                                 tags=("top",))
            for c in term["courses"]:
                pts = GRADE_POINTS.get(c["grade"])
                tags = ("high",) if c["grade"] in ("F", "DN") else ("moderate",) if c["grade"] in ("W", "IP") else ()
                tree.insert(parent, tk.END, text=c["course_code"], tags=tags,
                            values=(c["title"], c["credits"], c["grade"],
                                    "" if pts is None else f"{pts * int(c['credits']):.2f}", "", "", ""))

    def open_transcript(self) -> Optional[str]:
        html = self.sis.transcript_html(self.subject)
        path = os.path.join(tempfile.gettempdir(), f"transcript_{self.subject['user_id']}.html")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(html)
        try:
            webbrowser.open("file://" + path)
        except Exception:  # pragma: no cover - no browser
            pass
        self.app.toast("Transcript opened in your browser. Print it to PDF from there.", "info")
        return path

    def request_official(self) -> None:
        self._act(self.sis.submit_request, self.subject, "Official transcript",
                  "Official transcript requested from the transcript page.", self.term_id,
                  ok="Request sent to the registrar")
        self._fill_view()

    # ---------------------------------------------------------- degree audit
    def _fill_audit(self) -> None:
        a = self.sis.degree_audit(self.subject)
        self.au_title.set(f"{a['program']}: {a['percent']}% complete")
        self.au_bar.configure(value=a["percent"])
        bits = [f"{a['done']} of {a['required']} credits done, {a['in_progress']} in progress, "
                f"{len(a['remaining'])} courses left."]
        if a["expected_graduation"]:
            bits.append(f"Expected graduation: {a['expected_graduation']}.")
        if not a["gpa_ok"]:
            bits.append("Your cumulative GPA must be at least 2.00 to graduate.")
        if a["can_graduate"]:
            bits.append("Every requirement is met: you can apply for graduation.")
        if a["outside_plan"]:
            bits.append("Not counted towards the plan: " + ", ".join(a["outside_plan"]) + ".")
        self.au_text.set(" ".join(bits))
        tree = self.au_tree
        tree.delete(*tree.get_children())
        for g in a["groups"]:
            parent = tree.insert("", tk.END, text=g["name"], open=g["done"] < g["required"], tags=("top",),
                                 values=(f"{g['done']} of {g['required']} credits"
                                         + (f", {g['in_progress']} in progress" if g["in_progress"] else ""),
                                         g["required"], "Complete" if g["done"] >= g["required"] else "", "", ""))
            for c in g["courses"]:
                status = c["status"] + (f" ({c['filled_by']})" if c["filled_by"] else "")
                tags = ("optimal",) if c["status"] == "Done" else ("moderate",) if c["status"] == "In progress" else ()
                tree.insert(parent, tk.END, text=c["course_code"], tags=tags,
                            values=(c["title"], c["credits"], status, c["grade"], c["year"] or ""))

    # ------------------------------------------------------------------ fees
    def _fill_fees(self) -> None:
        st = self.sis.statement(self.subject)
        self.f_balance.set(money(st["balance"]))
        self.f_overdue.set(money(st["overdue"]))
        self.f_due.set(st["next_due"] or "-")
        self.f_cat.set(FEE_SHORT.get(st["category"], st["category"]))
        lines = list(reversed(st["lines"]))
        self._fill(self.fee_tree, [(l["date"], l["description"], l["due"], money(l["amount"]), money(l["balance"]),
                                    l["ref"]) for l in lines],
                   tags=lambda i, v: ("optimal",) if lines[i]["kind"] == "Payment" else ())
        self.fee_note.set(FEE_CATEGORIES[st["category"]]["note"] + " Payments are simulated: no money moves and only "
                          "the last 4 digits of a card are kept.")
        if self.role() == "registrar":
            rows = self.sis.accounts_summary()
            rows.sort(key=lambda r: -r["overdue"] * 1000 - r["balance"])
            self._fill(self.bal_tree, [(r["full_name"], money(r["balance"]), money(r["overdue"])) for r in rows],
                       rows, self.balance_rows, tags=lambda i, v: ("high",) if rows[i]["overdue"] > 0 else ())

    def _open_balance(self) -> None:
        row = self._selected(self.bal_tree, self.balance_rows)
        if row:
            self.select_student(row["user_id"])

    def pay(self, amount: Any, method: str, card: str = "", expiry: str = "", cvv: str = "") -> Optional[Dict]:
        res = self.sis.pay(self.subject, amount, method, card, expiry, cvv)
        self.app.toast(f"Paid {money(res['amount'])}. Receipt {res['receipt']}.", "success")
        self._fill_view()
        return res

    def pay_dialog(self) -> None:
        st = self.sis.statement(self.subject)
        if st["balance"] <= 0:
            self.app.toast("Nothing to pay: your balance is zero.", "info")
            return
        fields = [("amount", "Amount (SAR)", "entry", ()), ("method", "Payment method", "combo", PAYMENT_METHODS),
                  ("card", "Card number (cards only)", "entry", ()), ("expiry", "Expiry MM/YY", "entry", ()),
                  ("cvv", "Security code", "password", ())]

        def submit(v: Dict[str, Any]) -> None:
            if v["method"] not in CARD_METHODS:
                v["card"] = v["expiry"] = v["cvv"] = ""
            self.pay(v["amount"], v["method"], v["card"], v["expiry"], v["cvv"])

        FormDialog(self.winfo_toplevel(), "Pay your fees", fields,
                   {"amount": f"{st['balance']:.2f}", "method": PAYMENT_METHODS[0]}, on_submit=submit,
                   submit_text="Pay", palette=self.app.palette,
                   intro=f"Balance {money(st['balance'])}. This is a simulated payment page: try the test card "
                         "4111 1111 1111 1111 with any future expiry and code.").wait_window()

    def charge_dialog(self) -> None:
        def submit(v: Dict[str, Any]) -> None:
            self.sis.add_charge(self.user, self.subject["user_id"], v["category"], v["description"], v["amount"],
                                v["due"] or None)

        FormDialog(self.winfo_toplevel(), f"Charge or credit for {self.subject['full_name']}",
                   [("category", "Type", "combo", ("Fine", "Housing", "Other", "Waiver", "Refund")),
                    ("description", "Description", "entry", ()), ("amount", "Amount (SAR, negative for a credit)",
                                                                   "entry", ()),
                    ("due", "Due date (YYYY-MM-DD)", "entry", ())],
                   {"category": "Other", "due": (datetime.date.today() + datetime.timedelta(days=14)).isoformat()},
                   on_submit=submit, palette=self.app.palette).wait_window()
        self._fill_view()

    def category_dialog(self) -> None:
        def submit(v: Dict[str, Any]) -> None:
            self.sis.set_fee_category(self.user, self.subject["user_id"], v["category"])

        FormDialog(self.winfo_toplevel(), "Fee category", [("category", "Category", "combo", list(FEE_CATEGORIES))],
                   {"category": self.sis.fee_category(self.subject)}, on_submit=submit,
                   intro="Changing the category recalculates the tuition of every term.",
                   palette=self.app.palette).wait_window()
        self._fill_view()

    # -------------------------------------------------------------- requests
    def _fill_requests(self) -> None:
        rows = self.sis.my_requests(self.subject)
        self._fill(self.req_tree, [(r["request_id"], r["kind"], r["course_code"], _short(r["submitted_at"]),
                                    r["route"], r["status"], r["decision_note"]) for r in rows], rows,
                   self.request_rows,
                   tags=lambda i, v: {"Approved": ("optimal",), "Rejected": ("high",),
                                      "Cancelled": ("cancelled",)}.get(rows[i]["status"], ()))
        self.req_detail.set("Pick a request to see it. " + " ".join(
            f"{k}: {v[2]}" for k, v in list(REQUEST_KINDS.items())[:0]))

    def _show_request(self, tree: ttk.Treeview, rows: Dict[str, Dict[str, Any]], var: tk.StringVar) -> None:
        r = self._selected(tree, rows)
        if not r:
            return
        text = f"#{r['request_id']} {r['kind']} by {r['full_name']} ({r['username']})"
        if r["course_code"]:
            text += f" for {r['course_code']}"
        text += f", {r['term_name'] or ''}. Reason: {r['reason']}"
        if r["details"]:
            text += f" Details: {r['details']}."
        if r["attachment"]:
            text += f" Attachment: {r['attachment']}."
        if r["status"] not in ("Submitted",):
            text += f" {r['status']} {_short(r['decided_at'])}" + (f" by {r['decided_by_name']}"
                                                                    if r.get("decided_by_name") else "")
            if r["decision_note"]:
                text += f": {r['decision_note']}"
        var.set(text)

    def new_request(self, kind: str, reason: str, course: str = "", details: str = "",
                    attachment: str = "") -> int:
        rid = self.sis.submit_request(self.subject, kind, reason, self.term_id, course, details, attachment)
        self.app.toast(f"Request #{rid} sent to the {REQUEST_KINDS[kind][1].lower()}.", "success")
        self._fill_view()
        return rid

    def request_dialog(self) -> None:
        courses = [r["course_code"] for r in self.sis.schedule(self.subject, self.term_id)] if self.term_id else []
        with self.sis._lock:
            courses += [r[0] for r in self.sis.conn.execute(
                "SELECT DISTINCT course_code FROM sis_grades WHERE user_id = ? AND status = 'Published' AND grade != 'W'"
                " ORDER BY course_code", (self.subject["user_id"],)) if r[0] not in courses]
        attach: Dict[str, str] = {"path": ""}

        def submit(v: Dict[str, Any]) -> None:
            self.new_request(v["kind"], v["reason"], v["course"], v["details"], os.path.basename(attach["path"]))

        dlg = FormDialog(self.winfo_toplevel(), "New request",
                         [("kind", "Request", "combo", list(REQUEST_KINDS)), ("course", "Course (if needed)", "combo",
                                                                              [""] + courses),
                          ("reason", "Reason", "entry", ()),
                          ("details", "Details (for a change of program: CS, AI, CIS or CYS)", "entry", ())],
                         {"kind": "Absence excuse"}, on_submit=submit, submit_text="Send request",
                         intro="Absence excuses, make-up exams and grade appeals go to the course instructor; the "
                               "rest go to the registrar. You'll get a notification when it is decided.",
                         palette=self.app.palette)

        def pick() -> None:
            path = filedialog.askopenfilename(parent=dlg, title="Attach a document")
            if path:
                attach["path"] = path
                btn.configure(text="Attached: " + os.path.basename(path)[:30])

        btn = ttk.Button(dlg.winfo_children()[0], text="Attach a document…", style="Ghost.TButton", command=pick)
        btn.grid(row=99, column=0, sticky="w", pady=(10, 0))
        dlg.wait_window()

    def cancel_request(self) -> None:
        r = self._selected(self.req_tree, self.request_rows)
        if r:
            self._act(self.sis.cancel_request, self.subject, r["request_id"], ok="Request cancelled")
            self._fill_view()

    # ----------------------------------------------------------------- inbox
    def _fill_inbox(self) -> None:
        rows = self.sis.inbox(self.user, include_decided=self.show_decided.get())
        self._fill(self.inbox_tree, [(r["request_id"], r["full_name"], r["kind"], r["course_code"],
                                      _short(r["submitted_at"]), r["route"], r["status"]) for r in rows], rows,
                   self.inbox_rows,
                   tags=lambda i, v: {"Approved": ("optimal",), "Rejected": ("high",)}.get(rows[i]["status"], ()))
        waiting = sum(1 for r in rows if r["status"] == "Submitted")
        self.inbox_detail.set(f"{waiting} request(s) waiting for you. Pick one to read it, then approve or reject.")

    def decide(self, request_id: int, approve: bool, note: str = "") -> Optional[str]:
        res = self._act(self.sis.decide, self.user, request_id, approve, note)
        if res:
            self.app.toast(res, "success" if approve else "info")
            self._fill_view()
        return res

    def decide_selected(self, approve: bool) -> None:
        r = self._selected(self.inbox_tree, self.inbox_rows)
        if not r:
            self.app.toast("Select a request first.", "info")
            return
        note = simpledialog.askstring("Approve" if approve else "Reject",
                                      "Note to the student (optional):" if approve else "Why is it rejected?",
                                      parent=self.winfo_toplevel())
        if note is None:
            return
        self.decide(r["request_id"], approve, note)

    # ----------------------------------------------------------------- exams
    def _fill_exams(self) -> None:
        registrar = self.role() == "registrar"
        if registrar:
            rows = self.sis.exams(self.term_id)
            self.ex_title.set("Final exam timetable (all courses)")
        else:
            who = self.subject if self.role() == "student" else self.user
            rows = self.sis.my_exams(who, self.term_id)
            self.ex_title.set("My final exams")
        self._fill(self.ex_tree, [(e["exam_date"], e["day"], e["time_slot"], e["course_code"], e["title"], e["rooms"],
                                   e["students"], "Yes" if e["published"] else "No") for e in rows], rows,
                   self.exam_rows)
        o, c = self.sis.periods(self.term_id)["exams"]
        note = f"Final exams run {o:%a %d %b} to {c:%a %d %b %Y}."
        if registrar:
            clashes = self.sis.exam_clashes(self.term_id)
            note += f" {len(rows)} exams; " + (f"{len(clashes)} student clash(es): " + "; ".join(
                f"{x['student']} ({x['courses']})" for x in clashes[:3]) if clashes else "no student has two exams at "
                                                                                      "the same time.")
        elif not rows:
            note += " The timetable is not published yet."
        self.ex_note.set(note)

    def generate_exams(self) -> None:
        rep = self._act(self.sis.generate_exams, self.user, self.term_id)
        if rep:
            self.app.toast(rep.summary(), "success")
            self._fill_view()

    def publish_exams(self, published: bool) -> None:
        n = self._act(self.sis.publish_exams, self.user, self.term_id, published)
        if n is not None:
            self.app.toast(f"{n} exams {'published' if published else 'hidden'}.", "success")
            self._fill_view()

    def move_exam_dialog(self) -> None:
        ex = self._selected(self.ex_tree, self.exam_rows)
        if not ex:
            self.app.toast("Select an exam first.", "info")
            return

        def submit(v: Dict[str, Any]) -> None:
            warnings = self.sis.move_exam(self.user, ex["exam_id"], v["date"], v["slot"])
            if warnings:
                self.app.toast(f"Moved, but {len(warnings)} student(s) now have a clash.", "warning")

        days = [d.isoformat() for d in self.sis.exam_days(self.term_id)]
        FormDialog(self.winfo_toplevel(), f"Move the {ex['course_code']} exam",
                   [("date", "Date", "combo", days), ("slot", "Time", "combo", EXAM_SLOTS)],
                   {"date": ex["exam_date"], "slot": ex["time_slot"]}, on_submit=submit,
                   palette=self.app.palette).wait_window()
        self._fill_view()

    # ---------------------------------------------------------------- grades
    def _fill_teaching(self) -> None:
        registrar = self.role() == "registrar"
        rows = self.sis.teaching(self.user, self.term_id)
        if registrar:
            rows = [r for r in rows if r["students"]]
        self.tg_title.set("Every section" if registrar else "My sections")
        keep = {self.teach_rows[i]["course_id"] for i in self.tg_tree.selection() if i in self.teach_rows}
        self._fill(self.tg_tree, [(r["course_code"], r["section"], r["title"], r["students"], r["grade_status"])
                                  for r in rows], rows, self.teach_rows,
                   tags=lambda i, v: {"Published": ("optimal",), "Submitted": ("top",)}.get(rows[i]["grade_status"],
                                                                                            ()))
        again = [iid for iid, r in self.teach_rows.items() if r["course_id"] in keep]
        if again:
            self.tg_tree.selection_set(again)
        self._fill_roster()

    def _section(self) -> Optional[Dict[str, Any]]:
        sel = self.tg_tree.selection()
        return self.teach_rows.get(sel[0]) if sel else None

    def _fill_roster(self) -> None:
        sec = self._section()
        if not sec:
            self.ro_title.set("Class list: pick a section")
            self._fill(self.ro_tree, [], [], self.roster_rows)
            return
        rows = self.sis.roster(self.user, sec["course_id"])
        self.ro_title.set(f"{sec['course_code']}-{sec['section']} · {len(rows)} students")
        self._fill(self.ro_tree, [(r["full_name"], r["username"], r["program"],
                                   "" if r["total"] is None else r["total"], r["grade"] or "", r["status"] or "")
                                  for r in rows], rows, self.roster_rows)

    def _roster_pick(self) -> None:
        r = self._selected(self.ro_tree, self.roster_rows)
        if r:
            self.total_var.set("" if r["total"] is None else str(r["total"]))
            self.letter_var.set("" if r["total"] is not None else (r["grade"] or ""))

    def save_grade(self) -> None:
        sec = self._section()
        sel = self.ro_tree.selection()
        r = self.roster_rows.get(sel[0]) if sel else None
        if not sec or not r:
            self.app.toast("Pick a section and a student first.", "info")
            return
        letter = self._act(self.sis.enter_grade, self.user, sec["course_id"], r["user_id"],
                           self.total_var.get().strip() or None, self.letter_var.get())
        if letter is None:
            return
        index = self.ro_tree.index(sel[0])
        self._fill_teaching()
        kids = self.ro_tree.get_children()
        if index + 1 < len(kids):  # move on to the next student
            self.ro_tree.selection_set(kids[index + 1])
            self.ro_tree.focus(kids[index + 1])
            self.ro_tree.see(kids[index + 1])
        self.total_var.set("")
        self.letter_var.set("")

    def import_grades(self) -> None:
        sec = self._section()
        if sec:
            n = self._act(self.sis.import_grades, self.user, sec["course_id"])
            if n is not None:
                self.app.toast(f"{n} totals imported as draft grades.", "success")
                self._fill_teaching()

    def submit_grades(self) -> None:
        sec = self._section()
        if sec:
            n = self._act(self.sis.submit_grades, self.user, sec["course_id"])
            if n is not None:
                self.app.toast(f"{n} grades sent to the registrar for publishing.", "success")
                self._fill_teaching()

    def publish_selected(self) -> None:
        ids = [self.teach_rows[i]["course_id"] for i in self.tg_tree.selection() if i in self.teach_rows]
        n = self._act(self.sis.publish_grades, self.user, ids)
        if n is not None:
            self.app.toast(f"{n} grades published.", "success")
            self._fill_teaching()

    def publish_all(self) -> None:
        ids = [r["course_id"] for r in self.teach_rows.values() if r["submitted"]]
        n = self._act(self.sis.publish_grades, self.user, ids)
        if n is not None:
            self.app.toast(f"{n} grades published in {len(ids)} sections.", "success")
            self._fill_teaching()

    # --------------------------------------------------------------- periods
    def _fill_periods(self) -> None:
        p = self.sis.periods(self.term_id)
        today = datetime.date.today()
        rows = [{"period": k, "opens": p[k][0], "closes": p[k][1]} for k, _n in PERIODS]
        self._fill(self.per_tree, [(PERIOD_NAMES[r["period"]], f"{r['opens']:%a %d %b %Y}", f"{r['closes']:%a %d %b %Y}",
                                    "Open" if r["opens"] <= today <= r["closes"] else
                                    "Upcoming" if today < r["opens"] else "Closed") for r in rows], rows,
                   self.per_rows, tags=lambda i, v: ("optimal",) if v[3] == "Open" else ())
        secs = [s for s in self.sis.sections(self.term_id) if s["seats_left"] <= 0 or s["waitlist"]]
        self._fill(self.full_tree, [(s["course_code"], s["section"], s["title"], s["seats"],
                                     s["seats"] - s["seats_left"], s["waitlist"]) for s in secs])

    def period_dialog(self) -> None:
        row = self._selected(self.per_tree, self.per_rows) or next(iter(self.per_rows.values()), None)
        if not row:
            return

        def submit(v: Dict[str, Any]) -> None:
            key = next(k for k, n in PERIODS if n == v["period"])
            self.sis.set_period(self.user, self.term_id, key, v["opens"], v["closes"])

        FormDialog(self.winfo_toplevel(), "Registration calendar",
                   [("period", "Period", "combo", [n for _k, n in PERIODS]), ("opens", "Opens (YYYY-MM-DD)", "entry", ()),
                    ("closes", "Closes (YYYY-MM-DD)", "entry", ())],
                   {"period": PERIOD_NAMES[row["period"]], "opens": row["opens"].isoformat(),
                    "closes": row["closes"].isoformat()}, on_submit=submit,
                   palette=self.app.palette).wait_window()
        self._fill_view()


def add_sis_page(app: "ui.ResourceOptimizerApp") -> None:
    app.add_page("records", "Student Records", SIS_ICON, lambda m: StudentRecordsPage(m, app))
