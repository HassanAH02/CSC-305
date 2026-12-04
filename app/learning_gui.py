"""My Courses page: the Blackboard-style course pages inside the desktop app.

One page for everyone. Students see the sections they are registered in;
instructors see the sections they teach and get the tools to run them;
administrators see every section. Each course has seven tabs:
Announcements, Content, Discussions, Assignments, Quizzes & Exams, Grades and
Attendance. Every permission check lives in :mod:`app.learning`.
"""

from __future__ import annotations

import datetime
import os
import subprocess
import sys
import tempfile
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import gui as ui
from .learning import (
    ABSENCE_DENIED, ABSENCE_WARNING, ASSIGNMENT_CATEGORIES, ATTENDANCE_STATUSES, CATEGORIES, QUESTION_KINDS,
    QUIZ_CATEGORIES, LearningError, LearningPermissionError, LearningService, letter_for, parse_ts,
)

LEARN_ICON = "▤"  # ▤
_ERRORS = (LearningError, LearningPermissionError, ValueError)
TABS = (("announcements", "Announcements"), ("content", "Content"), ("discussions", "Discussions"),
        ("assignments", "Assignments"), ("quizzes", "Quizzes & Exams"), ("grades", "Grades"),
        ("attendance", "Attendance"))


# =============================================================================
# Small helpers
# =============================================================================

def nice_time(value: Optional[str], with_day: bool = True) -> str:
    when = parse_ts(value)
    if not when:
        return ""
    today = datetime.date.today()
    if when.date() == today:
        day = "Today"
    elif when.date() == today + datetime.timedelta(days=1):
        day = "Tomorrow"
    elif when.date() == today - datetime.timedelta(days=1):
        day = "Yesterday"
    else:
        day = when.strftime("%a %d %b" if when.year == today.year else "%d %b %Y")
    return f"{day} {when.strftime('%H:%M')}" if with_day else when.strftime("%H:%M")


def size_label(n: Optional[int]) -> str:
    if not n:
        return ""
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n / 1024 / 1024:.1f} MB"


def fmt_score(score: Optional[float], points: Optional[float] = None) -> str:
    if score is None:
        return "-"
    text = f"{score:g}" if float(score).is_integer() else f"{score:.2f}".rstrip("0").rstrip(".")
    return f"{text} / {points:g}" if points is not None else text


def short_title(title: str) -> str:
    """Compact gradebook column titles: 'Assignment 2' -> 'Asg 2', 'Lab report 3' -> 'Lab 3'."""
    for long, short in (("Assignment", "Asg"), ("Lab report", "Lab"), ("Midterm exam", "Midterm"),
                        ("Final project", "Project"), ("Final exam", "Final")):
        if title.startswith(long):
            return short + title[len(long):]
    return title[:14]


def open_with_system(path: str) -> None:
    """Open a file with the default app on Windows, macOS or Linux."""
    if sys.platform.startswith("win"):
        os.startfile(path)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


class ReadView(tk.Text):
    """Read-only, themed rich text for announcements, threads and results."""

    def __init__(self, master: tk.Misc, app: "ui.ResourceOptimizerApp", height: int = 10):
        super().__init__(master, height=height, wrap="word", relief="flat", bd=0, padx=14, pady=12,
                         highlightthickness=1, cursor="arrow")
        self.app = app
        self._theme()
        app.on_theme_change(self._theme)
        self.configure(state="disabled")

    def _theme(self) -> None:
        p, f = self.app.palette, self.app.fonts
        self.configure(bg=p["surface_alt"], fg=p["text"], font=f["body"], highlightbackground=p["border"],
                       highlightcolor=p["border"], insertbackground=p["text"], selectbackground=p["selection"])
        self.tag_configure("h", font=f["h3"], foreground=p["text"], spacing1=4, spacing3=2)
        self.tag_configure("meta", font=f["small"], foreground=p["muted"], spacing3=6)
        self.tag_configure("body", font=f["body"], foreground=p["text"], spacing3=10, lmargin1=0, lmargin2=0)
        self.tag_configure("reply", font=f["body"], foreground=p["text"], lmargin1=18, lmargin2=18, spacing3=10)
        self.tag_configure("replymeta", font=f["small_bold"], foreground=p["primary"], lmargin1=18, spacing1=4)
        self.tag_configure("staff", font=f["small_bold"], foreground=p["success"], lmargin1=18, spacing1=4)
        self.tag_configure("ok", foreground=p["success"], font=f["body_bold"])
        self.tag_configure("bad", foreground=p["danger"], font=f["body_bold"])
        self.tag_configure("warn", foreground=p["warning"], font=f["body_bold"])
        self.tag_configure("rule", foreground=p["border"])

    def show(self, parts: Sequence[Tuple[str, str]]) -> None:
        self.configure(state="normal")
        self.delete("1.0", tk.END)
        for text, tag in parts:
            self.insert(tk.END, text, tag)
        self.configure(state="disabled")
        self.yview_moveto(0)


def dialog_tree(app: "ui.ResourceOptimizerApp", parent: tk.Misc, columns: Sequence[Tuple[str, int]],
                height: int = 10, stretch_col: Optional[str] = None) -> ttk.Treeview:
    """A themed tree for a dialog. Not kept in the app's theme list, which
    outlives the dialog, so its row colours are set here."""
    tree = ui.make_tree(app, parent, columns, height=height, stretch_col=stretch_col)
    if tree in app._trees:
        app._trees.remove(tree)
    p = app.palette
    for tag, opts in (("odd", {"background": p["row_alt"]}), ("even", {"background": p["surface"]}),
                      ("top", {"foreground": p["primary"]}), ("high", {"foreground": p["danger"]}),
                      ("moderate", {"foreground": p["warning"]}), ("optimal", {"foreground": p["success"]})):
        tree.tag_configure(tag, **opts)
    return tree


class Dialog(tk.Toplevel):
    """Themed modal window with a title, a body frame and a button row."""

    def __init__(self, app: "ui.ResourceOptimizerApp", title: str, subtitle: str = "", width: int = 560,
                 resizable: bool = True):
        super().__init__(app.root)
        self.app = app
        p = app.palette
        self._suro_palette = p
        self.configure(bg=p["surface"])
        self.title(title)
        self.resizable(resizable, resizable)
        if app.root.winfo_viewable():
            self.transient(app.root)
        outer = ttk.Frame(self, style="CardBody.TFrame", padding=(24, 20, 24, 18))
        outer.pack(fill=tk.BOTH, expand=True)
        ttk.Label(outer, text=title, style="CardTitle.TLabel").pack(anchor=tk.W)
        if subtitle:
            ttk.Label(outer, text=subtitle, style="CardMuted.TLabel", wraplength=width, justify=tk.LEFT).pack(
                anchor=tk.W, pady=(2, 0))
        self.body = ttk.Frame(outer, style="CardBody.TFrame")
        self.body.pack(fill=tk.BOTH, expand=True, pady=(12, 0))
        self.error = ttk.Label(outer, text="", style="CardDanger.TLabel", wraplength=width, justify=tk.LEFT)
        self.error.pack(anchor=tk.W, pady=(8, 0))
        self.buttons = ttk.Frame(outer, style="CardBody.TFrame")
        self.buttons.pack(fill=tk.X, pady=(10, 0))
        self.bind("<Escape>", lambda _e: self.destroy())

    def button(self, text: str, command: Callable[[], None], style: str = "Ghost.TButton",
               side: str = tk.RIGHT) -> ttk.Button:
        b = ttk.Button(self.buttons, text=text, style=style, command=command)
        b.pack(side=side, padx=(8, 0) if side == tk.RIGHT else (0, 8))
        return b

    def finish(self, minsize: Optional[Tuple[int, int]] = None) -> None:
        from .admin_gui import _center

        if minsize:
            # never larger than the screen, so the buttons stay visible
            w = min(minsize[0], self.winfo_screenwidth() - 40)
            h = min(minsize[1], self.winfo_screenheight() - 80)
            self.update_idletasks()
            self.geometry(f"{max(w, self.winfo_reqwidth())}x{min(max(h, self.winfo_reqheight()), self.winfo_screenheight() - 80)}")
        _center(self, self.app.root)
        try:
            self.grab_set()
        except tk.TclError:
            pass

    def run(self, action: Callable[[], Any]) -> bool:
        """Run ``action``; show a user error inline. Returns True on success."""
        try:
            action()
        except _ERRORS as exc:
            self.error.configure(text=str(exc))
            return False
        except OSError as exc:
            self.error.configure(text=f"File error: {exc}")
            return False
        self.error.configure(text="")
        return True


# A form field: (key, label, kind, options). Kinds: entry, combo, check, text, file.
Field = Tuple[str, str, str, Sequence[str]]


class FormDialog(Dialog):
    """Form with single-line, multi-line, choice, tick-box and file fields."""

    def __init__(self, app: "ui.ResourceOptimizerApp", title: str, fields: Sequence[Field],
                 on_submit: Callable[[Dict[str, Any]], None], values: Optional[Dict[str, Any]] = None,
                 subtitle: str = "", submit_text: str = "Save", width: int = 520):
        super().__init__(app, title, subtitle, width)
        values = values or {}
        self.vars: Dict[str, Any] = {}
        self.body.columnconfigure(0, weight=1)
        self.body.columnconfigure(1, weight=1)
        row, col = 0, 0
        first: Optional[tk.Widget] = None
        for key, label, kind, options in fields:
            wide = kind in ("text", "file", "check") or label.endswith("*")
            label = label.rstrip("*")
            if wide and col == 1:
                row += 2
                col = 0
            span = 2 if wide else 1
            pad = (0, 0) if span == 2 or col == 1 else (0, 12)
            if kind == "check":
                var: Any = tk.BooleanVar(master=self, value=bool(values.get(key, False)))
                ttk.Checkbutton(self.body, text=label, variable=var, style="Card.TCheckbutton").grid(
                    row=row, column=0, columnspan=2, sticky="w", pady=(10, 0))
                self.vars[key] = var
                row += 2
                continue
            ttk.Label(self.body, text=label.upper(), style="Field.TLabel").grid(
                row=row, column=col, columnspan=span, sticky="w", pady=(8, 2), padx=pad)
            if kind == "text":
                wrap = tk.Frame(self.body, bg=app.palette["border"], bd=0)
                text = tk.Text(wrap, height=int(options[0]) if options else 6, wrap="word", relief="flat", bd=0,
                               padx=8, pady=6, bg=app.palette["surface"], fg=app.palette["text"],
                               insertbackground=app.palette["text"], font=app.fonts["body"])
                text.pack(fill=tk.BOTH, expand=True, padx=1, pady=1)
                text.insert("1.0", str(values.get(key, "") or ""))
                wrap.grid(row=row + 1, column=0, columnspan=2, sticky="nsew")
                self.body.rowconfigure(row + 1, weight=1)
                self.vars[key] = text
                widget: tk.Widget = text
            elif kind == "file":
                holder = ttk.Frame(self.body, style="CardBody.TFrame")
                holder.grid(row=row + 1, column=0, columnspan=2, sticky="ew")
                var = tk.StringVar(master=self, value=str(values.get(key, "") or ""))
                widget = ttk.Entry(holder, textvariable=var, state="readonly")
                widget.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=2)
                ttk.Button(holder, text="Browse…", style="Ghost.TButton",
                           command=lambda v=var: self._browse(v)).pack(side=tk.LEFT, padx=(8, 0))
                ttk.Button(holder, text="Clear", style="Ghost.TButton",
                           command=lambda v=var: v.set("")).pack(side=tk.LEFT, padx=(6, 0))
                self.vars[key] = var
            else:
                var = tk.StringVar(master=self, value="" if values.get(key) is None else str(values.get(key)))
                if kind == "combo":
                    widget = ttk.Combobox(self.body, textvariable=var, values=list(options), state="readonly")
                else:
                    widget = ttk.Entry(self.body, textvariable=var)
                widget.grid(row=row + 1, column=col, columnspan=span, sticky="ew", ipady=2, padx=pad)
                self.vars[key] = var
            if first is None and kind != "file":
                first = widget
            if span == 2 or col == 1:
                row += 2
                col = 0
            else:
                col = 1
        self._on_submit = on_submit
        self.result: Optional[Dict[str, Any]] = None
        self.button("Cancel", self.destroy)
        self.button(submit_text, self._submit, "Accent.TButton")
        self.finish()
        if first is not None:
            first.focus_set()

    def _browse(self, var: tk.StringVar) -> None:
        path = filedialog.askopenfilename(parent=self, title="Choose a file")
        if path:
            var.set(path)

    def values(self) -> Dict[str, Any]:
        out = {}
        for key, var in self.vars.items():
            out[key] = var.get("1.0", "end-1c") if isinstance(var, tk.Text) else var.get()
        return out

    def _submit(self) -> None:
        values = self.values()
        if self.run(lambda: self._on_submit(values)):
            self.result = values
            self.destroy()


