"""Study Planner page: AI advisor chat, automatic course registration, year-by-year plan and prerequisites."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any, Dict, List, Optional

from . import gui as ui
from .academics import DAY_NAMES, TEACHING_DAYS, TERM_NAMES
from .advisor import (
    DEFAULT_ELECTIVES, DEFAULT_MAX_CREDITS, ELECTIVES_REQUIRED, MAX_CREDITS, MIN_CREDITS, PROGRAM, PROGRAM_NAME,
    AdvisorError, AdvisorService, RegistrationResult, StudyPlan, elective_courses, longest_chain, prerequisite_tree,
    program_credits, unlocks, year_of_study,
)

PLANNER_ICON = "◎"
VIEWS = (("register", "Auto-register"), ("plan", "Study plan"), ("catalog", "Prerequisites"))
EXAMPLES = ("Register everything I can take", "Register my plan", "What do I need for Deep Learning?",
            "Sign me up for Calculus I")
PICK, NO_PICK = "☑", "☐"


class PlannerPage(ui.Page):
    title = "Study Planner"
    subtitle = ("Your AI advisor: signs you up for the courses you want without clashes, plans every year until "
                "graduation and shows what each course needs and opens.")

    def __init__(self, master: tk.Misc, app: "ui.ResourceOptimizerApp"):
        super().__init__(master, app)
        self.svc = AdvisorService(app.db, app.academics)
        self.terms: List[Dict[str, Any]] = []
        self.term_id: Optional[int] = None
        self.view = "register"
        self.picked: set = set()
        self.options: List[Dict[str, Any]] = []
        self.regs: List[Dict[str, Any]] = []
        self.plan: Optional[StudyPlan] = None
        self.catalog_rows: List[Dict[str, Any]] = []

        self.term_bar = ttk.Frame(self.head, style="Page.TFrame")
        self.term_bar.place(relx=1.0, rely=0.0, anchor="ne")
        self.term_buttons: Dict[int, ttk.Button] = {}

        # ---- advisor chat
        chat = self.card(padding=(18, 14))
        chat.pack(fill=tk.X, pady=(0, 12))
        row = ttk.Frame(chat, style="CardBody.TFrame")
        row.pack(fill=tk.X)
        ttk.Label(row, text=ui.ICONS["search"] + "  Ask the advisor", style="CardTitleSmall.TLabel").pack(side=tk.LEFT, padx=(0, 10))
        self.ask_var = tk.StringVar(master=self)
        self.ask_entry = ttk.Entry(row, textvariable=self.ask_var, style="Search.TEntry")
        self.ask_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=3)
        self.ask_entry.bind("<Return>", lambda _e: self.ask())
        ttk.Button(row, text="Ask", style="Accent.TButton", command=self.ask).pack(side=tk.LEFT, padx=(10, 0))
        ttk.Label(row, text="Max credits", style="CardMuted.TLabel").pack(side=tk.LEFT, padx=(16, 6))
        self.max_var = tk.StringVar(master=self, value=str(app.settings.get("planner_max_credits", DEFAULT_MAX_CREDITS)))
        ttk.Spinbox(row, from_=MIN_CREDITS, to=MAX_CREDITS, textvariable=self.max_var, width=4,
                    command=self._on_max_change).pack(side=tk.LEFT)
        chips = ttk.Frame(chat, style="CardBody.TFrame")
        chips.pack(fill=tk.X, pady=(10, 0))
        ttk.Label(chips, text="Try:", style="CardMuted.TLabel").pack(side=tk.LEFT, padx=(0, 6))
        for ex in EXAMPLES:
            ttk.Button(chips, text=ex, style="Chip.TButton",
                       command=lambda q=ex: (self.ask_var.set(q), self.ask())).pack(side=tk.LEFT, padx=(0, 6))
        self.answer_var = tk.StringVar(master=self, value="Tell me which courses you want, in plain English.")
        self.answer = ttk.Label(chat, textvariable=self.answer_var, style="Card.TLabel", wraplength=1000, justify=tk.LEFT)
        self.answer.pack(anchor=tk.W, fill=tk.X, pady=(10, 0))
        chat.bind("<Configure>", lambda e: self.answer.configure(wraplength=max(300, e.width - 40)))

        # ---- view switcher and progress strip
        seg = ttk.Frame(self, style="Page.TFrame")
        seg.pack(fill=tk.X, pady=(0, 10))
        self.view_buttons: Dict[str, ttk.Button] = {}
        for key, label in VIEWS:
            b = ttk.Button(seg, text=label, style="Seg.TButton", command=lambda k=key: self.set_view(k))
            b.pack(side=tk.LEFT, padx=(0, 4))
            self.view_buttons[key] = b
        self.stats_var = tk.StringVar(master=self, value=PROGRAM_NAME)
        ttk.Label(seg, textvariable=self.stats_var, style="PageMuted.TLabel").pack(side=tk.RIGHT)

        self.stack = ttk.Frame(self, style="Page.TFrame")
        self.stack.pack(fill=tk.BOTH, expand=True)
        self.stack.rowconfigure(0, weight=1)
        self.stack.columnconfigure(0, weight=1)
        self.panels: Dict[str, ttk.Frame] = {
            "register": self._build_register(self.stack),
            "plan": self._build_plan(self.stack),
            "catalog": self._build_catalog(self.stack),
        }
        for p in self.panels.values():
            p.grid(row=0, column=0, sticky="nsew")

    # ------------------------------------------------------------ builders
    def _build_register(self, parent: tk.Misc) -> ttk.Frame:
        panel = ttk.Frame(parent, style="Page.TFrame")
        panel.columnconfigure(0, weight=6, uniform="preg")
        panel.columnconfigure(1, weight=5, uniform="preg")
        panel.rowconfigure(0, weight=1)

        left = self.card(panel)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        head = ttk.Frame(left, style="CardBody.TFrame")
        head.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(head, text="Courses this term", style="CardTitle.TLabel").pack(side=tk.LEFT)
        self.only_open = tk.BooleanVar(master=self, value=False)
        ttk.Checkbutton(head, text="Only courses I can take", variable=self.only_open, style="Card.TCheckbutton",
                        command=self._fill_options).pack(side=tk.RIGHT)
        self.opt_tree = ui.make_tree(self.app, left, [("Pick", 44), ("Course", 82), ("Title", 200), ("Cr", 36),
                                                      ("Status", 190)], height=10, stretch_col="Title")
        self.opt_tree.bind("<Button-1>", lambda e: self.toggle_pick(self.opt_tree.identify_row(e.y)), add=True)
        self.opt_tree.bind("<space>", lambda _e: self.toggle_pick(self.opt_tree.focus()))
        bar = ttk.Frame(left, style="CardBody.TFrame")
        bar.pack(fill=tk.X, pady=(10, 0))
        self.pick_var = tk.StringVar(master=self)
        ttk.Label(bar, textvariable=self.pick_var, style="CardMuted.TLabel").pack(side=tk.LEFT)
        ttk.Button(bar, text="Auto-register selected", style="Accent.TButton",
                   command=self.register_picked).pack(side=tk.RIGHT)
        ttk.Button(bar, text="Clear", style="Ghost.TButton", command=self.clear_picks).pack(side=tk.RIGHT, padx=(0, 8))
        ttk.Button(bar, text="Pick all I can take", style="Ghost.TButton",
                   command=self.pick_eligible).pack(side=tk.RIGHT, padx=(0, 8))
        ttk.Button(bar, text="Pick my plan", style="Ghost.TButton", command=self.pick_plan).pack(side=tk.RIGHT, padx=(0, 8))

        right = self.card(panel)
        right.grid(row=0, column=1, sticky="nsew")
        top = ttk.Frame(right, style="CardBody.TFrame")
        top.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(top, text="My timetable", style="CardTitle.TLabel").pack(side=tk.LEFT)
        ttk.Button(top, text="Drop", style="Ghost.TButton", command=self.drop_selected).pack(side=tk.RIGHT)
        ttk.Button(top, text="Export CSV", style="Ghost.TButton",
                   command=lambda: ui.export_tree_csv(self.app, self.reg_tree, "my_courses.csv")).pack(side=tk.RIGHT, padx=(0, 8))
        self.reg_tree = ui.make_tree(self.app, right, [("Course", 80), ("Sec", 36), ("Meets", 160), ("Room", 80),
                                                       ("Cr", 34)], height=5, stretch_col="Meets")
        days = [DAY_NAMES[d][:3] for d in TEACHING_DAYS]
        self.my_title = tk.StringVar(master=self, value="WEEK")
        ttk.Label(right, textvariable=self.my_title, style="CardCaption.TLabel").pack(anchor=tk.W, pady=(10, 4))
        self.week_tree = ui.make_tree(self.app, right, [("Time", 58)] + [(d, 66) for d in days], height=5)
        return panel

    def _build_plan(self, parent: tk.Misc) -> ttk.Frame:
        panel = self.card(parent)
        head = ttk.Frame(panel, style="CardBody.TFrame")
        head.pack(fill=tk.X, pady=(0, 8))
        self.plan_title = tk.StringVar(master=self, value="Study plan")
        ttk.Label(head, textvariable=self.plan_title, style="CardTitle.TLabel").pack(side=tk.LEFT)
        ttk.Button(head, text="Export CSV", style="Ghost.TButton", command=self.export_plan).pack(side=tk.RIGHT)
        ttk.Button(head, text="Choose electives", style="Ghost.TButton",
                   command=self.choose_electives).pack(side=tk.RIGHT, padx=(0, 8))
        ttk.Button(head, text="Register this term's plan", style="Accent.TButton",
                   command=self.register_plan).pack(side=tk.RIGHT, padx=(0, 8))
        self.plan_info = tk.StringVar(master=self)
        info = ttk.Label(panel, textvariable=self.plan_info, style="CardMuted.TLabel", wraplength=900, justify=tk.LEFT)
        info.pack(anchor=tk.W, fill=tk.X, pady=(0, 8))
        panel.bind("<Configure>", lambda e: info.configure(wraplength=max(300, e.width - 40)))
        self.plan_tree = ui.make_tree(self.app, panel, [("Title", 260), ("Cr", 40), ("Needs", 200), ("Opens", 220),
                                                        ("Note", 120)], height=14, stretch_col="Title")
        self.plan_tree.configure(show="tree headings")
        self.plan_tree.column("#0", width=300, minwidth=160, stretch=False)
        self.plan_tree.heading("#0", text="Term / course", anchor=tk.W)
        return panel

    def _build_catalog(self, parent: tk.Misc) -> ttk.Frame:
        panel = ttk.Frame(parent, style="Page.TFrame")
        panel.columnconfigure(0, weight=7, uniform="pcat")
        panel.columnconfigure(1, weight=4, uniform="pcat")
        panel.rowconfigure(0, weight=1)
        left = self.card(panel)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        head = ttk.Frame(left, style="CardBody.TFrame")
        head.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(head, text="Program courses", style="CardTitle.TLabel").pack(side=tk.LEFT)
        ttk.Button(head, text="Mark not passed", style="Ghost.TButton",
                   command=lambda: self.mark_passed(False)).pack(side=tk.RIGHT)
        ttk.Button(head, text="Mark passed", style="Accent.TButton",
                   command=lambda: self.mark_passed(True)).pack(side=tk.RIGHT, padx=(0, 8))
        self.cat_tree = ui.make_tree(self.app, left, [("Course", 76), ("Title", 180), ("Cr", 34), ("Year", 46),
                                                      ("Offered", 60), ("Status", 140), ("Needs", 140)],
                                     height=14, stretch_col="Title")
        self.cat_tree.configure(selectmode="extended")
        self.cat_tree.bind("<<TreeviewSelect>>", lambda _e: self._show_course())
        self.cat_tree.bind("<Double-1>", lambda _e: self.mark_passed(None))
        ttk.Label(left, text="Double-click a course to mark it passed or not passed.",
                  style="CardMuted.TLabel").pack(anchor=tk.W, pady=(8, 0))
        right = self.card(panel)
        right.grid(row=0, column=1, sticky="nsew")
        self.course_title = tk.StringVar(master=self, value="Select a course")
        ttk.Label(right, textvariable=self.course_title, style="CardTitle.TLabel", wraplength=380).pack(anchor=tk.W)
        self.course_info = tk.StringVar(master=self)
        ttk.Label(right, textvariable=self.course_info, style="CardMuted.TLabel", wraplength=380,
                  justify=tk.LEFT).pack(anchor=tk.W, pady=(4, 8))
        self.tree_text = tk.Text(right, height=14, wrap=tk.NONE, bd=0, highlightthickness=0, padx=10, pady=8)
        self.tree_text.pack(fill=tk.BOTH, expand=True)
        self.tree_text.configure(state=tk.DISABLED)
        self.app.on_theme_change(self._theme_text)
        return panel

    def _theme_text(self) -> None:
        p = self.app.palette
        self.tree_text.configure(bg=p["surface_alt"], fg=p["text"], font=self.app.fonts["mono"],
                                 insertbackground=p["text"])
        self.tree_text.tag_configure("done", foreground=p["success"])
        self.tree_text.tag_configure("todo", foreground=p["muted"])
        for tree in (self.opt_tree, self.cat_tree, self.plan_tree):
            tree.tag_configure("term", foreground=p["primary"] if p["name"] == "light" else p["text"],
                               font=self.app.fonts["body_bold"])

    # ---------------------------------------------------------------- data
    @property
    def user(self) -> Dict[str, Any]:
        return self.app.acting_user() or self.app.current_user or {}

    @property
    def term(self) -> Optional[Dict[str, Any]]:
        return next((t for t in self.terms if t["term_id"] == self.term_id), None)

    @property
    def max_credits(self) -> int:
        try:
            return max(MIN_CREDITS, min(MAX_CREDITS, int(self.max_var.get())))
        except (TypeError, ValueError):
            return DEFAULT_MAX_CREDITS

    @property
    def electives(self) -> List[str]:
        saved = self.app.settings.get("planner_electives", {}).get(str(self.user.get("user_id")))
        return list(saved) if saved else list(DEFAULT_ELECTIVES)

    def _on_max_change(self) -> None:
        self.app.settings["planner_max_credits"] = self.max_credits
        self.refresh()

    def refresh(self) -> None:
        self.terms = self.app.academics.academic_year_terms()
        if self.term_id not in {t["term_id"] for t in self.terms}:
            current = self.app.academics.default_term()
            self.term_id = current["term_id"] if current else (self.terms[0]["term_id"] if self.terms else None)
        self._build_term_buttons()
        for key, b in self.view_buttons.items():
            b.configure(style="SegActive.TButton" if key == self.view else "Seg.TButton")
        self.panels[self.view].tkraise()
        if not self.user.get("user_id") or self.term_id is None:
            return
        self.options = self.svc.course_options(self.user, self.term_id)
        self.regs = self.svc.registrations(self.user, self.term_id)
        self.plan = self.svc.study_plan(self.user, self.term_id, self.electives, self.max_credits)
        passed = self.svc.passed_credits(self.user)
        total = program_credits(self.electives)
        credits = sum(r["credits"] for r in self.regs)
        grad = self.plan.graduation
        self.stats_var.set("  ·  ".join([
            f"Year {year_of_study(passed)}", f"{passed}/{total} credits passed", f"{credits} credits this term",
            (f"Graduates {TERM_NAMES.get(grad.term_number, '')} {grad.academic_year}" if grad else "All courses passed")]))
        self.picked &= {o["course_code"] for o in self.options if o["eligible"]}
        self._fill_options()
        self._fill_regs()
        self._fill_plan()
        self._fill_catalog()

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
        self.picked.clear()
        self.refresh()

    def set_view(self, view: str) -> None:
        self.view = view
        self.refresh()

    # ------------------------------------------------------------- fills
    def _shown_options(self) -> List[Dict[str, Any]]:
        rows = [o for o in self.options if o["sections"] or o["in_program"]]
        if self.only_open.get():
            rows = [o for o in rows if o["eligible"]]
        order = {"Registered": 0, "Can register": 1}
        return sorted(rows, key=lambda o: (order.get(o["status"], 2 if o["status"].startswith("Needs") else 3),
                                           o["year"] or 9, o["course_code"]))

    def _fill_options(self) -> None:
        rows = self._shown_options()
        self._opt_rows = rows

        def tags(i: int, _v: Any) -> tuple:
            st = rows[i]["status"]
            if st == "Registered":
                return ("optimal",)
            if rows[i]["eligible"]:
                return ()
            return ("moderate",) if st.startswith("Needs") else ("cancelled",)

        ui.fill_tree(self.opt_tree, [(
            PICK if o["course_code"] in self.picked else ("✓" if o["status"] == "Registered" else (NO_PICK if o["eligible"] else "")),
            o["course_code"], o["title"], o["credits"], o["status"]) for o in rows], tags)
        cr = sum(o["credits"] for o in self.options if o["course_code"] in self.picked)
        self.pick_var.set(f"{len(self.picked)} picked, {cr} credits" if self.picked else "Click ☐ to pick courses")

    def _fill_regs(self) -> None:
        n = sum(r["credits"] for r in self.regs)
        self.my_title.set(f"WEEK · {len(self.regs)} COURSES · {n} CREDITS")
        ui.fill_tree(self.reg_tree, [(r["course_code"], r["section"], r["schedule"], ", ".join(r["rooms"]) or "-",
                                      r["credits"]) for r in self.regs])
        grid: Dict[Any, str] = {}
        for r in self.regs:
            for d, s in r["meetings"]:
                grid[(d, s)] = r["course_code"]
        rows = []
        for slot in self.app.time_slots():
            rows.append([slot.split(" - ")[0]] + [grid.get((d, slot), "") for d in TEACHING_DAYS])
        ui.fill_tree(self.week_tree, rows)

    def _fill_plan(self) -> None:
        tree = self.plan_tree
        tree.delete(*tree.get_children())
        plan = self.plan
        if plan is None:
            return
        self.plan_title.set(f"{PROGRAM_NAME} · {len(plan.terms)} terms to go")
        el = ", ".join(plan.electives) or "none"
        self.plan_info.set(f"{plan.summary()} Electives: {el}. Up to {plan.max_credits} credits a term. "
                           "Courses that open the longest prerequisite chains come first.")
        for i, t in enumerate(plan.terms):
            parent = tree.insert("", tk.END, text=t.label, values=("", t.credits, "", "", ""), open=True,
                                 tags=("term", "odd" if i % 2 else "even"))
            for c in t.courses:
                needs = ", ".join(list(c.prereqs) + [f"{x} (with)" for x in c.coreqs]) or "-"
                opens = ", ".join(unlocks(c.code)) or "-"
                note = "Registered" if c.code in t.registered else ("Elective" if not c.required else "")
                tree.insert(parent, tk.END, text="   " + c.code, values=(c.title, c.credits, needs, opens, note),
                            tags=("optimal",) if c.code in t.registered else ())
        for code, why in plan.unplaced.items():
            tree.insert("", tk.END, text=code, values=(PROGRAM[code].title, PROGRAM[code].credits, why, "", "Not planned"),
                        tags=("high",))

    def _fill_catalog(self) -> None:
        done = self.svc.completed(self.user)
        status = {o["course_code"]: o["status"] for o in self.options}
        rows = sorted(PROGRAM.values(), key=lambda c: (c.year, not c.required, c.code))
        self.catalog_rows = [{"code": c.code} for c in rows]

        def tags(i: int, _v: Any) -> tuple:
            code = rows[i].code
            return ("optimal",) if code in done else (("moderate",) if status.get(code, "").startswith("Needs") else ())

        ui.fill_tree(self.cat_tree, [(
            c.code, c.title + ("" if c.required else "  (elective)"), c.credits, c.year,
            {(1,): "Sem 1", (2,): "Sem 2"}.get(c.terms, "Both"),
            "Passed ✓" if c.code in done else status.get(c.code, ""), ", ".join(c.prereqs + c.coreqs) or "-")
            for c in rows], tags)
        self._show_course()

    def _show_course(self) -> None:
        sel = self.cat_tree.selection()
        if not sel:
            return
        code = self.cat_tree.item(sel[0], "values")[0]
        course = PROGRAM.get(code)
        if not course:
            return
        done = self.svc.completed(self.user)
        in_progress = {r["course_code"] for r in self.svc.registrations(self.user)} - done
        self.course_title.set(f"{course.code}  {course.title}")
        opens = unlocks(code)
        chain = longest_chain(code)
        self.course_info.set(
            f"{course.credits} credits · Year {course.year} · {course.offered}. "
            + (f"Opens: {', '.join(opens)}. " if opens else "Opens no other course. ")
            + (f"Longest chain: {' → '.join(chain)}." if len(chain) > 1 else "No prerequisites."))
        lines = prerequisite_tree(code, done, in_progress)
        self.tree_text.configure(state=tk.NORMAL)
        self.tree_text.delete("1.0", tk.END)
        for line in lines:
            self.tree_text.insert(tk.END, line + "\n", ("done",) if line.endswith("✓") else ())
        self.tree_text.configure(state=tk.DISABLED)

    # ------------------------------------------------------------ actions
    def _report(self, result: RegistrationResult) -> None:
        self.answer_var.set(result.summary())
        self.picked.clear()
        self.app.refresh_all()
        if result.registered:
            self.app.toast(f"Registered {len(result.registered)} course(s), {result.credits} credits", "success")
        else:
            self.app.toast("No courses registered. See the advisor's answer for why.", "info")

    def ask(self) -> None:
        text = self.ask_var.get().strip()
        if not text or self.term_id is None:
            return
        try:
            reply = self.svc.ask(self.user, self.term_id, text, self.max_credits, self.electives)
        except AdvisorError as exc:
            self.answer_var.set(str(exc))
            return
        self.answer_var.set(reply["answer"])
        if reply["action"] in ("register", "drop"):
            result = reply.get("result")
            self.app.refresh_all()
            if result is not None and result.registered:
                self.app.toast(f"Registered {len(result.registered)} course(s), {result.credits} credits", "success")
        elif reply["action"] == "plan":
            self.set_view("plan")
        elif reply["action"] == "prereq" and reply.get("codes"):
            self.set_view("catalog")
            self._select_catalog(reply["codes"][0])
        elif reply["action"] == "eligible":
            self.picked = set(reply.get("codes", []))
            self.set_view("register")

    def _select_catalog(self, code: str) -> None:
        for item in self.cat_tree.get_children():
            if self.cat_tree.item(item, "values")[0] == code:
                self.cat_tree.selection_set(item)
                self.cat_tree.see(item)
                self._show_course()
                break

    def toggle_pick(self, item: str) -> None:
        """Pick or unpick the course on tree row ``item``."""
        if not item:
            return
        row = self._opt_rows[self.opt_tree.index(item)]
        code = row["course_code"]
        if not row["eligible"]:
            if row["status"] not in ("Registered", "Passed"):
                self.answer_var.set(f"{code}: {row['status']}.")
            return
        self.picked ^= {code}
        self._fill_options()

    def pick_eligible(self) -> None:
        self.picked = {o["course_code"] for o in self.options if o["eligible"] and o["in_program"]}
        self._fill_options()

    def pick_plan(self) -> None:
        plan, term = self.plan, self.term
        first = plan.terms[0] if plan and plan.terms else None
        if not first or not term or first.term_number != term["term_number"]:
            self.app.toast("Your plan has nothing left for this term.", "info")
            return
        ok = {o["course_code"] for o in self.options if o["eligible"]}
        self.picked = {c.code for c in first.courses} & ok
        self._fill_options()

    def clear_picks(self) -> None:
        self.picked.clear()
        self._fill_options()

    def register_picked(self) -> None:
        if not self.picked:
            self.app.toast("Pick courses first, or ask the advisor.", "info")
            return
        if self.term_id is None:
            return
        order = [o["course_code"] for o in self._opt_rows if o["course_code"] in self.picked]
        self._report(self.svc.auto_register(self.user, self.term_id, order, self.max_credits))

    def register_plan(self) -> None:
        if self.term_id is None:
            return
        self._report(self.svc.register_plan_term(self.user, self.term_id, self.electives, self.max_credits))

    def drop_selected(self) -> None:
        sel = self.reg_tree.selection()
        if not sel:
            self.app.toast("Select a course in your timetable first.", "info")
            return
        reg = self.regs[self.reg_tree.index(sel[0])]
        if not messagebox.askyesno("Drop course", f"Drop {reg['course_code']} {reg['title']}?", parent=self.app.root):
            return
        try:
            dropped = self.svc.drop(self.user, reg["registration_id"])
        except AdvisorError as exc:
            self.app.toast(str(exc), "error")
            return
        self.answer_var.set(f"Dropped {dropped}.")
        self.app.refresh_all()
        self.app.toast(f"Dropped {dropped}", "success")

    def mark_passed(self, passed: Optional[bool]) -> None:
        sel = self.cat_tree.selection()
        if not sel:
            self.app.toast("Select a course first.", "info")
            return
        done = self.svc.completed(self.user)
        codes = [self.cat_tree.item(i, "values")[0] for i in sel]
        try:
            for code in codes:
                self.svc.set_completed(self.user, code, (code not in done) if passed is None else passed)
        except AdvisorError as exc:
            self.app.toast(str(exc), "error")
            return
        self.refresh()
        for item in self.cat_tree.get_children():
            if self.cat_tree.item(item, "values")[0] in codes:
                self.cat_tree.selection_add(item)
        self._show_course()

    def choose_electives(self) -> None:
        win = tk.Toplevel(self.app.root)
        win.title("Choose electives")
        win.transient(self.app.root)
        p = self.app.palette
        win.configure(bg=p["surface"])
        frame = ttk.Frame(win, style="CardBody.TFrame", padding=20)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(frame, text=f"Pick at least {ELECTIVES_REQUIRED} electives", style="CardTitle.TLabel").pack(anchor=tk.W)
        current = set(self.electives)
        vars_: Dict[str, tk.BooleanVar] = {}
        for code in elective_courses():
            c = PROGRAM[code]
            v = tk.BooleanVar(master=win, value=code in current)
            vars_[code] = v
            ttk.Checkbutton(frame, text=f"{code}  {c.title}  ({c.credits} cr, {c.offered}; needs "
                            f"{', '.join(c.prereqs) or 'nothing'})", variable=v,
                            style="Card.TCheckbutton").pack(anchor=tk.W, pady=2)
        msg = tk.StringVar(master=win)
        ttk.Label(frame, textvariable=msg, style="CardDanger.TLabel").pack(anchor=tk.W, pady=(6, 0))

        def save() -> None:
            chosen = [c for c, v in vars_.items() if v.get()]
            if len(chosen) < ELECTIVES_REQUIRED:
                msg.set(f"Pick at least {ELECTIVES_REQUIRED}.")
                return
            self.app.settings.setdefault("planner_electives", {})[str(self.user.get("user_id"))] = chosen
            win.destroy()
            self.refresh()
            self.app.toast("Electives saved", "success")

        bar = ttk.Frame(frame, style="CardBody.TFrame")
        bar.pack(fill=tk.X, pady=(12, 0))
        ttk.Button(bar, text="Save", style="Accent.TButton", command=save).pack(side=tk.RIGHT)
        ttk.Button(bar, text="Cancel", style="Ghost.TButton", command=win.destroy).pack(side=tk.RIGHT, padx=(0, 8))
        self._elective_dialog = win

    def export_plan(self) -> None:
        from tkinter import filedialog

        if not self.plan:
            return
        path = filedialog.asksaveasfilename(parent=self.app.root, title="Export study plan",
                                            defaultextension=".csv", initialfile="study_plan.csv",
                                            filetypes=[("CSV files", "*.csv")])
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8") as fh:
            write_plan_csv(self.plan, fh)
        self.app.toast("Study plan exported", "success")


def write_plan_csv(plan: StudyPlan, fh: Any) -> None:
    import csv

    w = csv.writer(fh)
    w.writerow(["Term", "Course", "Title", "Credits", "Prerequisites", "Co-requisites", "Opens", "Note"])
    for t in plan.terms:
        for c in t.courses:
            w.writerow([t.label, c.code, c.title, c.credits, " ".join(c.prereqs), " ".join(c.coreqs),
                        " ".join(unlocks(c.code)),
                        "Registered" if c.code in t.registered else ("Elective" if not c.required else "")])