# =============================================================================
# The page
# =============================================================================

class LearningPage(ui.Page):
    title = "My Courses"
    subtitle = "Course pages like Blackboard: lectures, announcements, discussions, assignments, quizzes, grades and attendance."

    def __init__(self, master: tk.Misc, app: "ui.ResourceOptimizerApp"):
        super().__init__(master, app)
        self.svc = LearningService(app.db)
        self.term_id: Optional[int] = None
        self.courses: List[Dict[str, Any]] = []
        self.course_id: Optional[int] = None
        self.role: Optional[str] = None
        self.tab = "announcements"
        self._rows: Dict[str, List[Dict[str, Any]]] = {}

        # term switcher in the page header
        self.term_bar = ttk.Frame(self.head, style="Page.TFrame")
        self.term_bar.place(relx=1.0, rely=0.0, anchor="ne")
        self.term_buttons: Dict[int, ttk.Button] = {}

        # stat cards
        stats = ttk.Frame(self, style="Page.TFrame")
        stats.pack(fill=tk.X, pady=(0, 14))
        self.stat_labels: Dict[str, tk.StringVar] = {}
        self.stat_values: Dict[str, tk.StringVar] = {}
        self.stat_hints: Dict[str, tk.StringVar] = {}
        for i, key in enumerate(("one", "two", "three", "four")):
            c = self.card(stats, padding=(18, 12))
            c.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 14, 0))
            stats.columnconfigure(i, weight=1, uniform="lstat")
            self.stat_labels[key] = tk.StringVar(master=self)
            self.stat_values[key] = tk.StringVar(master=self, value="0")
            self.stat_hints[key] = tk.StringVar(master=self)
            ttk.Label(c, textvariable=self.stat_labels[key], style="CardCaption.TLabel").pack(anchor=tk.W)
            ttk.Label(c, textvariable=self.stat_values[key], style="Stat.TLabel").pack(anchor=tk.W, pady=(2, 0))
            ttk.Label(c, textvariable=self.stat_hints[key], style="CardMuted.TLabel").pack(anchor=tk.W)

        body = ttk.Frame(self, style="Page.TFrame")
        body.pack(fill=tk.BOTH, expand=True)
        body.columnconfigure(0, weight=4, uniform="lbody")
        body.columnconfigure(1, weight=11, uniform="lbody")
        body.rowconfigure(0, weight=1)

        # ---- left: course list and to-do
        left = ttk.Frame(body, style="Page.TFrame")
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        left.rowconfigure(0, weight=3)
        left.rowconfigure(1, weight=2)
        left.columnconfigure(0, weight=1)
        lc = self.card(left, padding=(14, 12))
        lc.grid(row=0, column=0, sticky="nsew", pady=(0, 14))
        head = ttk.Frame(lc, style="CardBody.TFrame")
        head.pack(fill=tk.X, pady=(0, 6))
        self.list_title = tk.StringVar(master=self, value="My courses")
        ttk.Label(head, textvariable=self.list_title, style="CardTitle.TLabel").pack(side=tk.LEFT)
        self.search_var = tk.StringVar(master=self)
        self.search_entry = ttk.Entry(lc, textvariable=self.search_var)
        self.search_var.trace_add("write", lambda *_: self._fill_courses())
        self.course_tree = ui.make_tree(app, lc, [("Course", 96), ("Title", 170)], height=9, stretch_col="Title")
        self.course_tree.configure(selectmode="browse")
        self.course_tree.bind("<<TreeviewSelect>>", self._on_course_select)

        tc = self.card(left, padding=(14, 12))
        tc.grid(row=1, column=0, sticky="nsew")
        thead = ttk.Frame(tc, style="CardBody.TFrame")
        thead.pack(fill=tk.X, pady=(0, 6))
        self.todo_title = tk.StringVar(master=self, value="To do")
        ttk.Label(thead, textvariable=self.todo_title, style="CardTitle.TLabel").pack(side=tk.LEFT)
        self.checkin_btn = ttk.Button(thead, text="Check in", style="Accent.TButton", command=self.student_check_in)
        self.todo_tree = ui.make_tree(app, tc, [("When", 96), ("Item", 220)], height=6, stretch_col="Item")
        self.todo_tree.bind("<Double-1>", self._open_todo)

        # ---- right: course header, tabs, tab bodies
        right = ttk.Frame(body, style="Page.TFrame")
        right.grid(row=0, column=1, sticky="nsew")
        right.rowconfigure(2, weight=1)
        right.columnconfigure(0, weight=1)
        hc = self.card(right, padding=(18, 12))
        hc.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        self.course_title = tk.StringVar(master=self, value="Choose a course")
        self.course_info = tk.StringVar(master=self)
        self.course_chip = tk.StringVar(master=self)
        ttk.Label(hc, textvariable=self.course_title, style="CardTitle.TLabel").pack(anchor=tk.W)
        ttk.Label(hc, textvariable=self.course_info, style="CardMuted.TLabel").pack(anchor=tk.W, pady=(2, 0))
        self.chip_label = ttk.Label(hc, textvariable=self.course_chip, style="CardTitleSmall.TLabel")
        self.chip_label.pack(anchor=tk.W, pady=(4, 0))

        tabbar = ttk.Frame(right, style="Page.TFrame")
        tabbar.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        self.tab_buttons: Dict[str, ttk.Button] = {}
        for key, label in TABS:
            btn = ttk.Button(tabbar, text=label, style="Seg.TButton", width=0, command=lambda k=key: self.show_tab(k))
            btn.pack(side=tk.LEFT, padx=(0, 6))
            self.tab_buttons[key] = btn

        holder = ttk.Frame(right, style="Page.TFrame")
        holder.grid(row=2, column=0, sticky="nsew")
        holder.rowconfigure(0, weight=1)
        holder.columnconfigure(0, weight=1)
        self.frames: Dict[str, ttk.Frame] = {}
        for key, _label in TABS:
            frame = self.card(holder, padding=(16, 12))
            frame.grid(row=0, column=0, sticky="nsew")
            self.frames[key] = frame
        self.empty = self.card(holder, padding=(24, 24))
        self.empty.grid(row=0, column=0, sticky="nsew")
        self.empty_text = tk.StringVar(master=self, value="Pick a course on the left to open its course page.")
        ttk.Label(self.empty, textvariable=self.empty_text, style="Card.TLabel", wraplength=520,
                  justify=tk.LEFT).pack(anchor=tk.W)

        self.staff_bars: List[ttk.Frame] = []
        self.student_bars: List[ttk.Frame] = []
        self._build_announcements(self.frames["announcements"])
        self._build_content(self.frames["content"])
        self._build_discussions(self.frames["discussions"])
        self._build_assignments(self.frames["assignments"])
        self._build_quizzes(self.frames["quizzes"])
        self._build_grades(self.frames["grades"])
        self._build_attendance(self.frames["attendance"])
        self.empty.tkraise()

    # ================================================================ plumbing
    @property
    def actor(self) -> Dict[str, Any]:
        return self.app.current_user or {}

    @property
    def staff(self) -> bool:
        return self.role in ("admin", "instructor")

    def _bar(self, parent: tk.Misc, who: str = "all") -> ttk.Frame:
        holder = getattr(parent, "_toolbar", None)
        if holder is None:
            holder = ttk.Frame(parent, style="CardBody.TFrame")
            holder.pack(fill=tk.X)
            parent._toolbar = holder  # type: ignore[attr-defined]
        bar = ttk.Frame(holder, style="CardBody.TFrame")
        if who == "staff":
            self.staff_bars.append(bar)
        elif who == "student":
            self.student_bars.append(bar)
        return bar

    def _selected(self, tree: ttk.Treeview, key: str) -> Optional[Dict[str, Any]]:
        sel = tree.selection()
        if not sel:
            return None
        idx = tree.index(sel[0])
        rows = self._rows.get(key, [])
        return rows[idx] if idx < len(rows) else None

    def _guard(self, action: Callable[[], Any], ok: str = "") -> bool:
        try:
            action()
        except _ERRORS as exc:
            messagebox.showwarning("My Courses", str(exc), parent=self.app.root)
            return False
        except OSError as exc:
            messagebox.showerror("My Courses", f"File error: {exc}", parent=self.app.root)
            return False
        if ok:
            self.app.toast(ok, "success")
        return True

    def show_tab(self, key: str) -> None:
        self.tab = key
        for k, btn in self.tab_buttons.items():
            btn.configure(style="SegActive.TButton" if k == key else "Seg.TButton")
        if self.course_id is None:
            self.empty.tkraise()
            return
        self.frames[key].tkraise()
        self._refresh_tab()

    def _refresh_tab(self) -> None:
        if self.course_id is None:
            return
        try:
            getattr(self, f"_refresh_{self.tab}")()
        except LearningPermissionError:
            self.course_id = None
            self.empty.tkraise()

    # ================================================================== data
    def refresh(self) -> None:
        if not self.app.current_user:
            return
        self.terms = self.app.academics.academic_year_terms()
        if self.term_id not in {t["term_id"] for t in self.terms}:
            current = self.app.academics.default_term()
            self.term_id = current["term_id"] if current else (self.terms[0]["term_id"] if self.terms else None)
        self._build_term_buttons()
        try:
            self.courses = self.svc.courses_for(self.actor, self.term_id)
        except LearningPermissionError:
            self.courses = []
        user_role = (self.app.current_user or {}).get("role")
        is_admin = user_role == "Administrator"
        if is_admin:
            self.search_entry.pack(fill=tk.X, pady=(0, 8), before=self.course_tree.master)
            self.list_title.set("All sections")
        else:
            self.search_entry.pack_forget()
            self.list_title.set("Courses I teach" if self.svc.is_teaching_role(user_role or "") else "My courses")
        if user_role == "Student":
            self.checkin_btn.pack(side=tk.RIGHT)
        else:
            self.checkin_btn.pack_forget()
        self._fill_courses()
        self._fill_todo()
        self._fill_stats()
        if self.course_id not in {c["course_id"] for c in self.courses}:
            self.course_id = None
        if self.course_id is None and self.courses and not is_admin:
            self.select_course(self.courses[0]["course_id"])
        elif self.course_id is not None:
            self.select_course(self.course_id)
        else:
            self.course_title.set("Choose a course")
            self.course_info.set("")
            self.course_chip.set("")
            self.empty_text.set("You have no courses this term." if not self.courses else
                                "Pick a course on the left to open its course page.")
            self.show_tab(self.tab)

    def _build_term_buttons(self) -> None:
        for b in self.term_buttons.values():
            b.destroy()
        self.term_buttons = {}
        for t in self.terms:
            label = t["name"].split(" 20")[0]
            b = ttk.Button(self.term_bar, text=label,
                           style="SegActive.TButton" if t["term_id"] == self.term_id else "Seg.TButton",
                           command=lambda tid=t["term_id"]: self.set_term(tid))
            b.pack(side=tk.LEFT, padx=(6, 0))
            self.term_buttons[t["term_id"]] = b

    def set_term(self, term_id: int) -> None:
        self.term_id = term_id
        self.course_id = None
        self.refresh()

    def _fill_courses(self) -> None:
        needle = self.search_var.get().strip().lower()
        shown = [c for c in self.courses if not needle or needle in f"{c['course_code']} {c['title']} "
                 f"{c['instructor']}".lower()]
        self._rows["courses"] = shown
        ui.fill_tree(self.course_tree, [(f"{c['course_code']}-{c['section']}", c["title"]) for c in shown])
        for i, c in enumerate(shown):
            if c["course_id"] == self.course_id:
                item = self.course_tree.get_children()[i]
                self.course_tree.selection_set(item)
                self.course_tree.see(item)

    def _fill_todo(self) -> None:
        try:
            items = self.svc.todo(self.actor)
        except LearningPermissionError:
            items = []
        self._rows["todo"] = items
        staff = (self.app.current_user or {}).get("role") != "Student"
        self.todo_title.set("Needs attention" if staff else "To do")

        def tags(_i: int, v: Sequence[Any]) -> Tuple[str, ...]:
            it = items[_i]
            return ("high",) if it["note"] in ("Overdue", "To grade", "To mark") else (
                ("top",) if it["note"] == "Open now" else ())
        ui.fill_tree(self.todo_tree, [(nice_time(i["when"]).rsplit(" ", 1)[0], f"{i['course']} · {i['what']}")
                                     for i in items], tags)

    def _fill_stats(self) -> None:
        role = (self.app.current_user or {}).get("role")
        todo = self._rows.get("todo", [])
        n = len(self.courses)
        if role == "Student":
            soon = [t for t in todo if parse_ts(t["when"]) and parse_ts(t["when"]) <= datetime.datetime.now()
                    + datetime.timedelta(days=7)]
            totals, worst = [], 0.0
            for c in self.courses:
                try:
                    g = self.svc.student_grades(self.actor, c["course_id"])
                except LearningPermissionError:
                    continue
                if g["total"] is not None:
                    totals.append(g["total"])
                worst = max(worst, g["attendance"]["absence_pct"])
            avg = sum(totals) / len(totals) if totals else None
            letter, _gp = letter_for(avg)
            spec = [("COURSES THIS TERM", str(n), "registered sections"),
                    ("DUE THIS WEEK", str(len(soon)), "assignments and quizzes"),
                    ("AVERAGE SO FAR", f"{avg:.1f}%" if avg is not None else "-", f"about {letter}" if letter else ""),
                    ("HIGHEST ABSENCE", f"{worst:.0f}%",
                     "denied the final at 25%" if worst < ABSENCE_DENIED else "denied the final (DN)")]
        else:
            grading = sum(int(t["what"].split()[1]) for t in todo if t["note"] in ("To grade", "To mark")
                          and t["what"].split()[1].isdigit())
            students = sum((self.svc._one("SELECT COUNT(*) AS n FROM registrations WHERE course_id = ?",
                                          (c["course_id"],)) or {"n": 0})["n"] for c in self.courses)
            upcoming = sum(1 for t in todo if t["note"] == "Scheduled")
            spec = [("SECTIONS", str(n), "this term"),
                    ("TO GRADE", str(grading), "submissions and attempts"),
                    ("STUDENTS", str(students), "registered in these sections"),
                    ("EXAMS AHEAD", str(upcoming), "quizzes and exams in 2 weeks")]
        for key, (label, value, hint) in zip(("one", "two", "three", "four"), spec):
            self.stat_labels[key].set(label)
            self.stat_values[key].set(value)
            self.stat_hints[key].set(hint)

    def _on_course_select(self, _e: Any = None) -> None:
        c = self._selected(self.course_tree, "courses")
        if c and c["course_id"] != self.course_id:
            self.select_course(c["course_id"])

    def select_course(self, course_id: int) -> None:
        self.course_id = course_id
        self.role = self.svc.course_role(self.actor, course_id)
        if self.role is None:
            self.course_id = None
            self.empty.tkraise()
            return
        try:
            ov = self.svc.course_overview(self.actor, course_id)
        except LearningPermissionError:
            self.course_id = None
            self.empty.tkraise()
            return
        c = ov["course"]
        days = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
        meets = ", ".join(f"{days[m['weekday']]} {m['time_slot']} ({m['room_code']})" for m in ov["meetings"]) or "No room yet"
        self.course_title.set(f"{c['course_code']}-{c['section']}  ·  {c['title']}")
        self.course_info.set(f"{c['instructor'] or 'Instructor TBA'}   ·   {ov['students']} students   ·   {meets}")
        if self.role == "student":
            total = f"{ov['total']:.1f}% ({ov['letter']})" if ov.get("total") is not None else "no marks yet"
            self.course_chip.set(f"Your grade so far: {total}    ·    Absence {ov['absence_pct']:.0f}% ({ov['standing']})")
        else:
            avg = f"{ov['average']:.1f}%" if ov.get("average") is not None else "-"
            self.course_chip.set(f"You manage this course  ·  Class average {avg}  ·  {ov['at_risk']} student{'' if ov['at_risk'] == 1 else 's'} at risk")
        for bar in self.staff_bars:
            if self.staff:
                bar.pack(fill=tk.X, pady=(0, 8))
            else:
                bar.pack_forget()
        for bar in self.student_bars:
            if self.role == "student":
                bar.pack(fill=tk.X, pady=(0, 8))
            else:
                bar.pack_forget()
        self._layout_grades()
        self._layout_attendance()
        for i, row in enumerate(self._rows.get("courses", [])):
            if row["course_id"] == course_id:
                item = self.course_tree.get_children()[i]
                if self.course_tree.selection() != (item,):
                    self.course_tree.selection_set(item)
        self.show_tab(self.tab)

    def _open_todo(self, _e: Any = None) -> None:
        item = self._selected(self.todo_tree, "todo")
        if not item:
            return
        self.select_course(item["course_id"])
        self.show_tab("assignments" if item["kind"] == "assignment" else "quizzes")
        key = "assignments" if item["kind"] == "assignment" else "quizzes"
        tree = self.assign_tree if key == "assignments" else self.quiz_tree
        for i, row in enumerate(self._rows.get(key, [])):
            if row.get("assignment_id", row.get("quiz_id")) == item["id"]:
                child = tree.get_children()[i]
                tree.selection_set(child)
                tree.see(child)

    def _after_change(self) -> None:
        self._fill_todo()
        self._fill_stats()
        if self.course_id is not None:
            self.select_course(self.course_id)

    # ============================================================ files
    def _store_upload(self, path: str) -> Optional[int]:
        return self.svc.store_path(self.actor, path) if path else None

    def open_file(self, file_id: Optional[int]) -> None:
        if not file_id:
            return

        def go() -> None:
            name, data = self.svc.read_file(self.actor, file_id)
            folder = os.path.join(tempfile.gettempdir(), "suro-course-files")
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, name)
            with open(path, "wb") as fh:
                fh.write(data)
            open_with_system(path)
        self._guard(go)

    def save_file(self, file_id: Optional[int]) -> None:
        if not file_id:
            return

        def go() -> None:
            name, data = self.svc.read_file(self.actor, file_id)
            path = filedialog.asksaveasfilename(parent=self.app.root, title="Save file", initialfile=name)
            if path:
                with open(path, "wb") as fh:
                    fh.write(data)
                self.app.toast(f"Saved {os.path.basename(path)}")
        self._guard(go)

    # ======================================================= announcements
    def _build_announcements(self, f: ttk.Frame) -> None:
        bar = self._bar(f, "staff")
        ttk.Button(bar, text="+  New announcement", style="Accent.TButton", command=self.new_announcement).pack(side=tk.LEFT)
        ttk.Button(bar, text="Delete", style="Ghost.TButton", command=self.delete_announcement).pack(side=tk.RIGHT)
        split = ttk.Frame(f, style="CardBody.TFrame")
        split.pack(fill=tk.BOTH, expand=True)
        split.columnconfigure(0, weight=4, uniform="ann")
        split.columnconfigure(1, weight=6, uniform="ann")
        split.rowconfigure(0, weight=1)
        lw = ttk.Frame(split, style="CardBody.TFrame")
        lw.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        self.ann_tree = ui.make_tree(self.app, lw, [("Posted", 128), ("Title", 200)], height=12, stretch_col="Title")
        self.ann_tree.bind("<<TreeviewSelect>>", lambda _e: self._show_announcement())
        self.ann_view = ReadView(split, self.app)
        self.ann_view.grid(row=0, column=1, sticky="nsew")

    def _refresh_announcements(self) -> None:
        rows = self.svc.list_announcements(self.actor, self.course_id)  # type: ignore[arg-type]
        self._rows["ann"] = rows
        ui.fill_tree(self.ann_tree, [(nice_time(r["posted_at"]), ("⚑  " if r["pinned"] else "") + r["title"])
                                     for r in rows], lambda i, v: ("top",) if rows[i]["pinned"] else ())
        if rows:
            self.ann_tree.selection_set(self.ann_tree.get_children()[0])
        else:
            self.ann_view.show([("No announcements yet.", "meta")])

    def _show_announcement(self) -> None:
        r = self._selected(self.ann_tree, "ann")
        if r:
            self.ann_view.show([(r["title"] + "\n", "h"), (f"{r['author']}  ·  {nice_time(r['posted_at'])}\n", "meta"),
                                (r["body"], "body")])

    def new_announcement(self) -> None:
        FormDialog(self.app, "New announcement",
                   [("title", "Title*", "entry", ()), ("body", "Message", "text", ("8",)),
                    ("pinned", "Pin to the top", "check", ())],
                   lambda v: (self.svc.post_announcement(self.actor, self.course_id, v["title"], v["body"],  # type: ignore[arg-type]
                                                         v["pinned"]), self._after_post("Announcement posted")),
                   subtitle="Everyone in the course sees it on the course page and in their list.", submit_text="Post")

    def _after_post(self, message: str) -> None:
        self.app.toast(message)
        self.after(10, self._after_change)

    def delete_announcement(self) -> None:
        r = self._selected(self.ann_tree, "ann")
        if r and messagebox.askyesno("Delete announcement", f"Delete “{r['title']}”?", parent=self.app.root):
            if self._guard(lambda: self.svc.delete_announcement(self.actor, r["announcement_id"]), "Deleted"):
                self._refresh_announcements()

    # ============================================================= content
    def _build_content(self, f: ttk.Frame) -> None:
        bar = self._bar(f, "staff")
        ttk.Button(bar, text="+  Upload file", style="Accent.TButton", command=lambda: self.add_content("File")).pack(side=tk.LEFT)
        ttk.Button(bar, text="+  Link", style="Ghost.TButton", command=lambda: self.add_content("Link")).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(bar, text="+  Note", style="Ghost.TButton", command=lambda: self.add_content("Note")).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(bar, text="Delete", style="Ghost.TButton", command=self.delete_content).pack(side=tk.RIGHT)
        ttk.Button(bar, text="Hide / show", style="Ghost.TButton", command=self.toggle_content).pack(side=tk.RIGHT, padx=(0, 8))
        self.content_tree = ui.make_tree(self.app, f, [("Week", 70), ("Title", 280), ("Type", 60), ("File", 200),
                                                       ("Size", 70), ("Posted", 120)], height=12, stretch_col="Title")
        self.content_tree.bind("<Double-1>", lambda _e: self.open_content())
        self.content_tree.bind("<<TreeviewSelect>>", lambda _e: self._content_note())
        foot = ttk.Frame(f, style="CardBody.TFrame")
        foot.pack(fill=tk.X, pady=(8, 0))
        self.content_note = tk.StringVar(master=self)
        ttk.Label(foot, textvariable=self.content_note, style="CardMuted.TLabel", wraplength=560,
                  justify=tk.LEFT).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(foot, text="Save as…", style="Ghost.TButton", command=self.save_content).pack(side=tk.RIGHT)
        ttk.Button(foot, text="Open", style="Accent.TButton", command=self.open_content).pack(side=tk.RIGHT, padx=(0, 8))

    def _refresh_content(self) -> None:
        rows = self.svc.list_content(self.actor, self.course_id)  # type: ignore[arg-type]
        self._rows["content"] = rows
        ui.fill_tree(self.content_tree, [
            ("Start here" if r["week"] == 0 else f"Week {r['week']}",
             r["title"] + ("" if r["visible"] else "  (hidden)"), r["kind"],
             r["file_name"] or (r["url"] if r["kind"] == "Link" else ""), size_label(r["size_bytes"]),
             nice_time(r["created_at"])) for r in rows],
            lambda i, v: ("cancelled",) if not rows[i]["visible"] else (("top",) if rows[i]["week"] == 0 else ()))
        self.content_note.set(f"{len(rows)} items. Double-click a file to open it.")

    def _content_note(self) -> None:
        r = self._selected(self.content_tree, "content")
        if r:
            self.content_note.set(r["body"] or r["title"])

    def open_content(self) -> None:
        r = self._selected(self.content_tree, "content")
        if not r:
            return
        if r["kind"] == "File":
            self.open_file(r["file_id"])
        elif r["kind"] == "Link":
            import webbrowser

            webbrowser.open(r["url"])
        else:
            messagebox.showinfo(r["title"], r["body"] or "(empty note)", parent=self.app.root)

    def save_content(self) -> None:
        r = self._selected(self.content_tree, "content")
        if r and r["kind"] == "File":
            self.save_file(r["file_id"])

    def add_content(self, kind: str) -> None:
        fields: List[Field] = [("title", "Title*", "entry", ()), ("week", "Week (0 = start here)", "entry", ())]
        if kind == "File":
            fields.append(("path", "File", "file", ()))
        if kind == "Link":
            fields.append(("url", "Link (https://…)*", "entry", ()))
        fields += [("body", "Description", "text", ("4",)), ("hidden", "Hide from students for now", "check", ())]

        def submit(v: Dict[str, Any]) -> None:
            file_id = self._store_upload(v.get("path", "")) if kind == "File" else None
            self.svc.add_content(self.actor, self.course_id, v["title"], kind, v["week"] or 0, v["body"],  # type: ignore[arg-type]
                                 v.get("url", ""), file_id, not v["hidden"])
            self._after_post("Added to course content")
        week = datetime.date.today()
        current = 0
        term = self.app.academics.term_for_date(week)
        if term:
            current = max(0, (week - datetime.date.fromisoformat(term["start_date"])).days // 7 + 1)
        FormDialog(self.app, {"File": "Upload a file", "Link": "Add a link", "Note": "Add a note"}[kind], fields, submit,
                   values={"week": str(current)}, subtitle="Students in this course can open it from Content.",
                   submit_text="Add")

    def toggle_content(self) -> None:
        r = self._selected(self.content_tree, "content")
        if r and self._guard(lambda: self.svc.set_content_visible(self.actor, r["content_id"], not r["visible"]),
                             "Hidden from students" if r["visible"] else "Visible to students"):
            self._refresh_content()

    def delete_content(self) -> None:
        r = self._selected(self.content_tree, "content")
        if r and messagebox.askyesno("Delete item", f"Delete “{r['title']}”?", parent=self.app.root):
            if self._guard(lambda: self.svc.delete_content(self.actor, r["content_id"]), "Deleted"):
                self._refresh_content()

    # ========================================================= discussions
    def _build_discussions(self, f: ttk.Frame) -> None:
        bar = ttk.Frame(f, style="CardBody.TFrame")
        bar.pack(fill=tk.X, pady=(0, 8))
        ttk.Button(bar, text="+  New discussion", style="Accent.TButton", command=self.new_thread).pack(side=tk.LEFT)
        self.mod_bar = ttk.Frame(bar, style="CardBody.TFrame")
        self.mod_bar.pack(side=tk.RIGHT)
        ttk.Button(self.mod_bar, text="Delete", style="Ghost.TButton",
                   command=lambda: self.moderate(delete=True)).pack(side=tk.RIGHT)
        ttk.Button(self.mod_bar, text="Lock / unlock", style="Ghost.TButton",
                   command=lambda: self.moderate(lock=True)).pack(side=tk.RIGHT, padx=(0, 8))
        ttk.Button(self.mod_bar, text="Pin / unpin", style="Ghost.TButton",
                   command=lambda: self.moderate(pin=True)).pack(side=tk.RIGHT, padx=(0, 8))
        split = ttk.Frame(f, style="CardBody.TFrame")
        split.pack(fill=tk.BOTH, expand=True)
        split.columnconfigure(0, weight=4, uniform="disc")
        split.columnconfigure(1, weight=6, uniform="disc")
        split.rowconfigure(0, weight=1)
        lw = ttk.Frame(split, style="CardBody.TFrame")
        lw.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        self.thread_tree = ui.make_tree(self.app, lw, [("Discussion", 190), ("Replies", 56), ("Last post", 100)],
                                        height=12, stretch_col="Discussion")
        self.thread_tree.bind("<<TreeviewSelect>>", lambda _e: self._show_thread())
        rw = ttk.Frame(split, style="CardBody.TFrame")
        rw.grid(row=0, column=1, sticky="nsew")
        rw.rowconfigure(0, weight=1)
        rw.columnconfigure(0, weight=1)
        self.thread_view = ReadView(rw, self.app)
        self.thread_view.grid(row=0, column=0, columnspan=2, sticky="nsew")
        self.reply_var = tk.StringVar(master=self)
        self.reply_entry = ttk.Entry(rw, textvariable=self.reply_var)
        self.reply_entry.grid(row=1, column=0, sticky="ew", pady=(8, 0), ipady=3)
        self.reply_entry.bind("<Return>", lambda _e: self.post_reply())
        ttk.Button(rw, text="Reply", style="Accent.TButton", command=self.post_reply).grid(row=1, column=1, padx=(8, 0),
                                                                                          pady=(8, 0))

    def _refresh_discussions(self) -> None:
        if self.staff:
            self.mod_bar.pack(side=tk.RIGHT)
        else:
            self.mod_bar.pack_forget()
        rows = self.svc.list_threads(self.actor, self.course_id)  # type: ignore[arg-type]
        self._rows["threads"] = rows
        keep = getattr(self, "_thread_keep", None)
        ui.fill_tree(self.thread_tree, [(("⚑  " if r["pinned"] else "") + r["title"] + ("  (locked)" if r["locked"] else ""),
                                         r["replies"], nice_time(r["last_activity"])) for r in rows],
                     lambda i, v: ("top",) if rows[i]["pinned"] else ())
        target = 0
        for i, r in enumerate(rows):
            if r["thread_id"] == keep:
                target = i
        if rows:
            self.thread_tree.selection_set(self.thread_tree.get_children()[target])
        else:
            self.thread_view.show([("No discussions yet. Start one to ask the class or your instructor a question.",
                                    "meta")])

    def _show_thread(self) -> None:
        r = self._selected(self.thread_tree, "threads")
        if not r:
            return
        self._thread_keep = r["thread_id"]
        t = self.svc.thread(self.actor, r["thread_id"])
        parts: List[Tuple[str, str]] = [(t["title"] + "\n", "h"),
                                        (f"{t['author']}  ·  {nice_time(t['created_at'])}"
                                         + ("  ·  locked" if t["locked"] else "") + "\n", "meta"),
                                        (t["body"] + "\n", "body")]
        for p in t["posts"]:
            staff = p["author_role"] in ("Faculty", "Administrator", "Instructor", "Teacher", "Doctor")
            parts.append((f"{p['author']}{'  (instructor)' if staff else ''}  ·  {nice_time(p['posted_at'])}\n",
                          "staff" if staff else "replymeta"))
            parts.append((p["body"] + "\n", "reply"))
        self.thread_view.show(parts)
        self.reply_entry.configure(state="disabled" if t["locked"] and not self.staff else "normal")

    def new_thread(self) -> None:
        FormDialog(self.app, "New discussion", [("title", "Title*", "entry", ()), ("body", "Message", "text", ("7",))],
                   lambda v: (self.svc.start_thread(self.actor, self.course_id, v["title"], v["body"]),  # type: ignore[arg-type]
                              self.app.toast("Discussion started"), self.after(10, self._refresh_discussions)),
                   subtitle="Everyone in the course can read and reply.", submit_text="Post")

    def post_reply(self) -> None:
        r = self._selected(self.thread_tree, "threads")
        text = self.reply_var.get().strip()
        if r and text and self._guard(lambda: self.svc.reply(self.actor, r["thread_id"], text)):
            self.reply_var.set("")
            self._refresh_discussions()

    def moderate(self, pin: bool = False, lock: bool = False, delete: bool = False) -> None:
        r = self._selected(self.thread_tree, "threads")
        if not r:
            return
        if delete and not messagebox.askyesno("Delete discussion", f"Delete “{r['title']}” and its replies?",
                                              parent=self.app.root):
            return
        self._guard(lambda: self.svc.moderate_thread(self.actor, r["thread_id"],
                                                     pinned=(not r["pinned"]) if pin else None,
                                                     locked=(not r["locked"]) if lock else None, delete=delete))
        self._refresh_discussions()

    # ========================================================= assignments
    def _build_assignments(self, f: ttk.Frame) -> None:
        sbar = self._bar(f, "staff")
        ttk.Button(sbar, text="+  New assignment", style="Accent.TButton", command=self.new_assignment).pack(side=tk.LEFT)
        ttk.Button(sbar, text="Grade submissions", style="Ghost.TButton", command=self.grade_assignment).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(sbar, text="Delete", style="Ghost.TButton", command=self.delete_assignment).pack(side=tk.RIGHT)
        ttk.Button(sbar, text="Edit", style="Ghost.TButton", command=self.edit_assignment).pack(side=tk.RIGHT, padx=(0, 8))
        tbar = self._bar(f, "student")
        ttk.Button(tbar, text="Open and submit", style="Accent.TButton", command=self.open_assignment).pack(side=tk.LEFT)
        ttk.Label(tbar, text="Late work loses the penalty shown for each day, up to the late window.",
                  style="CardMuted.TLabel").pack(side=tk.RIGHT)
        self.assign_tree = ui.make_tree(self.app, f, [("Title", 180), ("Type", 92), ("Due", 140), ("Points", 60),
                                                      ("Status", 190), ("Score", 80)], height=12, stretch_col="Title")
        self.assign_tree.bind("<Double-1>", lambda _e: self.grade_assignment() if self.staff else self.open_assignment())

    def _refresh_assignments(self) -> None:
        rows = self.svc.list_assignments(self.actor, self.course_id)  # type: ignore[arg-type]
        self._rows["assignments"] = rows
        out = []
        for a in rows:
            if self.staff:
                score = ""
                status = a["status"] + ("" if a["published"] else "  · draft")
            else:
                sub = a.get("submission") or {}
                _d, pen = self.svc.late_info(a, sub.get("submitted_at"))
                final = None if sub.get("score") is None else round(sub["score"] * (1 - pen / 100), 2)
                score = fmt_score(final, a["points"]) if final is not None else "-"
                status = a["status"]
            out.append((a["title"], a["category"], nice_time(a["due_at"]), f"{a['points']:g}", status, score))

        def tags(i: int, v: Sequence[Any]) -> Tuple[str, ...]:
            s = rows[i]["status"]
            if s.startswith(("Missing", "Overdue")) or "to grade" in s and not s.endswith(" 0 to grade"):
                return ("high",)
            if s.startswith("Graded"):
                return ("optimal",)
            if rows[i]["state"] == "open":
                return ("top",)
            return ()
        ui.fill_tree(self.assign_tree, out, tags)

    def _assignment_fields(self, with_file: bool = True) -> List[Field]:
        fields: List[Field] = [("title", "Title*", "entry", ()), ("category", "Type", "combo", ASSIGNMENT_CATEGORIES),
                               ("points", "Points", "entry", ()), ("due_at", "Due (YYYY-MM-DD HH:MM)", "entry", ()),
                               ("late_days", "Late window (days)", "entry", ()),
                               ("late_penalty", "Penalty per late day (%)", "entry", ()),
                               ("instructions", "Instructions", "text", ("6",))]
        if with_file:
            fields.append(("path", "Brief or template (optional)", "file", ()))
        fields.append(("published", "Visible to students", "check", ()))
        return fields

    def new_assignment(self) -> None:
        due = (datetime.date.today() + datetime.timedelta(days=7)).isoformat() + " 23:59"

        def submit(v: Dict[str, Any]) -> None:
            file_id = self._store_upload(v.get("path", ""))
            self.svc.create_assignment(self.actor, self.course_id, v["title"], v["due_at"], v["points"],  # type: ignore[arg-type]
                                       v["instructions"], v["category"], v["late_days"], v["late_penalty"], file_id,
                                       v["published"])
            self._after_post("Assignment created")
        FormDialog(self.app, "New assignment", self._assignment_fields(), submit,
                   values={"category": "Assignment", "points": "20", "due_at": due, "late_days": "3",
                           "late_penalty": "10", "published": True},
                   subtitle="Students upload a file or type an answer; you grade it with feedback.", submit_text="Create")

    def edit_assignment(self) -> None:
        a = self._selected(self.assign_tree, "assignments")
        if not a:
            return

        def submit(v: Dict[str, Any]) -> None:
            v.pop("path", None)
            self.svc.update_assignment(self.actor, a["assignment_id"], **v)
            self._after_post("Assignment updated")
        FormDialog(self.app, f"Edit {a['title']}", self._assignment_fields(with_file=False), submit,
                   values={**a, "points": f"{a['points']:g}", "due_at": a["due_at"][:16],
                           "late_penalty": f"{a['late_penalty']:g}", "published": bool(a["published"])})

    def delete_assignment(self) -> None:
        a = self._selected(self.assign_tree, "assignments")
        if a and messagebox.askyesno("Delete assignment", f"Delete “{a['title']}” and all its submissions and marks?",
                                     parent=self.app.root):
            if self._guard(lambda: self.svc.delete_assignment(self.actor, a["assignment_id"]), "Assignment deleted"):
                self._after_change()

    def open_assignment(self) -> None:
        a = self._selected(self.assign_tree, "assignments")
        if a:
            SubmitDialog(self, a)

    def grade_assignment(self) -> None:
        a = self._selected(self.assign_tree, "assignments")
        if a:
            GradeDialog(self, a)

    # ============================================================= quizzes
    def _build_quizzes(self, f: ttk.Frame) -> None:
        sbar = self._bar(f, "staff")
        ttk.Button(sbar, text="+  New quiz or exam", style="Accent.TButton", command=self.new_quiz).pack(side=tk.LEFT)
        ttk.Button(sbar, text="Questions", style="Ghost.TButton", command=self.edit_questions).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(sbar, text="Attempts and marking", style="Ghost.TButton", command=self.quiz_attempts).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(sbar, text="Delete", style="Ghost.TButton", command=self.delete_quiz).pack(side=tk.RIGHT)
        tbar = self._bar(f, "student")
        ttk.Button(tbar, text="Start", style="Accent.TButton", command=self.start_quiz).pack(side=tk.LEFT)
        ttk.Button(tbar, text="View result", style="Ghost.TButton", command=self.view_result).pack(side=tk.LEFT, padx=(8, 0))
        self.quiz_tree = ui.make_tree(self.app, f, [("Title", 140), ("Type", 76), ("Opens", 136), ("Closes", 136),
                                                    ("Time", 60), ("Marks", 60), ("Where", 90), ("Status", 170),
                                                    ("Score", 70)], height=12, stretch_col="Title")
        self.quiz_tree.bind("<Double-1>", lambda _e: self.quiz_attempts() if self.staff else self.start_or_view())

    def _refresh_quizzes(self) -> None:
        rows = self.svc.list_quizzes(self.actor, self.course_id)  # type: ignore[arg-type]
        self._rows["quizzes"] = rows
        out = []
        for q in rows:
            score = "" if self.staff else (fmt_score(q.get("best"), q["total"]) if q.get("best") is not None else "-")
            out.append((q["title"], q["category"], nice_time(q["opens_at"]), nice_time(q["closes_at"]),
                        f"{q['time_limit']} min", f"{q['total']:g}", q["location"] or "Online", q["status"], score))

        def tags(i: int, v: Sequence[Any]) -> Tuple[str, ...]:
            q = rows[i]
            if q["status"] in ("Open now", "In progress"):
                return ("top",)
            if q["status"] == "Missed" or "to mark" in q["status"]:
                return ("high",)
            if q["status"] == "Completed":
                return ("optimal",)
            return ()
        ui.fill_tree(self.quiz_tree, out, tags)

    def new_quiz(self) -> None:
        start = datetime.datetime.now().replace(minute=0, second=0) + datetime.timedelta(days=1)

        def submit(v: Dict[str, Any]) -> None:
            qid = self.svc.create_quiz(self.actor, self.course_id, v["title"], v["opens_at"], v["closes_at"],  # type: ignore[arg-type]
                                       v["time_limit"], v["category"], v["description"], v["max_attempts"],
                                       v["show_answers"], v["published"], v["location"])
            self._after_post("Created. Add its questions next.")
            self.after(50, lambda: QuestionsDialog(self, self.svc.quiz(qid)))
        FormDialog(self.app, "New quiz or exam", [
            ("title", "Title*", "entry", ()), ("category", "Type", "combo", QUIZ_CATEGORIES),
            ("time_limit", "Time limit (minutes)", "entry", ()),
            ("opens_at", "Opens (YYYY-MM-DD HH:MM)", "entry", ()), ("closes_at", "Closes (YYYY-MM-DD HH:MM)", "entry", ()),
            ("max_attempts", "Attempts allowed", "entry", ()), ("location", "Where (room or Online)", "entry", ()),
            ("description", "Instructions", "text", ("4",)),
            ("show_answers", "Show correct answers after it closes", "check", ()),
            ("published", "Visible to students", "check", ())], submit,
            values={"category": "Quiz", "time_limit": "20", "opens_at": start.strftime("%Y-%m-%d %H:%M"),
                    "closes_at": (start + datetime.timedelta(hours=8)).strftime("%Y-%m-%d %H:%M"), "max_attempts": "1",
                    "location": "Online", "show_answers": True, "published": True},
            subtitle="Multiple-choice and true/false questions are marked automatically.", submit_text="Create")

    def edit_questions(self) -> None:
        q = self._selected(self.quiz_tree, "quizzes")
        if q:
            QuestionsDialog(self, q)

    def quiz_attempts(self) -> None:
        q = self._selected(self.quiz_tree, "quizzes")
        if q:
            AttemptsDialog(self, q)

    def delete_quiz(self) -> None:
        q = self._selected(self.quiz_tree, "quizzes")
        if q and messagebox.askyesno("Delete", f"Delete “{q['title']}”, its questions and every attempt?",
                                     parent=self.app.root):
            if self._guard(lambda: self.svc.delete_quiz(self.actor, q["quiz_id"]), "Deleted"):
                self._after_change()

    def start_or_view(self) -> None:
        q = self._selected(self.quiz_tree, "quizzes")
        if not q:
            return
        if q["status"] in ("Open now", "In progress"):
            self.start_quiz()
        else:
            self.view_result()

    def start_quiz(self) -> None:
        q = self._selected(self.quiz_tree, "quizzes")
        if not q:
            return
        if q["status"] != "In progress" and not messagebox.askyesno(
                q["title"], f"Start {q['title']} now?\n\nYou have {q['time_limit']} minutes and "
                            f"{q['max_attempts']} attempt(s). The timer keeps running if you close the window.",
                parent=self.app.root):
            return
        attempt: Dict[str, Any] = {}
        if self._guard(lambda: attempt.update(self.svc.start_attempt(self.actor, q["quiz_id"]))):
            QuizDialog(self, attempt)

    def view_result(self) -> None:
        q = self._selected(self.quiz_tree, "quizzes")
        if not q:
            return
        done = [a for a in q.get("attempts", []) if a["submitted_at"]]
        if not done:
            messagebox.showinfo(q["title"], "You haven't submitted this yet.", parent=self.app.root)
            return
        ResultDialog(self, self.svc.attempt_result(self.actor, done[-1]["attempt_id"]))

    # ============================================================== grades
    def _build_grades(self, f: ttk.Frame) -> None:
        self.grade_head = ttk.Frame(f, style="CardBody.TFrame")
        self.grade_head.pack(fill=tk.X, pady=(0, 8))
        self.grade_summary = tk.StringVar(master=self)
        ttk.Label(self.grade_head, textvariable=self.grade_summary, style="CardTitleSmall.TLabel", wraplength=620,
                  justify=tk.LEFT).pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.grade_staff_btns = ttk.Frame(self.grade_head, style="CardBody.TFrame")
        ttk.Button(self.grade_staff_btns, text="Weights", style="Ghost.TButton", command=self.edit_weights).pack(side=tk.RIGHT)
        ttk.Button(self.grade_staff_btns, text="Export CSV", style="Ghost.TButton",
                   command=lambda: ui.export_tree_csv(self.app, self.grade_tree, "gradebook.csv")).pack(side=tk.RIGHT, padx=(0, 8))
        self.grade_wrap = ttk.Frame(f, style="CardBody.TFrame")
        self.grade_wrap.pack(fill=tk.BOTH, expand=True)
        self.grade_tree = ui.make_tree(self.app, self.grade_wrap, [("Item", 200)], height=12, stretch_col="Item")
        self.grade_tree.bind("<<TreeviewSelect>>", lambda _e: self._grade_feedback())
        self.grade_note = tk.StringVar(master=self)
        ttk.Label(f, textvariable=self.grade_note, style="CardMuted.TLabel", wraplength=720,
                  justify=tk.LEFT).pack(anchor=tk.W, pady=(8, 0))

    def _layout_grades(self) -> None:
        if self.staff:
            self.grade_staff_btns.pack(side=tk.RIGHT)
        else:
            self.grade_staff_btns.pack_forget()

    def _set_columns(self, tree: ttk.Treeview, columns: Sequence[Tuple[str, int]], stretch: str) -> None:
        tree.configure(columns=[c for c, _ in columns], displaycolumns=[c for c, _ in columns])
        for col, width in columns:
            tree.heading(col, text=col, anchor=tk.W)
            tree.column(col, width=width, minwidth=40, anchor=tk.W, stretch=(col == stretch))

    def _refresh_grades(self) -> None:
        if self.staff:
            book = self.svc.gradebook(self.actor, self.course_id)  # type: ignore[arg-type]
            items = book["items"]
            cols = [("Student", 170)] + [(short_title(it["title"]), 78) for it in items] + [
                ("Total %", 70), ("Grade", 56), ("Absence", 70)]
            # Treeview needs unique column ids
            seen: Dict[str, int] = {}
            uniq = []
            for name, w in cols:
                seen[name] = seen.get(name, 0) + 1
                uniq.append((name if seen[name] == 1 else f"{name} ({seen[name]})", w))
            self._set_columns(self.grade_tree, uniq, "")
            rows = []
            for s in book["students"]:
                cells = []
                for it in items:
                    sc = s["scores"].get(it["key"], {})
                    cells.append(fmt_score(sc.get("score")) if sc.get("score") is not None else (
                        "grade" if sc.get("status", "").startswith("Needs") else "-"))
                rows.append([s["full_name"]] + cells + [f"{s['total']:.1f}" if s["total"] is not None else "-",
                                                        s["letter"], f"{s['absence_pct']:.0f}%"])
            self._rows["grades"] = book["students"]
            ui.fill_tree(self.grade_tree, rows, lambda i, v: ("high",) if book["students"][i]["letter"] in ("F", "DN")
                         else (("moderate",) if book["students"][i]["absence_pct"] >= ABSENCE_WARNING else ()))
            w = book["weights"]
            avg = f"{book['average']:.1f}%" if book["average"] is not None else "-"
            self.grade_summary.set(f"Grade centre  ·  {len(book['students'])} students  ·  class average {avg}")
            self.grade_note.set("Weights: " + ", ".join(f"{c} {w[c]:g}%" for c in CATEGORIES) +
                                ". Totals use the categories graded so far. DN = denied the final (absence 25% or more).")
        else:
            g = self.svc.student_grades(self.actor, self.course_id)  # type: ignore[arg-type]
            self._set_columns(self.grade_tree, [("Item", 170), ("Type", 92), ("Due", 140), ("Score", 70),
                                                ("Out of", 60), ("Status", 160)], "Item")
            self._rows["grades"] = g["items"]
            ui.fill_tree(self.grade_tree, [(i["title"], i["category"], nice_time(i["due"]), fmt_score(i["score"]),
                                            f"{i['points']:g}", i["status"]) for i in g["items"]],
                         lambda k, v: ("high",) if g["items"][k]["status"] in ("Missing", "Missed") else
                         (("optimal",) if g["items"][k]["status"].startswith("Graded") else ()))
            total = f"{g['total']:.1f}%  ·  {g['letter']}  ({g['grade_points']:g} / 5)" if g["total"] is not None \
                else "No marks yet"
            att = g["attendance"]
            self.grade_summary.set(f"Your grade so far: {total}    ·    Absence {att['absence_pct']:.0f}% "
                                   f"({att['standing']})")
            cats = ", ".join(f"{c} {v:.0f}% (weight {g['weights'][c]:g})" for c, v in g["categories"].items()
                             if v is not None)
            self.grade_note.set(("By category: " + cats + ". " if cats else "") +
                                "Select an item to read the instructor's feedback.")

    def _grade_feedback(self) -> None:
        if self.staff:
            return
        r = self._selected(self.grade_tree, "grades")
        if r:
            self.grade_note.set(f"{r['title']}: " + (r["feedback"] or "No feedback written."))

    def edit_weights(self) -> None:
        w = self.svc.weights(self.course_id)  # type: ignore[arg-type]
        FormDialog(self.app, "Grade weights", [(c, f"{c} %", "entry", ()) for c in CATEGORIES],
                   lambda v: (self.svc.set_weights(self.actor, self.course_id, v), self._after_post("Weights saved")),  # type: ignore[arg-type]
                   values={c: f"{w[c]:g}" for c in CATEGORIES},
                   subtitle="How much each category counts toward the course total. They must add up to 100.")

    # ========================================================== attendance
    def _build_attendance(self, f: ttk.Frame) -> None:
        self.att_head = ttk.Frame(f, style="CardBody.TFrame")
        self.att_head.pack(fill=tk.X, pady=(0, 8))
        self.att_summary = tk.StringVar(master=self)
        ttk.Label(self.att_head, textvariable=self.att_summary, style="CardTitleSmall.TLabel", wraplength=560,
                  justify=tk.LEFT).pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.att_staff = ttk.Frame(self.att_head, style="CardBody.TFrame")
        ttk.Button(self.att_staff, text="Class register", style="Ghost.TButton", command=self.open_register).pack(side=tk.RIGHT)
        ttk.Button(self.att_staff, text="▣  Start QR check-in", style="Accent.TButton",
                   command=self.start_check_in).pack(side=tk.RIGHT, padx=(0, 8))
        self.att_student = ttk.Frame(self.att_head, style="CardBody.TFrame")
        ttk.Button(self.att_student, text="Check in to class", style="Accent.TButton",
                   command=self.student_check_in).pack(side=tk.RIGHT)
        self.att_tree = ui.make_tree(self.app, f, [("Date", 120)], height=12, stretch_col="Date")
        self.att_tree.bind("<Double-1>", lambda _e: self.open_register() if self.staff else None)
        self.att_note = tk.StringVar(master=self)
        ttk.Label(f, textvariable=self.att_note, style="CardMuted.TLabel", wraplength=720,
                  justify=tk.LEFT).pack(anchor=tk.W, pady=(8, 0))

    def _layout_attendance(self) -> None:
        if self.staff:
            self.att_student.pack_forget()
            self.att_staff.pack(side=tk.RIGHT)
        else:
            self.att_staff.pack_forget()
            self.att_student.pack(side=tk.RIGHT)

    def _refresh_attendance(self) -> None:
        if self.staff:
            rows = self.svc.list_sessions(self.actor, self.course_id)  # type: ignore[arg-type]
            self._rows["sessions"] = rows
            self._set_columns(self.att_tree, [("Date", 120), ("Time", 110), ("Present", 70), ("Late", 60),
                                              ("Absent", 70), ("Excused", 70), ("Check-in", 90)], "Date")
            ui.fill_tree(self.att_tree, [(datetime.date.fromisoformat(r["class_date"]).strftime("%a %d %b"),
                                          r["time_slot"], r["present"] or 0, r["late"] or 0, r["absent"] or 0,
                                          r["excused"] or 0, "Open now" if r["is_open"] else "Closed") for r in rows],
                         lambda i, v: ("top",) if rows[i]["is_open"] else ())
            by = self.svc.attendance_by_student(self.course_id)  # type: ignore[arg-type]
            denied = sum(1 for v in by.values() if v["absence_pct"] >= ABSENCE_DENIED)
            warn = sum(1 for v in by.values() if ABSENCE_WARNING <= v["absence_pct"] < ABSENCE_DENIED)
            held = len(rows)
            self.att_summary.set(f"{held} classes recorded  ·  {warn} students on warning  ·  {denied} denied (DN)")
            self.att_note.set("Start a QR check-in at the beginning of class: students scan the code or type the "
                              "6-digit number, which changes every 30 seconds. Double-click a class to edit its register.")
        else:
            a = self.svc.my_attendance(self.actor, self.course_id)  # type: ignore[arg-type]
            self._set_columns(self.att_tree, [("Date", 120), ("Time", 110), ("Status", 90), ("How", 80),
                                              ("Checked in", 140)], "Date")
            recs = list(reversed(a["records"]))
            self._rows["att"] = recs
            ui.fill_tree(self.att_tree, [(datetime.date.fromisoformat(r["class_date"]).strftime("%a %d %b"),
                                          r["time_slot"], r["status"], r["method"] or "",
                                          nice_time(r["checked_at"])) for r in recs],
                         lambda i, v: ("high",) if recs[i]["status"] == "Absent" else
                         (("moderate",) if recs[i]["status"] == "Late" else ()))
            c = a["counts"]
            self.att_summary.set(f"Absence {a['absence_pct']:.1f}%  ({a['standing']})   ·   Present {c['Present']}  ·  "
                                 f"Late {c['Late']}  ·  Absent {c['Absent']}  ·  Excused {c['Excused']}")
            self.att_note.set(f"At {ABSENCE_WARNING:.0f}% absence you get a warning; at {ABSENCE_DENIED:.0f}% you are "
                              "denied the final exam (DN). Late counts as attended; excused classes are not counted.")

    def start_check_in(self) -> None:
        info: Dict[str, Any] = {}
        if self._guard(lambda: info.update(self.svc.open_check_in(self.actor, self.course_id))):  # type: ignore[arg-type]
            CheckInWindow(self, info["session_id"])
            self._refresh_attendance()

    def open_register(self) -> None:
        r = self._selected(self.att_tree, "sessions")
        if r:
            RegisterDialog(self, r)

    def student_check_in(self) -> None:
        def submit(v: Dict[str, Any]) -> None:
            res = self.svc.check_in(self.actor, v["code"])
            self.app.toast(f"Checked in: {res['course']} ({res['status']})")
            self.after(10, self._after_change)
        FormDialog(self.app, "Check in to class", [("code", "Code from the screen*", "entry", ())], submit,
                   subtitle="Type the 6-digit code your instructor shows in class, or paste the text from scanning "
                            "the QR code with your phone.", submit_text="Check in", width=380)


# =============================================================================
# Assignment dialogs
# =============================================================================

class SubmitDialog(Dialog):
    """Student view of one assignment: instructions, brief, submission, feedback."""

    def __init__(self, page: LearningPage, a: Dict[str, Any]):
        self.page, self.a = page, a
        svc = page.svc
        sub = a.get("submission") or {}
        days, pen = svc.late_info(a, sub.get("submitted_at"))
        super().__init__(page.app, a["title"], f"{a['category']}  ·  {a['points']:g} points  ·  due "
                         f"{nice_time(a['due_at'])}  ·  {a['late_penalty']:g}% off per late day, up to "
                         f"{a['late_days']} days", width=600)
        self.body.columnconfigure(0, weight=1)
        self.body.rowconfigure(0, weight=1)
        view = ReadView(self.body, page.app, height=9)
        view.grid(row=0, column=0, sticky="nsew")
        parts = [("Instructions\n", "h"), ((a["instructions"] or "No written instructions.") + "\n", "body")]
        if sub.get("submitted_at"):
            parts += [("Your submission\n", "h"),
                      (f"Submitted {nice_time(sub['submitted_at'])}" + (f"  ·  {days} day(s) late, -{pen:g}%" if days else "")
                       + f"  ·  attempt {sub.get('attempt', 1)}\n", "warn" if days else "meta"),
                      ((sub.get("text") or "") + "\n", "body")]
        if sub.get("score") is not None:
            final = round(sub["score"] * (1 - pen / 100), 2)
            parts += [("Grade\n", "h"), (f"{fmt_score(final, a['points'])}\n", "ok"),
                      ((sub.get("feedback") or "No feedback.") + "\n", "body")]
        view.show(parts)
        files = ttk.Frame(self.body, style="CardBody.TFrame")
        files.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        if a.get("file_id"):
            ttk.Button(files, text="Open the brief", style="Ghost.TButton",
                       command=lambda: page.open_file(a["file_id"])).pack(side=tk.LEFT)
        if sub.get("file_id"):
            ttk.Button(files, text="Open my file", style="Ghost.TButton",
                       command=lambda: page.open_file(sub["file_id"])).pack(side=tk.LEFT, padx=(8, 0))
        self.can_submit = sub.get("score") is None and a["state"] != "closed"
        if self.can_submit:
            ttk.Label(self.body, text="ANSWER (OPTIONAL IF YOU ATTACH A FILE)", style="Field.TLabel").grid(
                row=2, column=0, sticky="w", pady=(10, 2))
            wrap = tk.Frame(self.body, bg=page.app.palette["border"])
            wrap.grid(row=3, column=0, sticky="ew")
            self.text = tk.Text(wrap, height=5, wrap="word", relief="flat", bd=0, padx=8, pady=6,
                                bg=page.app.palette["surface"], fg=page.app.palette["text"],
                                insertbackground=page.app.palette["text"], font=page.app.fonts["body"])
            self.text.pack(fill=tk.BOTH, expand=True, padx=1, pady=1)
            fl = ttk.Frame(self.body, style="CardBody.TFrame")
            fl.grid(row=4, column=0, sticky="ew", pady=(8, 0))
            self.path = tk.StringVar(master=self)
            ttk.Entry(fl, textvariable=self.path, state="readonly").pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=2)
            ttk.Button(fl, text="Attach file…", style="Ghost.TButton", command=self._browse).pack(side=tk.LEFT, padx=(8, 0))
            label = "Resubmit" if sub.get("submitted_at") else "Submit"
            if a["state"] == "late":
                label += " late"
            self.button("Close", self.destroy)
            self.button(label, self._submit, "Accent.TButton")
        else:
            self.button("Close", self.destroy, "Accent.TButton")
            if sub.get("score") is None:
                self.error.configure(text="The due date and late window have passed.")
        self.finish(minsize=(640, 620))

    def _browse(self) -> None:
        path = filedialog.askopenfilename(parent=self, title="Attach your work")
        if path:
            self.path.set(path)

    def _submit(self) -> None:
        page = self.page
        result: Dict[str, Any] = {}

        def go() -> None:
            file_id = page._store_upload(self.path.get())
            result.update(page.svc.submit_assignment(page.actor, self.a["assignment_id"],
                                                     self.text.get("1.0", "end-1c"), file_id))
        if self.run(go):
            late = f" ({result['days_late']} day(s) late, -{result['penalty']:g}%)" if result.get("days_late") else ""
            page.app.toast(f"Submitted {self.a['title']}{late}", "success")
            self.destroy()
            page._after_change()


class GradeDialog(Dialog):
    """Instructor grading: every student, their submission, score and feedback."""

    def __init__(self, page: LearningPage, a: Dict[str, Any]):
        self.page, self.a = page, a
        super().__init__(page.app, f"Grade · {a['title']}", f"{a['points']:g} points  ·  due {nice_time(a['due_at'])}  ·  "
                         f"late work loses {a['late_penalty']:g}% per day (applied to the total automatically)", width=820)
        self.body.columnconfigure(0, weight=5, uniform="g")
        self.body.columnconfigure(1, weight=5, uniform="g")
        self.body.rowconfigure(0, weight=1)
        lw = ttk.Frame(self.body, style="CardBody.TFrame")
        lw.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        self.tree = dialog_tree(page.app, lw, [("Student", 150), ("Status", 100), ("Submitted", 110), ("Score", 60)],
                                 height=14, stretch_col="Student")
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._show())
        rw = ttk.Frame(self.body, style="CardBody.TFrame")
        rw.grid(row=0, column=1, sticky="nsew")
        rw.columnconfigure(0, weight=1)
        rw.rowconfigure(0, weight=1)
        self.view = ReadView(rw, page.app, height=8)
        self.view.grid(row=0, column=0, columnspan=3, sticky="nsew")
        self.file_btn = ttk.Button(rw, text="Open submitted file", style="Ghost.TButton", command=self._open)
        self.file_btn.grid(row=1, column=0, sticky="w", pady=(8, 0))
        ttk.Label(rw, text="SCORE", style="Field.TLabel").grid(row=2, column=0, sticky="w", pady=(10, 2))
        self.score = tk.StringVar(master=self)
        se = ttk.Entry(rw, textvariable=self.score, width=10)
        se.grid(row=3, column=0, sticky="w", ipady=2)
        se.bind("<Return>", lambda _e: self._save(next_one=True))
        ttk.Label(rw, text="FEEDBACK", style="Field.TLabel").grid(row=4, column=0, sticky="w", pady=(10, 2))
        wrap = tk.Frame(rw, bg=page.app.palette["border"])
        wrap.grid(row=5, column=0, columnspan=3, sticky="ew")
        self.feedback = tk.Text(wrap, height=4, wrap="word", relief="flat", bd=0, padx=8, pady=6,
                                bg=page.app.palette["surface"], fg=page.app.palette["text"],
                                insertbackground=page.app.palette["text"], font=page.app.fonts["body"])
        self.feedback.pack(fill=tk.BOTH, expand=True, padx=1, pady=1)
        self.button("Close", self.destroy)
        self.button("Save and next", lambda: self._save(next_one=True), "Accent.TButton")
        self.button("Save", self._save)
        self.summary = tk.StringVar(master=self)
        ttk.Label(self.buttons, textvariable=self.summary, style="CardMuted.TLabel").pack(side=tk.LEFT)
        self._load()
        self.finish(minsize=(980, 640))

    def _load(self, keep: Optional[int] = None) -> None:
        self.rows = self.page.svc.submissions(self.page.actor, self.a["assignment_id"])
        ui.fill_tree(self.tree, [(r["full_name"], r["status"] + (f" · {r['days_late']}d late" if r["days_late"] else ""),
                                  nice_time(r["submitted_at"]), fmt_score(r["score"])) for r in self.rows],
                     lambda i, v: ("high",) if self.rows[i]["status"] in ("Needs grading", "Missing") else
                     (("optimal",) if self.rows[i]["status"] == "Graded" else ()))
        need = sum(1 for r in self.rows if r["status"] == "Needs grading")
        done = sum(1 for r in self.rows if r["status"] == "Graded")
        self.summary.set(f"{done} graded  ·  {need} waiting  ·  {len(self.rows)} students")
        target = keep if keep is not None else next((i for i, r in enumerate(self.rows) if r["status"] == "Needs grading"), 0)
        if self.rows:
            item = self.tree.get_children()[min(target, len(self.rows) - 1)]
            self.tree.selection_set(item)
            self.tree.see(item)

    def _current(self) -> Optional[Dict[str, Any]]:
        sel = self.tree.selection()
        return self.rows[self.tree.index(sel[0])] if sel else None

    def _show(self) -> None:
        r = self._current()
        if not r:
            return
        parts = [(r["full_name"] + "\n", "h"), (f"{r['username']}  ·  {r['status']}", "meta")]
        if r["submitted_at"]:
            parts += [(f"  ·  submitted {nice_time(r['submitted_at'])}" +
                       (f"  ·  {r['days_late']} day(s) late, -{r['penalty']:g}%" if r["days_late"] else ""), "meta")]
        parts += [("\n\n", "meta"), ((r["text"] or ("No written answer." if r["submitted_at"] else
                                                    "Nothing submitted. You can still enter a mark (e.g. 0 or a paper hand-in).")) + "\n",
                                     "body")]
        self.view.show(parts)
        self.file_btn.configure(state="normal" if r["file_id"] else "disabled",
                                text=f"Open {r['file_name']}" if r["file_name"] else "No file attached")
        self.score.set("" if r["score"] is None else f"{r['score']:g}")
        self.feedback.delete("1.0", tk.END)
        self.feedback.insert("1.0", r["feedback"] or "")

    def _open(self) -> None:
        r = self._current()
        if r:
            self.page.open_file(r["file_id"])

    def _save(self, next_one: bool = False) -> None:
        r = self._current()
        if not r:
            return
        idx = self.rows.index(r)
        if self.run(lambda: self.page.svc.grade_submission(self.page.actor, self.a["assignment_id"], r["student_id"],
                                                           self.score.get(), self.feedback.get("1.0", "end-1c"))):
            self._load(keep=idx + 1 if next_one else idx)
            self.page._after_change()


# =============================================================================
# Quiz dialogs
# =============================================================================

class QuizDialog(Dialog):
    """Taking a quiz: questions, a countdown, automatic submission at zero."""

    def __init__(self, page: LearningPage, attempt: Dict[str, Any]):
        self.page, self.attempt = page, attempt
        q = attempt["quiz"]
        super().__init__(page.app, q["title"], (q["description"] or "") + f"  ·  {len(attempt['questions'])} questions",
                         width=640)
        self.deadline = parse_ts(attempt["deadline"]) or datetime.datetime.now()
        self.offset = page.svc.now() - datetime.datetime.now().replace(microsecond=0)
        self.timer = tk.StringVar(master=self)
        tl = ttk.Label(self.buttons, textvariable=self.timer, style="CardTitleSmall.TLabel")
        tl.pack(side=tk.LEFT)
        canvas = tk.Canvas(self.body, highlightthickness=0, bd=0, bg=page.app.palette["surface"])
        sb = ttk.Scrollbar(self.body, orient=tk.VERTICAL, command=canvas.yview)
        inner = ttk.Frame(canvas, style="CardBody.TFrame")
        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        win = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win, width=e.width))
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self._wheel = lambda e: canvas.yview_scroll(int(-1 * (e.delta / 120)) if e.delta else 0, "units")
        canvas.bind_all("<MouseWheel>", self._wheel)
        self.answers: Dict[int, tk.StringVar] = {}
        for n, qq in enumerate(attempt["questions"], 1):
            box = ttk.Frame(inner, style="CardBody.TFrame", padding=(0, 8, 0, 8))
            box.pack(fill=tk.X)
            ttk.Label(box, text=f"Question {n}  ·  {qq['points']:g} mark{'s' if qq['points'] != 1 else ''}",
                      style="CardCaption.TLabel").pack(anchor=tk.W)
            ttk.Label(box, text=qq["prompt"], style="Card.TLabel", wraplength=560, justify=tk.LEFT).pack(
                anchor=tk.W, pady=(2, 6))
            var = tk.StringVar(master=self, value="")
            self.answers[qq["question_id"]] = var
            if qq["kind"] == "MCQ":
                for i, choice in enumerate(qq["choices"]):
                    tk.Radiobutton(box, text=choice, variable=var, value=str(i), anchor="w", justify=tk.LEFT,
                                   bg=page.app.palette["surface"], fg=page.app.palette["text"],
                                   selectcolor=page.app.palette["surface_alt"], activebackground=page.app.palette["surface"],
                                   activeforeground=page.app.palette["text"], font=page.app.fonts["body"],
                                   highlightthickness=0).pack(anchor=tk.W, padx=8)
            elif qq["kind"] == "TF":
                for choice in ("True", "False"):
                    tk.Radiobutton(box, text=choice, variable=var, value=choice, anchor="w",
                                   bg=page.app.palette["surface"], fg=page.app.palette["text"],
                                   selectcolor=page.app.palette["surface_alt"], activebackground=page.app.palette["surface"],
                                   activeforeground=page.app.palette["text"], font=page.app.fonts["body"],
                                   highlightthickness=0).pack(anchor=tk.W, padx=8)
            else:
                ttk.Entry(box, textvariable=var).pack(fill=tk.X, padx=8, ipady=2)
        self.button("Submit", self.submit, "Accent.TButton")
        self.button("Close (timer keeps running)", self.destroy)
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.done = False
        self._tick()
        self.finish(minsize=(720, 640))

    def destroy(self) -> None:
        try:
            self.unbind_all("<MouseWheel>")
        except tk.TclError:
            pass
        super().destroy()

    def _tick(self) -> None:
        if self.done or not self.winfo_exists():
            return
        left = int((self.deadline - (datetime.datetime.now() + self.offset)).total_seconds())
        if left <= 0:
            self.timer.set("Time is up, submitting…")
            self.submit(auto=True)
            return
        self.timer.set(f"Time left  {left // 60:02d}:{left % 60:02d}")
        self.after(1000, self._tick)

    def submit(self, auto: bool = False) -> None:
        if self.done:
            return
        blank = sum(1 for v in self.answers.values() if not v.get().strip())
        if not auto and blank and not messagebox.askyesno("Submit", f"{blank} question(s) are unanswered. Submit anyway?",
                                                          parent=self):
            return
        result: Dict[str, Any] = {}
        if self.run(lambda: result.update(self.page.svc.submit_attempt(
                self.page.actor, self.attempt["attempt_id"], {k: v.get() for k, v in self.answers.items()}))):
            self.done = True
            self.destroy()
            self.page._after_change()
            ResultDialog(self.page, result)


class ResultDialog(Dialog):
    def __init__(self, page: LearningPage, result: Dict[str, Any]):
        q = result["quiz"]
        score = result["score"]
        head = (f"Score {fmt_score(score, result['total'])}" if score is not None else
                f"Marked automatically: {fmt_score(result['auto_score'], result['total'])}. "
                f"Short answers are waiting for your instructor.")
        super().__init__(page.app, f"{q['title']} · result", head, width=600)
        view = ReadView(self.body, page.app, height=16)
        view.pack(fill=tk.BOTH, expand=True)
        parts: List[Tuple[str, str]] = []
        for n, it in enumerate(result["items"], 1):
            mark = {True: ("✓ correct", "ok"), False: ("✗ wrong", "bad"), None: ("… to be marked", "warn")}[it["right"]]
            parts += [(f"{n}. {it['prompt']}\n", "body"), (f"   {mark[0]}  ", mark[1]),
                      (f"your answer: {it['given'] or '(blank)'}", "meta")]
            if it.get("correct") is not None and it["right"] is not True:
                parts.append((f"   ·   correct: {it['correct']}", "meta"))
            parts.append(("\n\n", "meta"))
        if result.get("feedback"):
            parts += [("Feedback\n", "h"), (result["feedback"], "body")]
        view.show(parts)
        self.button("Close", self.destroy, "Accent.TButton")
        self.finish(minsize=(660, 560))


class QuestionsDialog(Dialog):
    """Instructor: list, add and remove a quiz's questions."""

    def __init__(self, page: LearningPage, quiz: Dict[str, Any]):
        self.page, self.quiz = page, quiz
        super().__init__(page.app, f"Questions · {quiz['title']}",
                         "Multiple choice: one choice per line, answer = the right choice's text or number (0 = first). "
                         "True/False: answer True or False. Short answer: an exact model answer is marked "
                         "automatically, anything else waits for you.", width=760)
        self.body.columnconfigure(0, weight=1)
        self.body.rowconfigure(0, weight=1)
        lw = ttk.Frame(self.body, style="CardBody.TFrame")
        lw.grid(row=0, column=0, sticky="nsew")
        self.tree = dialog_tree(page.app, lw, [("#", 36), ("Type", 60), ("Question", 360), ("Answer", 140),
                                                ("Marks", 56)], height=7, stretch_col="Question")
        form = ttk.Frame(self.body, style="CardBody.TFrame")
        form.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        form.columnconfigure(1, weight=1)
        self.kind = tk.StringVar(master=self, value="MCQ")
        self.prompt = tk.StringVar(master=self)
        self.answer = tk.StringVar(master=self)
        self.points = tk.StringVar(master=self, value="1")
        ttk.Label(form, text="TYPE", style="Field.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(form, text="QUESTION", style="Field.TLabel").grid(row=0, column=1, sticky="w", padx=(10, 0))
        ttk.Combobox(form, textvariable=self.kind, values=QUESTION_KINDS, state="readonly", width=8).grid(
            row=1, column=0, sticky="w", ipady=2)
        ttk.Entry(form, textvariable=self.prompt).grid(row=1, column=1, columnspan=3, sticky="ew", padx=(10, 0), ipady=2)
        ttk.Label(form, text="CHOICES (MULTIPLE CHOICE, ONE PER LINE)", style="Field.TLabel").grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(8, 2))
        wrap = tk.Frame(form, bg=page.app.palette["border"])
        wrap.grid(row=3, column=0, columnspan=2, sticky="ew")
        self.choices = tk.Text(wrap, height=4, wrap="word", relief="flat", bd=0, padx=8, pady=6,
                               bg=page.app.palette["surface"], fg=page.app.palette["text"],
                               insertbackground=page.app.palette["text"], font=page.app.fonts["body"])
        self.choices.pack(fill=tk.BOTH, expand=True, padx=1, pady=1)
        side = ttk.Frame(form, style="CardBody.TFrame")
        side.grid(row=2, column=2, rowspan=2, sticky="nw", padx=(10, 0))
        ttk.Label(side, text="ANSWER", style="Field.TLabel").pack(anchor=tk.W, pady=(8, 2))
        ttk.Entry(side, textvariable=self.answer, width=20).pack(anchor=tk.W, ipady=2)
        ttk.Label(side, text="MARKS", style="Field.TLabel").pack(anchor=tk.W, pady=(8, 2))
        ttk.Entry(side, textvariable=self.points, width=8).pack(anchor=tk.W, ipady=2)
        self.button("Close", self.destroy)
        self.button("Add question", self._add, "Accent.TButton")
        self.button("Delete selected", self._delete)
        self._load()
        self.finish(minsize=(860, 660))

    def _load(self) -> None:
        self.rows = self.page.svc.questions(self.page.actor, self.quiz["quiz_id"], with_answers=True)
        out = []
        for i, q in enumerate(self.rows, 1):
            ans = q.get("answer", "")
            if q["kind"] == "MCQ" and str(ans).isdigit() and int(ans) < len(q["choices"]):
                ans = q["choices"][int(ans)]
            out.append((i, q["kind"], q["prompt"], ans, f"{q['points']:g}"))
        ui.fill_tree(self.tree, out)

    def _add(self) -> None:
        choices = [c for c in self.choices.get("1.0", "end-1c").splitlines() if c.strip()]
        if self.run(lambda: self.page.svc.add_question(self.page.actor, self.quiz["quiz_id"], self.kind.get(),
                                                       self.prompt.get(), choices, self.answer.get(), self.points.get())):
            self.prompt.set("")
            self.answer.set("")
            self.choices.delete("1.0", tk.END)
            self._load()
            self.page._after_change()

    def _delete(self) -> None:
        sel = self.tree.selection()
        if sel:
            q = self.rows[self.tree.index(sel[0])]
            if self.run(lambda: self.page.svc.delete_question(self.page.actor, q["question_id"])):
                self._load()
                self.page._after_change()


class AttemptsDialog(Dialog):
    """Instructor: every attempt at a quiz, with marking of short answers."""

    def __init__(self, page: LearningPage, quiz: Dict[str, Any]):
        self.page, self.quiz = page, quiz
        super().__init__(page.app, f"Attempts · {quiz['title']}", f"{quiz['total']:g} marks  ·  "
                         f"{nice_time(quiz['opens_at'])} to {nice_time(quiz['closes_at'])}", width=820)
        self.body.columnconfigure(0, weight=5, uniform="a")
        self.body.columnconfigure(1, weight=6, uniform="a")
        self.body.rowconfigure(0, weight=1)
        lw = ttk.Frame(self.body, style="CardBody.TFrame")
        lw.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        self.tree = dialog_tree(page.app, lw, [("Student", 150), ("Submitted", 110), ("Score", 60), ("Status", 90)],
                                 height=14, stretch_col="Student")
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._show())
        rw = ttk.Frame(self.body, style="CardBody.TFrame")
        rw.grid(row=0, column=1, sticky="nsew")
        rw.columnconfigure(1, weight=1)
        rw.rowconfigure(0, weight=1)
        self.view = ReadView(rw, page.app, height=12)
        self.view.grid(row=0, column=0, columnspan=3, sticky="nsew")
        ttk.Label(rw, text="SCORE", style="Field.TLabel").grid(row=1, column=0, sticky="w", pady=(8, 2))
        ttk.Label(rw, text="FEEDBACK", style="Field.TLabel").grid(row=1, column=1, sticky="w", pady=(8, 2), padx=(10, 0))
        self.score = tk.StringVar(master=self)
        self.feedback = tk.StringVar(master=self)
        ttk.Entry(rw, textvariable=self.score, width=8).grid(row=2, column=0, sticky="w", ipady=2)
        ttk.Entry(rw, textvariable=self.feedback).grid(row=2, column=1, sticky="ew", padx=(10, 0), ipady=2)
        ttk.Button(rw, text="Save mark", style="Accent.TButton", command=self._save).grid(row=2, column=2, padx=(8, 0))
        self.button("Close", self.destroy)
        self.summary = tk.StringVar(master=self)
        ttk.Label(self.buttons, textvariable=self.summary, style="CardMuted.TLabel").pack(side=tk.LEFT)
        self._load()
        self.finish(minsize=(1000, 620))

    def _load(self, keep: int = 0) -> None:
        self.rows = [r for r in self.page.svc.quiz_attempts(self.page.actor, self.quiz["quiz_id"]) if r["submitted_at"]]
        ui.fill_tree(self.tree, [(r["full_name"], nice_time(r["submitted_at"]), fmt_score(r["score"]),
                                  "To mark" if r["needs_review"] else "Marked") for r in self.rows],
                     lambda i, v: ("high",) if self.rows[i]["needs_review"] else ())
        scores = [r["score"] for r in self.rows if r["score"] is not None]
        avg = f"{sum(scores) / len(scores):.1f}" if scores else "-"
        self.summary.set(f"{len(self.rows)} submitted  ·  {sum(r['needs_review'] for r in self.rows)} to mark  ·  "
                         f"average {avg} / {self.quiz['total']:g}")
        if self.rows:
            item = self.tree.get_children()[min(keep, len(self.rows) - 1)]
            self.tree.selection_set(item)
            self.tree.see(item)
        else:
            self.view.show([("Nobody has submitted yet.", "meta")])

    def _show(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        r = self.rows[self.tree.index(sel[0])]
        res = self.page.svc.attempt_result(self.page.actor, r["attempt_id"])
        parts: List[Tuple[str, str]] = [(r["full_name"] + "\n", "h"),
                                        (f"Automatic marks {fmt_score(r['auto_score'])}  ·  final "
                                         f"{fmt_score(r['score'])} / {self.quiz['total']:g}\n\n", "meta")]
        for n, it in enumerate(res["items"], 1):
            mark = {True: ("✓", "ok"), False: ("✗", "bad"), None: ("?", "warn")}[it["right"]]
            parts += [(f"{mark[0]} ", mark[1]), (f"{n}. {it['prompt']}\n", "body"),
                      (f"    answer: {it['given'] or '(blank)'}   ·   expected: {it['correct']}\n\n", "meta")]
        self.view.show(parts)
        self.score.set("" if r["score"] is None else f"{r['score']:g}")
        self.feedback.set(r["feedback"] or "")

    def _save(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        idx = self.tree.index(sel[0])
        r = self.rows[idx]
        if self.run(lambda: self.page.svc.mark_attempt(self.page.actor, r["attempt_id"], self.score.get(),
                                                       self.feedback.get())):
            self._load(keep=idx + 1)
            self.page._after_change()


# =============================================================================
# Attendance dialogs
# =============================================================================

class CheckInWindow(Dialog):
    """Instructor screen for the projector: QR code + 6-digit code that change every 30 s."""

    def __init__(self, page: LearningPage, session_id: int):
        self.page, self.session_id = page, session_id
        c = page.svc.course(page.course_id)  # type: ignore[arg-type]
        super().__init__(page.app, f"Check in · {c['course_code']}-{c['section']}",
                         "Students scan the QR code with their phone and paste the text into 'Check in to class', or "
                         "type the 6-digit number. It changes every 30 seconds so it can't be shared from outside.",
                         width=460, resizable=False)
        self.qr_holder = tk.Frame(self.body, bg="#FFFFFF", padx=10, pady=10)
        self.qr_holder.pack(pady=(4, 8))
        self.code = tk.StringVar(master=self)
        tk.Label(self.body, textvariable=self.code, font=(page.app.fonts["stat"][0], 40, "bold"),
                 bg=page.app.palette["surface"], fg=page.app.palette["primary"]).pack()
        self.info = tk.StringVar(master=self)
        ttk.Label(self.body, textvariable=self.info, style="CardMuted.TLabel").pack(pady=(4, 0))
        self.counts = tk.StringVar(master=self)
        ttk.Label(self.body, textvariable=self.counts, style="CardTitleSmall.TLabel").pack(pady=(6, 0))
        self.button("Close check-in", self._close_check_in, "Danger.TButton")
        self.button("Hide window", self.destroy)
        self._qr_text = ""
        self._tick()
        self.finish()

    def _tick(self) -> None:
        if not self.winfo_exists():
            return
        try:
            s = self.page.svc.live_code(self.page.actor, self.session_id)
        except _ERRORS:
            self.destroy()
            return
        if not s["is_open"]:
            self.code.set("Closed")
            self.info.set("Check-in is closed.")
            for w in self.qr_holder.winfo_children():
                w.destroy()
        else:
            if s["qr"] != self._qr_text:
                from .security_gui import QRCanvas

                for w in self.qr_holder.winfo_children():
                    w.destroy()
                QRCanvas(self.qr_holder, s["qr"], size=260).pack()
                self._qr_text = s["qr"]
            self.code.set(f"{s['code'][:3]} {s['code'][3:]}")
            closes = parse_ts(s["closes_at"])
            self.info.set(f"New code in {s['seconds_left']} s  ·  check-in closes at "
                          f"{closes.strftime('%H:%M') if closes else ''}  ·  after 10 minutes students are marked Late")
        c = s["counts"]
        self.counts.set(f"Present {c.get('Present', 0)}   ·   Late {c.get('Late', 0)}   ·   Not yet {c.get('Absent', 0)}")
        self.after(1000, self._tick)

    def _close_check_in(self) -> None:
        if self.run(lambda: self.page.svc.close_check_in(self.page.actor, self.session_id)):
            self.page.app.toast("Check-in closed. Students who didn't check in are absent.", "info")
            self.destroy()
            self.page._refresh_attendance()


class RegisterDialog(Dialog):
    """Instructor: the register for one class, with manual changes (e.g. excused)."""

    def __init__(self, page: LearningPage, session: Dict[str, Any]):
        self.page, self.session = page, session
        day = datetime.date.fromisoformat(session["class_date"]).strftime("%A %d %B")
        super().__init__(page.app, f"Register · {day}", f"{session['time_slot']}  ·  select students and set "
                         f"their status. Use Excused for medical or official excuses.", width=640)
        self.tree = dialog_tree(page.app, self.body, [("Student", 200), ("ID", 90), ("Status", 80), ("How", 70),
                                                       ("Checked in", 110)], height=14, stretch_col="Student")
        self.tree.configure(selectmode="extended")
        for status in reversed(ATTENDANCE_STATUSES):
            self.button(status, lambda s=status: self._set(s), "Accent.TButton" if status == "Present" else "Ghost.TButton")
        self.button("Close", self.destroy, side=tk.LEFT)
        self._load()
        self.finish(minsize=(720, 620))

    def _load(self) -> None:
        self.rows = self.page.svc.session_roster(self.page.actor, self.session["session_id"])
        ui.fill_tree(self.tree, [(r["full_name"], r["username"], r["status"], r["method"], nice_time(r["checked_at"]))
                                 for r in self.rows],
                     lambda i, v: ("high",) if self.rows[i]["status"] == "Absent" else
                     (("moderate",) if self.rows[i]["status"] == "Late" else ()))

    def _set(self, status: str) -> None:
        picked = [self.rows[self.tree.index(i)] for i in self.tree.selection()]
        if not picked:
            self.error.configure(text="Select one or more students first.")
            return
        if self.run(lambda: [self.page.svc.set_attendance(self.page.actor, self.session["session_id"], r["user_id"],
                                                          status) for r in picked]):
            self._load()
            self.page._refresh_attendance()


def add_learning_page(app: "ui.ResourceOptimizerApp") -> None:
    app.add_page("learning", "My Courses", LEARN_ICON, lambda m: LearningPage(m, app))
