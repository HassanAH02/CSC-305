"""Security Center page, "Account security" window and the session guard.

* :class:`SecurityCenterPage` (administrators): who is signed in right now,
  the full sign-in / sign-out history with session lengths, every security
  event, alerts raised by the detection rules, and the security policy.
* :class:`AccountSecurityDialog` (everyone): 2-step verification, password,
  where you are signed in, and your own recent sign-in activity.
* :class:`SessionGuard`: keeps the signed-in session alive, signs the user
  out after the idle timeout (with a one-minute warning), and follows an
  administrator's "Sign out" from another computer.

All rules and permission checks live in :mod:`app.sessions` and
:mod:`app.accounts`; this module only displays them.
"""

import datetime
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import gui as ui
from . import sessions as sec
from .accounts import AccountService, AdminPermissionError, AuthError, ValidationError
from .qrcode import qr_matrix

SECURITY_ICON = "⛨"  # ⛨ shield
_USER_ERRORS = (ValidationError, AuthError, AdminPermissionError, sec.SecurityPermissionError, ValueError)

RANGES = (("Today", 1), ("Last 7 days", 7), ("Last 30 days", 30), ("All time", None))
EVENT_FILTERS: Dict[str, Optional[List[str]]] = {
    "All events": None,
    "Sign-ins": [sec.SIGN_IN],
    "Sign-outs": [sec.SIGN_OUT, sec.TIMED_OUT, sec.APP_CLOSED, sec.CONNECTION_LOST, sec.SESSION_EXPIRED,
                  sec.SESSION_REVOKED],
    "Failed attempts": [sec.SIGN_IN_FAILED, sec.TWO_STEP_FAILED, sec.DISABLED_SIGN_IN],
    "Lockouts": [sec.ACCOUNT_LOCKED, sec.ACCOUNT_UNLOCKED],
    "Password & 2-step": [sec.PASSWORD_CHANGED, sec.PASSWORD_RESET, sec.PASSWORD_EXPIRED, sec.TWO_STEP_ENABLED,
                          sec.TWO_STEP_DISABLED, sec.RECOVERY_CODE_USED],
    "Policy changes": [sec.POLICY_CHANGED],
}
SEVERITY_LABEL = {"info": "Info", "warning": "Warning", "critical": "Critical"}
SEVERITY_TAG = {"info": "", "warning": "moderate", "critical": "high"}


def _short_time(value: Optional[str]) -> str:
    when = sec.parse(value)
    if not when:
        return ""
    today = datetime.date.today()
    if when.date() == today:
        return when.strftime("Today %H:%M")
    if when.date() == today - datetime.timedelta(days=1):
        return when.strftime("Yesterday %H:%M")
    if when.year == today.year:
        return f"{when.day} {when:%b %H:%M}"
    return f"{when.day} {when:%b %Y %H:%M}"


def _blend(c1: str, c2: str, t: float) -> str:
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, b))


# =============================================================================
# Charts
# =============================================================================

class ActivityChart(tk.Canvas):
    """Grouped bars: successful sign-ins and failed attempts per day."""

    def __init__(self, master: tk.Misc, app: "ui.ResourceOptimizerApp", height: int = 180):
        super().__init__(master, height=height, highlightthickness=0, bd=0)
        self.app = app
        self.data: List[Tuple[datetime.date, int, int]] = []
        self.bind("<Configure>", lambda _e: self.redraw())
        app.on_theme_change(self.redraw)

    def set_data(self, data: List[Tuple[datetime.date, int, int]]) -> None:
        self.data = data
        self.redraw()

    def redraw(self) -> None:
        p, f = self.app.palette, self.app.fonts
        self.delete("all")
        self.configure(bg=p["surface"])
        w, h = max(self.winfo_width(), 240), max(self.winfo_height(), 120)
        left, right, top, bottom = 36, 8, 22, 30
        pw, ph = w - left - right, h - top - bottom
        peak = max([max(ok, bad) for _d, ok, bad in self.data] + [4])
        step = max(1, -(-peak // 4))
        peak = step * 4
        for i in range(5):
            v = step * i
            y = top + ph - ph * v / peak
            self.create_line(left, y, w - right, y, fill=p["border"], dash=(2, 4) if v else ())
            self.create_text(left - 6, y, text=str(v), anchor="e", fill=p["muted"], font=f["small"])
        self.create_rectangle(left, 4, left + 10, 14, fill=p["primary"], outline="")
        self.create_text(left + 16, 9, text="Sign-ins", anchor="w", fill=p["muted"], font=f["small"])
        self.create_rectangle(left + 90, 4, left + 100, 14, fill=p["danger"], outline="")
        self.create_text(left + 106, 9, text="Failed attempts", anchor="w", fill=p["muted"], font=f["small"])
        if not self.data:
            return
        slot = pw / len(self.data)
        bar = max(3, min(16, slot * 0.32))
        for i, (day, ok, bad) in enumerate(self.data):
            cx = left + slot * (i + 0.5)
            for value, colour, dx in ((ok, p["primary"], -bar / 2 - 1), (bad, p["danger"], bar / 2 + 1)):
                if value:
                    y = top + ph - ph * value / peak
                    self.create_rectangle(cx + dx - bar / 2, y, cx + dx + bar / 2, top + ph, fill=colour, outline="")
            every = max(1, int(64 // max(slot, 1)) + (64 % max(slot, 1) > 0))
            if (len(self.data) - 1 - i) % every == 0:
                label = "Today" if day == datetime.date.today() else f"{day:%a} {day.day}"
                self.create_text(cx, top + ph + 14, text=label, fill=p["muted"], font=f["small"])


class HourStrip(tk.Canvas):
    """24 cells showing when people sign in (darker = busier)."""

    def __init__(self, master: tk.Misc, app: "ui.ResourceOptimizerApp"):
        super().__init__(master, height=48, highlightthickness=0, bd=0)
        self.app = app
        self.hours = [0] * 24
        self.bind("<Configure>", lambda _e: self.redraw())
        app.on_theme_change(self.redraw)

    def set_data(self, hours: Sequence[int]) -> None:
        self.hours = list(hours)
        self.redraw()

    def redraw(self) -> None:
        p, f = self.app.palette, self.app.fonts
        self.delete("all")
        self.configure(bg=p["surface"])
        w = max(self.winfo_width(), 240)
        cell = w / 24
        peak = max(self.hours + [1])
        for hour, n in enumerate(self.hours):
            colour = _blend(p["surface_alt"], p["primary"], 0.12 + 0.88 * n / peak) if n else p["surface_alt"]
            self.create_rectangle(hour * cell + 1, 2, (hour + 1) * cell - 1, 26, fill=colour, outline="")
            if hour % 3 == 0:
                self.create_text(hour * cell + 2, 38, text=f"{hour:02d}:00", anchor="w", fill=p["muted"],
                                 font=f["small"])


class QRCanvas(tk.Canvas):
    """Draws a QR code matrix (black modules on white, with a quiet zone)."""

    def __init__(self, master: tk.Misc, data: str, size: int = 200):
        matrix = qr_matrix(data)
        n = len(matrix) + 8
        scale = max(2, size // n)
        super().__init__(master, width=n * scale, height=n * scale, highlightthickness=0, bd=0, bg="#FFFFFF")
        for r, row in enumerate(matrix):
            for c, dark in enumerate(row):
                if dark:
                    x, y = (c + 4) * scale, (r + 4) * scale
                    self.create_rectangle(x, y, x + scale, y + scale, fill="#000000", outline="")


# =============================================================================
# Security Center (administrators)
# =============================================================================

class SecurityCenterPage(ui.Page):
    title = "Security Center"
    subtitle = "Who is signed in, every sign-in and sign-out, alerts and the security policy."

    TABS = (("overview", "Overview"), ("live", "Signed in now"), ("history", "Sign-in history"),
            ("events", "Security events"), ("alerts", "Alerts"), ("policy", "Policy"))

    def __init__(self, master: tk.Misc, app: "ui.ResourceOptimizerApp", accounts: AccountService):
        super().__init__(master, app)
        self.accounts = accounts
        self.service: sec.SecurityService = accounts.security
        self.tab = "overview"
        self._auto_job: Optional[str] = None

        bar = ttk.Frame(self, style="Page.TFrame")
        bar.pack(fill=tk.X, pady=(0, 12))
        self.tab_buttons: Dict[str, ttk.Button] = {}
        for key, label in self.TABS:
            btn = ttk.Button(bar, text=label, style="Seg.TButton", command=lambda k=key: self.show_tab(k))
            btn.pack(side=tk.LEFT, padx=(0, 6))
            self.tab_buttons[key] = btn
        ttk.Button(bar, text="Refresh", style="Ghost.TButton", command=self.refresh).pack(side=tk.RIGHT)
        self.export_btn = ttk.Button(bar, text="Export CSV", style="Ghost.TButton", command=self.export)
        self.export_btn.pack(side=tk.RIGHT, padx=(0, 8))

        self.body = ttk.Frame(self, style="Page.TFrame")
        self.body.pack(fill=tk.BOTH, expand=True)
        self.body.rowconfigure(0, weight=1)
        self.body.columnconfigure(0, weight=1)
        self.frames: Dict[str, ttk.Frame] = {}
        for key, _label in self.TABS:
            frame = ttk.Frame(self.body, style="Page.TFrame")
            frame.grid(row=0, column=0, sticky="nsew")
            self.frames[key] = frame
        self._build_overview(self.frames["overview"])
        self._build_live(self.frames["live"])
        self._build_history(self.frames["history"])
        self._build_events(self.frames["events"])
        self._build_alerts(self.frames["alerts"])
        self._build_policy(self.frames["policy"])
        self.show_tab("overview", refresh=False)

    # -- plumbing -----------------------------------------------------------
    @property
    def actor(self) -> Dict[str, Any]:
        return self.app.current_user or {}

    def show_tab(self, key: str, refresh: bool = True) -> None:
        self.tab = key
        self.frames[key].tkraise()
        for k, btn in self.tab_buttons.items():
            btn.configure(style="SegActive.TButton" if k == key else "Seg.TButton")
        self.export_btn.configure(state="normal" if key in ("live", "history", "events", "alerts") else "disabled")
        if refresh:
            self.refresh()

    def refresh(self) -> None:
        if not self.app._is_admin():
            return
        try:
            getattr(self, f"_refresh_{self.tab}")()
            self._refresh_alert_badge()
        except sec.SecurityPermissionError:
            return
        self._schedule_auto_refresh()

    def _schedule_auto_refresh(self) -> None:
        if self._auto_job is not None:
            try:
                self.after_cancel(self._auto_job)
            except tk.TclError:
                pass
        self._auto_job = self.after(30000, self._auto_refresh)

    def _auto_refresh(self) -> None:
        self._auto_job = None
        if self.app.current_page == "security" and self.tab in ("overview", "live"):
            self.refresh()
        elif self.app.current_page == "security":
            self._schedule_auto_refresh()

    def _refresh_alert_badge(self) -> None:
        n = len(self.service.alerts(self.actor, status="Open", limit=999))
        self.tab_buttons["alerts"].configure(text=f"Alerts ({n})" if n else "Alerts")

    def _toolbar(self, parent: tk.Misc) -> ttk.Frame:
        bar = ttk.Frame(parent, style="Page.TFrame")
        bar.pack(fill=tk.X, pady=(0, 10))
        return bar

    def _search(self, bar: ttk.Frame, on_change: Callable[[], None], width: int = 28) -> tk.StringVar:
        var = tk.StringVar(master=bar)
        var.trace_add("write", lambda *_: on_change())
        ttk.Label(bar, text=ui.ICONS["search"], style="PageMuted.TLabel").pack(side=tk.LEFT, padx=(0, 6))
        ttk.Entry(bar, textvariable=var, width=width).pack(side=tk.LEFT, ipady=3)
        return var

    def _combo(self, bar: ttk.Frame, values: Sequence[str], value: str, on_change: Callable[[], None],
               width: int = 16) -> tk.StringVar:
        var = tk.StringVar(master=bar, value=value)
        combo = ttk.Combobox(bar, textvariable=var, values=list(values), state="readonly", width=width)
        combo.pack(side=tk.LEFT, padx=(10, 0))
        combo.bind("<<ComboboxSelected>>", lambda _e: on_change())
        self.app.register_combo(combo)
        return var

    def export(self) -> None:
        tree = {"live": getattr(self, "live_tree", None), "history": getattr(self, "history_tree", None),
                "events": getattr(self, "events_tree", None), "alerts": getattr(self, "alerts_tree", None)}.get(self.tab)
        if tree is not None:
            ui.export_tree_csv(self.app, tree, f"security_{self.tab}_{datetime.date.today().isoformat()}.csv")

    def _selected_index(self, tree: ttk.Treeview) -> Optional[int]:
        sel = tree.selection()
        if not sel:
            messagebox.showinfo("Nothing selected", "Select a row first.", parent=self.app.root)
            return None
        return tree.index(sel[0])

    def _act(self, action: Callable[[], Any], success: str) -> None:
        try:
            action()
        except _USER_ERRORS as exc:
            messagebox.showwarning("Not allowed", str(exc), parent=self.app.root)
            return
        self.app.refresh_all()
        if success:
            self.app.toast(success, "success")

    # -- overview -----------------------------------------------------------
    def _build_overview(self, frame: ttk.Frame) -> None:
        stats = ttk.Frame(frame, style="Page.TFrame")
        stats.pack(fill=tk.X)
        self.kpi: Dict[str, Tuple[tk.StringVar, tk.StringVar]] = {}
        specs = [("online", "Signed in now"), ("today", "Sign-ins today"), ("failed", "Failed attempts · 24h"),
                 ("locked", "Locked accounts"), ("alerts", "Open alerts")]
        for i, (key, label) in enumerate(specs):
            c = self.card(stats, padding=(16, 12))
            c.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 12, 0))
            stats.columnconfigure(i, weight=1, uniform="kpi")
            value, sub = tk.StringVar(master=c, value="0"), tk.StringVar(master=c, value="")
            ttk.Label(c, text=label.upper(), style="CardCaption.TLabel").pack(anchor=tk.W)
            ttk.Label(c, textvariable=value, style="Stat.TLabel").pack(anchor=tk.W, pady=(2, 0))
            ttk.Label(c, textvariable=sub, style="CardMuted.TLabel").pack(anchor=tk.W)
            self.kpi[key] = (value, sub)
            if key in ("online", "alerts", "locked", "failed"):
                target = {"online": "live", "alerts": "alerts", "locked": "alerts", "failed": "events"}[key]
                for w in [c] + list(c.winfo_children()):
                    w.bind("<Button-1>", lambda _e, t=target, k=key: self._kpi_click(t, k))
                    w.configure(cursor="hand2")

        body = ttk.Frame(frame, style="Page.TFrame")
        body.pack(fill=tk.BOTH, expand=True, pady=(14, 0))
        body.columnconfigure(0, weight=1, uniform="ov")
        body.columnconfigure(1, weight=1, uniform="ov")
        body.rowconfigure(0, weight=1)

        left = self.card(body)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        ttk.Label(left, text="Sign-in activity · last 14 days", style="CardTitle.TLabel").pack(anchor=tk.W)
        self.chart_note = tk.StringVar(master=left)
        ttk.Label(left, textvariable=self.chart_note, style="CardMuted.TLabel").pack(anchor=tk.W, pady=(2, 6))
        self.chart = ActivityChart(left, self.app)
        self.chart.pack(fill=tk.BOTH, expand=True)
        ttk.Label(left, text="BUSIEST SIGN-IN HOURS", style="CardCaption.TLabel").pack(anchor=tk.W, pady=(10, 4))
        self.hours = HourStrip(left, self.app)
        self.hours.pack(fill=tk.X)

        right = self.card(body)
        right.grid(row=0, column=1, sticky="nsew")
        top = ttk.Frame(right, style="CardBody.TFrame")
        top.pack(fill=tk.X)
        ttk.Label(top, text="Latest alerts", style="CardTitle.TLabel").pack(side=tk.LEFT)
        ttk.Button(top, text="All alerts " + ui.ICONS["next"], style="Ghost.TButton",
                   command=lambda: self.show_tab("alerts")).pack(side=tk.RIGHT)
        self.health_var = tk.StringVar(master=right)
        health = ttk.Label(right, textvariable=self.health_var, style="CardMuted.TLabel", justify=tk.LEFT,
                           wraplength=460)
        health.pack(side=tk.BOTTOM, anchor=tk.W, fill=tk.X)
        ttk.Label(right, text="ACCOUNT HEALTH", style="CardCaption.TLabel").pack(side=tk.BOTTOM, anchor=tk.W,
                                                                                pady=(10, 2))
        right.bind("<Configure>", lambda e: health.configure(wraplength=max(200, e.width - 40)))
        self.ov_alerts = ui.make_tree(self.app, right, [("When", 125), ("Level", 70), ("Alert", 420)], height=6,
                                      stretch_col="Alert")

    def _kpi_click(self, tab: str, key: str) -> None:
        self.show_tab(tab, refresh=False)
        if key == "failed":
            self.ev_type.set("Failed attempts")
            self.ev_range.set("Today")
        self.refresh()

    def _refresh_overview(self) -> None:
        o = self.service.overview(self.actor)
        self.kpi["online"][0].set(str(o["active_users"]))
        self.kpi["online"][1].set(f"{o['active_sessions']} open session{'s' * (o['active_sessions'] != 1)}")
        self.kpi["today"][0].set(str(o["sign_ins_today"]))
        self.kpi["today"][1].set(f"by {o['users_today']} {'person' if o['users_today'] == 1 else 'people'}")
        self.kpi["failed"][0].set(str(o["failed_24h"]))
        top = o["top_failed"][0] if o["top_failed"] else None
        self.kpi["failed"][1].set(f"most on '{top[0]}'" if top else "none")
        self.kpi["locked"][0].set(str(o["locked_now"]))
        self.kpi["locked"][1].set("right now")
        self.kpi["alerts"][0].set(str(o["open_alerts"]))
        self.kpi["alerts"][1].set(f"{o['critical_alerts']} critical" if o["critical_alerts"] else "to review")
        self.chart.set_data(o["daily"])
        total_ok = sum(d[1] for d in o["daily"])
        total_bad = sum(d[2] for d in o["daily"])
        self.chart_note.set(f"{total_ok} sign-ins and {total_bad} failed attempts · "
                            f"average session {o['avg_session_minutes']} min")
        self.hours.set_data(o["by_hour"])
        alerts = self.service.alerts(self.actor, status="Open", limit=12)
        ui.fill_tree(self.ov_alerts, [(_short_time(a["created_at"]), SEVERITY_LABEL.get(a["severity"], a["severity"]),
                                       a["message"]) for a in alerts],
                     lambda i, _v: (SEVERITY_TAG.get(alerts[i]["severity"], ""),))
        ends = ", ".join(f"{n} {r.lower()}" for r, n in o["end_reasons"][:4]) or "no sessions yet"
        pct = round(100 * o["two_step_users"] / o["accounts"]) if o["accounts"] else 0
        policy = self.service.policy()
        idle = f"{policy['idle_timeout_minutes']} idle minutes" if policy["idle_timeout_minutes"] else "never (idle)"
        self.health_var.set(
            f"2-step verification: {o['two_step_users']} of {o['accounts']} accounts ({pct}%), "
            f"{o['admins_two_step']} of {o['admins']} administrators.  "
            f"Sessions ended: {ends}.  "
            f"Policy: sign out after {idle}, lock after {policy['max_failed_attempts']} failed attempts.")

    # -- signed in now ------------------------------------------------------
    def _build_live(self, frame: ttk.Frame) -> None:
        bar = self._toolbar(frame)
        self.live_note = tk.StringVar(master=bar)
        ttk.Label(bar, textvariable=self.live_note, style="PageMuted.TLabel").pack(side=tk.LEFT)
        ttk.Button(bar, text="Sign out selected", style="Danger.TButton", command=self._revoke).pack(side=tk.RIGHT)
        card = self.card(frame)
        card.pack(fill=tk.BOTH, expand=True)
        self.live_tree = ui.make_tree(self.app, card, [
            ("User", 120), ("Name", 230), ("Role", 110), ("Signed in", 140), ("Duration", 90),
            ("Last active", 100), ("Device", 220), ("2-step", 70)], height=16, stretch_col="Name")
        self._live_rows: List[Dict[str, Any]] = []

    def _refresh_live(self) -> None:
        rows = self.service.active_sessions(self.actor)
        self._live_rows = rows
        mine = (self.app.session or {}).get("session_id") if hasattr(self.app, "session") else None
        ui.fill_tree(self.live_tree, [
            (r["username"], r["full_name"] + ("  (you)" if r["session_id"] == mine else ""), r["role"],
             _short_time(r["started_at"]), r["duration"], r["idle"], r["device"], "Yes" if r["used_2fa"] else "No")
            for r in rows], lambda i, _v: ("optimal",) if rows[i]["session_id"] == mine else ())
        people = len({r["user_id"] for r in rows})
        self.live_note.set(f"{people} {'person' if people == 1 else 'people'} signed in, {len(rows)} session"
                           f"{'s' * (len(rows) != 1)}. Updates every 30 seconds.")

    def _revoke(self) -> None:
        i = self._selected_index(self.live_tree)
        if i is None or i >= len(self._live_rows):
            return
        row = self._live_rows[i]
        mine = (getattr(self.app, "session", None) or {}).get("session_id")
        if row["session_id"] == mine:
            messagebox.showinfo("This is you", "Use Sign out in the top bar to end your own session.",
                                parent=self.app.root)
            return
        if messagebox.askyesno("Sign out user", f"Sign {row['full_name']} out on {row['device']}?",
                               parent=self.app.root):
            self._act(lambda: self.service.revoke_session(self.actor, row["session_id"]),
                      f"{row['username']} will be signed out within a minute")

    # -- history ------------------------------------------------------------
    def _build_history(self, frame: ttk.Frame) -> None:
        bar = self._toolbar(frame)
        self.hist_search = self._search(bar, self.refresh)
        self.hist_range = self._combo(bar, [r for r, _ in RANGES], "Last 7 days", self.refresh)
        self.hist_note = tk.StringVar(master=bar)
        ttk.Label(bar, textvariable=self.hist_note, style="PageMuted.TLabel").pack(side=tk.RIGHT)
        card = self.card(frame)
        card.pack(fill=tk.BOTH, expand=True)
        self.history_tree = ui.make_tree(self.app, card, [
            ("User", 120), ("Name", 210), ("Role", 100), ("Signed in", 140), ("Signed out", 140),
            ("Duration", 90), ("How it ended", 160), ("Device", 210)], height=16, stretch_col="Name")

    def _days(self, label: str) -> Optional[int]:
        return dict(RANGES).get(label, 7)

    def _refresh_history(self) -> None:
        rows = self.service.session_history(self.actor, self._days(self.hist_range.get()), self.hist_search.get())

        def tags(i: int, _v: Any) -> Tuple[str, ...]:
            r = rows[i]
            if not r["ended_at"]:
                return ("optimal",)
            if r["end_reason"] in ("Signed out by admin", "Connection lost"):
                return ("moderate",)
            return ()

        ui.fill_tree(self.history_tree, [
            (r["username"], r["full_name"], r["role"], _short_time(r["started_at"]),
             _short_time(r["ended_at"]) if r["ended_at"] else "● Active now", r["duration"],
             r["end_reason"] or "Still signed in", r["device"]) for r in rows], tags)
        total = sum(r["duration_s"] or 0 for r in rows)
        people = len({r["user_id"] for r in rows})
        self.hist_note.set(f"{len(rows)} sessions · {people} people · {sec.format_duration(total)} in total")

    # -- events -------------------------------------------------------------
    def _build_events(self, frame: ttk.Frame) -> None:
        bar = self._toolbar(frame)
        self.ev_search = self._search(bar, self.refresh)
        self.ev_type = self._combo(bar, list(EVENT_FILTERS), "All events", self.refresh, width=18)
        self.ev_range = self._combo(bar, [r for r, _ in RANGES], "Last 7 days", self.refresh)
        self.ev_note = tk.StringVar(master=bar)
        ttk.Label(bar, textvariable=self.ev_note, style="PageMuted.TLabel").pack(side=tk.RIGHT)
        card = self.card(frame)
        card.pack(fill=tk.BOTH, expand=True)
        self.events_tree = ui.make_tree(self.app, card, [
            ("Time", 140), ("User", 120), ("Name", 190), ("Event", 170), ("Details", 300), ("Device", 200)],
            height=16, stretch_col="Details")

    def _refresh_events(self) -> None:
        rows = self.service.events(self.actor, self._days(self.ev_range.get()),
                                   EVENT_FILTERS.get(self.ev_type.get()), self.ev_search.get())
        ui.fill_tree(self.events_tree, [
            (_short_time(r["occurred_at"]), r["username"] or "(unknown)", r["full_name"], r["label"], r["details"],
             r["device"]) for r in rows], lambda i, _v: (SEVERITY_TAG.get(rows[i]["severity"], ""),))
        bad = sum(r["severity"] != "info" for r in rows)
        self.ev_note.set(f"{len(rows)} events · {bad} need attention")

    def show_user_activity(self, username: str) -> None:
        self.show_tab("events", refresh=False)
        self.ev_type.set("All events")
        self.ev_range.set("Last 30 days")
        self.ev_search.set(username)  # triggers refresh

    # -- alerts -------------------------------------------------------------
    def _build_alerts(self, frame: ttk.Frame) -> None:
        bar = self._toolbar(frame)
        self.al_filter = self._combo(bar, ["Open", "All alerts"], "Open", self.refresh, width=12)
        ttk.Button(bar, text="Mark all reviewed", style="Ghost.TButton", command=self._ack_all).pack(side=tk.RIGHT)
        ttk.Button(bar, text="Mark reviewed", style="Accent.TButton", command=self._ack).pack(side=tk.RIGHT,
                                                                                              padx=(0, 8))
        ttk.Button(bar, text="Unlock account", style="Ghost.TButton", command=self._unlock).pack(side=tk.RIGHT,
                                                                                                 padx=(0, 8))
        ttk.Button(bar, text="User's activity", style="Ghost.TButton", command=self._alert_activity).pack(
            side=tk.RIGHT, padx=(0, 8))
        card = self.card(frame)
        card.pack(fill=tk.BOTH, expand=True)
        self.alerts_tree = ui.make_tree(self.app, card, [
            ("When", 140), ("Level", 80), ("Type", 170), ("User", 110), ("What happened", 420), ("Status", 160)],
            height=16, stretch_col="What happened")
        self.alerts_tree.configure(selectmode="extended")
        self._alert_rows: List[Dict[str, Any]] = []

    def _refresh_alerts(self) -> None:
        rows = self.service.alerts(self.actor, status="Open" if self.al_filter.get() == "Open" else None)
        self._alert_rows = rows
        ui.fill_tree(self.alerts_tree, [
            (_short_time(a["created_at"]), SEVERITY_LABEL.get(a["severity"], a["severity"]),
             a["alert_type"].replace("_", " ").title(), a["username"] or "-", a["message"],
             "Open" if a["status"] == "Open" else f"Reviewed by {a['acknowledged_by']}") for a in rows],
            lambda i, _v: (SEVERITY_TAG.get(rows[i]["severity"], "") if rows[i]["status"] == "Open" else "cancelled",))

    def _selected_alerts(self) -> List[Dict[str, Any]]:
        idx = [self.alerts_tree.index(s) for s in self.alerts_tree.selection()]
        return [self._alert_rows[i] for i in idx if i < len(self._alert_rows)]

    def _ack(self) -> None:
        chosen = self._selected_alerts()
        if not chosen:
            messagebox.showinfo("Nothing selected", "Select one or more alerts first.", parent=self.app.root)
            return
        self._act(lambda: self.service.acknowledge_alerts(self.actor, [a["alert_id"] for a in chosen]),
                  f"{len(chosen)} alert{'s' * (len(chosen) != 1)} marked as reviewed")

    def _ack_all(self) -> None:
        if messagebox.askyesno("Mark all reviewed", "Mark every open alert as reviewed?", parent=self.app.root):
            self._act(lambda: self.service.acknowledge_alerts(self.actor, None), "All alerts marked as reviewed")

    def _unlock(self) -> None:
        chosen = [a for a in self._selected_alerts() if a["user_id"]]
        if not chosen:
            messagebox.showinfo("Nothing selected", "Select an alert about an account first.", parent=self.app.root)
            return
        a = chosen[0]
        self._act(lambda: self.accounts.unlock_user(self.actor, a["user_id"]), f"{a['username']} can sign in again")

    def _alert_activity(self) -> None:
        chosen = [a for a in self._selected_alerts() if a["username"]]
        if chosen:
            self.show_user_activity(chosen[0]["username"])

    # -- policy -------------------------------------------------------------
    def _build_policy(self, frame: ttk.Frame) -> None:
        frame.columnconfigure(0, weight=3, uniform="pol")
        frame.columnconfigure(1, weight=2, uniform="pol")
        card = self.card(frame, padding=(24, 20))
        card.grid(row=0, column=0, sticky="new", padx=(0, 14))
        card.columnconfigure(1, weight=1)
        ttk.Label(card, text="Security policy", style="CardTitle.TLabel").grid(row=0, column=0, columnspan=2,
                                                                              sticky="w")
        ttk.Label(card, text="Applies to everyone at their next sign-in or password change. "
                             "The idle timeout applies within a minute.",
                  style="CardMuted.TLabel").grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 12))
        self.policy_vars: Dict[str, tk.Variable] = {}
        row = 2
        for key, (_default, low, high, label) in sec.POLICY_FIELDS.items():
            if key in sec.BOOLEAN_POLICY:
                var: tk.Variable = tk.BooleanVar(master=card)
                ttk.Checkbutton(card, text=label, variable=var, style="Card.TCheckbutton").grid(
                    row=row, column=0, columnspan=2, sticky="w", pady=5)
            else:
                var = tk.StringVar(master=card)
                ttk.Label(card, text=label, style="Card.TLabel").grid(row=row, column=0, sticky="w", pady=5,
                                                                      padx=(0, 18))
                ttk.Spinbox(card, from_=low, to=high, textvariable=var, width=8).grid(row=row, column=1, sticky="w")
            self.policy_vars[key] = var
            row += 1
        self.policy_error = ttk.Label(card, text="", style="CardDanger.TLabel")
        self.policy_error.grid(row=row, column=0, columnspan=2, sticky="w", pady=(10, 0))
        buttons = ttk.Frame(card, style="CardBody.TFrame")
        buttons.grid(row=row + 1, column=0, columnspan=2, sticky="w", pady=(10, 0))
        ttk.Button(buttons, text="Save policy", style="Accent.TButton", command=self._save_policy).pack(side=tk.LEFT)
        ttk.Button(buttons, text="Undo changes", style="Ghost.TButton", command=self._refresh_policy).pack(
            side=tk.LEFT, padx=(8, 0))
        tips = self.card(frame, padding=(22, 20))
        tips.grid(row=0, column=1, sticky="new")
        ttk.Label(tips, text="Built-in protection", style="CardTitle.TLabel").pack(anchor=tk.W)
        notes = [
            ("Passwords", "Salted PBKDF2-SHA256 hashes (600,000 rounds). Common passwords and passwords containing "
                          "the user's name are refused."),
            ("2-step verification", "Anyone can add an authenticator app (QR code + recovery codes) "),
            ("Sessions", "Every sign-in and sign-out is recorded with its device and length. Admins can sign "
                         "anyone out from Signed in now."),
            ("Alerts", "Password guessing, locked accounts, username guessing, sign-ins after failures, new devices, "
                       "admins signing in between midnight and 5 AM, and the same account on two devices."),
        ]
        for title, text in notes:
            ttk.Label(tips, text=title.upper(), style="CardCaption.TLabel").pack(anchor=tk.W, pady=(12, 0))
            label = ttk.Label(tips, text=text, style="Card.TLabel", justify=tk.LEFT, wraplength=380)
            label.pack(anchor=tk.W, fill=tk.X)
            tips.bind("<Configure>", lambda e, w=tips: [c.configure(wraplength=max(200, e.width - 44))
                                                        for c in w.winfo_children()
                                                        if str(c.cget("style")) == "Card.TLabel"], add="+")

    def _refresh_policy(self) -> None:
        self.policy_error.configure(text="")
        for key, value in self.service.policy().items():
            var = self.policy_vars[key]
            var.set(bool(value) if isinstance(var, tk.BooleanVar) else str(value))

    def _save_policy(self) -> None:
        values = {k: v.get() for k, v in self.policy_vars.items()}
        try:
            self.service.update_policy(self.actor, values)
        except _USER_ERRORS as exc:
            self.policy_error.configure(text=str(exc))
            return
        self._refresh_policy()
        guard = getattr(self.app, "session_guard", None)
        if guard is not None:
            guard.reload_policy()
        self.app.toast("Security policy saved", "success")


# =============================================================================
# Account security (every signed-in user)
# =============================================================================

class _Dialog(tk.Toplevel):
    def __init__(self, app: "ui.ResourceOptimizerApp", title: str):
        super().__init__(app.root)
        self.app = app
        self.title(title)
        self.configure(bg=app.palette["surface"])
        self.resizable(False, False)
        if app.root.winfo_viewable():
            self.transient(app.root)
        self.bind("<Escape>", lambda _e: self.destroy())
        self.body = ttk.Frame(self, style="CardBody.TFrame", padding=(26, 22, 26, 20))
        self.body.pack(fill=tk.BOTH, expand=True)

    def place_and_grab(self) -> None:
        self.update_idletasks()
        root = self.app.root
        if root.winfo_viewable():
            x = root.winfo_rootx() + (root.winfo_width() - self.winfo_reqwidth()) // 2
            y = root.winfo_rooty() + max(20, (root.winfo_height() - self.winfo_reqheight()) // 3)
            self.geometry(f"+{max(0, x)}+{max(0, y)}")
        try:
            self.grab_set()
        except tk.TclError:
            pass


class RecoveryCodesDialog(_Dialog):
    def __init__(self, app: "ui.ResourceOptimizerApp", codes: List[str], username: str):
        super().__init__(app, "Recovery codes")
        self.codes = codes
        b = self.body
        ttk.Label(b, text="Save your recovery codes", style="CardTitle.TLabel").pack(anchor=tk.W)
        ttk.Label(b, style="CardMuted.TLabel", wraplength=380, justify=tk.LEFT, text=(
            "If you lose your phone, each code lets you sign in once instead of a 6-digit code. Keep them somewhere "
            "safe. They won't be shown again.")).pack(anchor=tk.W, pady=(4, 12))
        grid = tk.Frame(b, bg=app.palette["surface_alt"], padx=18, pady=12)
        grid.pack(fill=tk.X)
        for i, code in enumerate(codes):
            tk.Label(grid, text=code, font=app.fonts["mono"], bg=app.palette["surface_alt"], fg=app.palette["text"],
                     padx=14, pady=3).grid(row=i // 2, column=i % 2)
        buttons = ttk.Frame(b, style="CardBody.TFrame")
        buttons.pack(fill=tk.X, pady=(14, 0))
        ttk.Button(buttons, text="Done", style="Accent.TButton", command=self.destroy).pack(side=tk.RIGHT)
        ttk.Button(buttons, text="Save as file", style="Ghost.TButton",
                   command=lambda: self._save(username)).pack(side=tk.RIGHT, padx=(0, 8))
        ttk.Button(buttons, text="Copy", style="Ghost.TButton", command=self._copy).pack(side=tk.RIGHT, padx=(0, 8))
        self.place_and_grab()

    def _copy(self) -> None:
        self.clipboard_clear()
        self.clipboard_append("\n".join(self.codes))
        self.app.toast("Recovery codes copied", "info")

    def _save(self, username: str) -> None:
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".txt",
                                            initialfile=f"recovery-codes-{username}.txt",
                                            filetypes=[("Text files", "*.txt")])
        if path:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(f"{ui.APP_NAME} recovery codes for {username}\n"
                         f"Created {datetime.datetime.now():%Y-%m-%d %H:%M}. Each code works once.\n\n")
                fh.write("\n".join(self.codes) + "\n")
            self.app.toast("Recovery codes saved", "success")


class TwoStepSetupDialog(_Dialog):
    """Scan the QR code (or type the key), then confirm one code and the password."""

    def __init__(self, app: "ui.ResourceOptimizerApp", accounts: AccountService, user: Dict[str, Any]):
        super().__init__(app, "Turn on 2-step verification")
        self.accounts, self.user = accounts, user
        self.setup = accounts.begin_two_step_setup(user["user_id"])
        self.codes: Optional[List[str]] = None
        b = self.body
        ttk.Label(b, text="Turn on 2-step verification", style="CardTitle.TLabel").grid(row=0, column=0, columnspan=2,
                                                                                       sticky="w")
        ttk.Label(b, style="CardMuted.TLabel", wraplength=520, justify=tk.LEFT, text=(
            "After your password you'll also enter a 6-digit code from an authenticator app (Google or Microsoft "
            "Authenticator, Authy, 1Password...). Someone who steals your password still can't sign in.")).grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(4, 14))
        qr_box = tk.Frame(b, bg="#FFFFFF", padx=4, pady=4)
        qr_box.grid(row=2, column=0, rowspan=8, sticky="n", padx=(0, 22))
        self.qr = QRCanvas(qr_box, self.setup["uri"], size=190)
        self.qr.pack()
        ttk.Label(b, text="1.  Scan this QR code with the app", style="Card.TLabel").grid(row=2, column=1, sticky="w")
        ttk.Label(b, text="or add an account by typing this key:", style="CardMuted.TLabel").grid(
            row=3, column=1, sticky="w", pady=(2, 2))
        key_row = ttk.Frame(b, style="CardBody.TFrame")
        key_row.grid(row=4, column=1, sticky="w")
        tk.Label(key_row, text=self.setup["formatted"], font=app.fonts["mono"], bg=app.palette["surface_alt"],
                 fg=app.palette["text"], padx=8, pady=4).pack(side=tk.LEFT)
        ttk.Button(key_row, text="Copy", style="Chip.TButton", command=self._copy_key).pack(side=tk.LEFT, padx=(6, 0))
        ttk.Label(b, text=f"Account: {user['username']}  ·  Time-based  ·  6 digits", style="CardMuted.TLabel").grid(
            row=5, column=1, sticky="w", pady=(2, 10))
        ttk.Label(b, text="2.  Enter the 6-digit code it shows", style="Card.TLabel").grid(row=6, column=1, sticky="w")
        self.code_var = tk.StringVar(master=self)
        code_entry = ttk.Entry(b, textvariable=self.code_var, width=12, font=app.fonts["h3"])
        code_entry.grid(row=7, column=1, sticky="w", pady=(4, 10))
        ttk.Label(b, text="3.  Confirm your password", style="Card.TLabel").grid(row=8, column=1, sticky="w")
        self.pw_var = tk.StringVar(master=self)
        ttk.Entry(b, textvariable=self.pw_var, show="•", width=28).grid(row=9, column=1, sticky="w", pady=(4, 0))
        self.error = ttk.Label(b, text="", style="CardDanger.TLabel", wraplength=520)
        self.error.grid(row=10, column=0, columnspan=2, sticky="w", pady=(10, 0))
        buttons = ttk.Frame(b, style="CardBody.TFrame")
        buttons.grid(row=11, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(buttons, text="Cancel", style="Ghost.TButton", command=self.destroy).pack(side=tk.RIGHT, padx=(8, 0))
        ttk.Button(buttons, text="Turn on", style="Accent.TButton", command=self.submit).pack(side=tk.RIGHT)
        self.bind("<Return>", lambda _e: self.submit())
        self.place_and_grab()
        code_entry.focus_set()

    def _copy_key(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.setup["secret"])
        self.app.toast("Key copied", "info")

    def submit(self) -> None:
        try:
            self.codes = self.accounts.enable_two_step(self.user["user_id"], self.setup["secret"],
                                                       self.code_var.get(), self.pw_var.get())
        except _USER_ERRORS as exc:
            self.error.configure(text=str(exc))
            return
        self.destroy()


class AccountSecurityDialog(_Dialog):
    """2-step verification, password, signed-in devices and recent activity for the current user."""

    def __init__(self, app: "ui.ResourceOptimizerApp", accounts: AccountService):
        super().__init__(app, "Account security")
        self.accounts = accounts
        self.user = accounts.get_user(app.current_user["user_id"]) or app.current_user
        b = self.body
        b.columnconfigure(0, weight=1)
        ttk.Label(b, text="Account security", style="CardTitle.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(b, text=f"{self.user['full_name']}  ·  {self.user['username']}  ·  {self.user['role']}",
                  style="CardMuted.TLabel").grid(row=1, column=0, sticky="w", pady=(2, 10))
        self.sections = ttk.Frame(b, style="CardBody.TFrame")
        self.sections.grid(row=2, column=0, sticky="nsew")
        buttons = ttk.Frame(b, style="CardBody.TFrame")
        buttons.grid(row=3, column=0, sticky="e", pady=(14, 0))
        ttk.Button(buttons, text="Close", style="Accent.TButton", command=self.destroy).pack(side=tk.RIGHT)
        self.render()
        self.place_and_grab()

    def _section(self, row: int, title: str, status: str = "", ok: Optional[bool] = None) -> ttk.Frame:
        frame = ttk.Frame(self.sections, style="CardBody.TFrame")
        frame.grid(row=row, column=0, sticky="ew", pady=(10, 0))
        frame.columnconfigure(0, weight=1)
        head = ttk.Frame(frame, style="CardBody.TFrame")
        head.grid(row=0, column=0, sticky="ew")
        ttk.Label(head, text=title.upper(), style="CardCaption.TLabel").pack(side=tk.LEFT)
        if status:
            p = self.app.palette
            colours = {True: (p["success_soft"], p["success"]), False: (p["warning_soft"], p["warning"]),
                       None: (p["surface_alt"], p["muted"])}[ok]
            tk.Label(head, text=status, bg=colours[0], fg=colours[1], font=self.app.fonts["small_bold"],
                     padx=8, pady=1).pack(side=tk.LEFT, padx=(8, 0))
        return frame

    def render(self) -> None:
        for child in self.sections.winfo_children():
            child.destroy()
        uid = self.user["user_id"]
        self.user = self.accounts.get_user(uid) or self.user
        on = self.user.get("totp_enabled", False)

        two = self._section(0, "2-step verification", "On" if on else "Off", True if on else False)
        text = (f"You enter a code from your authenticator app after your password. "
                f"{self.accounts.recovery_codes_left(uid)} recovery codes left." if on else
                "Add a 6-digit code from your phone to every sign-in, so a stolen password isn't enough.")
        ttk.Label(two, text=text, style="Card.TLabel", wraplength=560, justify=tk.LEFT).grid(row=1, column=0,
                                                                                         sticky="w", pady=(4, 6))
        row = ttk.Frame(two, style="CardBody.TFrame")
        row.grid(row=2, column=0, sticky="w")
        if on:
            ttk.Button(row, text="New recovery codes", style="Ghost.TButton", command=self._new_codes).pack(
                side=tk.LEFT)
            ttk.Button(row, text="Turn off", style="Ghost.TButton", command=self._turn_off).pack(side=tk.LEFT,
                                                                                               padx=(8, 0))
        else:
            ttk.Button(row, text="Turn on 2-step verification", style="Accent.TButton", command=self._turn_on).pack(
                side=tk.LEFT)

        pw = self._section(1, "Password")
        changed = sec.parse(self.user.get("password_changed_at"))
        ttk.Label(pw, text=f"Last changed {sec.ago(changed)}." if changed else "Never changed in this app.",
                  style="Card.TLabel").grid(row=1, column=0, sticky="w", pady=(4, 6))
        ttk.Button(pw, text="Change password", style="Ghost.TButton", command=self._change_password).grid(
            row=2, column=0, sticky="w")

        where = self._section(2, "Where you're signed in")
        sessions = self.accounts.security.my_sessions(uid)
        mine = (getattr(self.app, "session", None) or {}).get("session_id")
        lines = [f"{'●  ' if s['session_id'] == mine else '○  '}{s['device']}  ·  since {_short_time(s['started_at'])}"
                 f"{'  (this window)' if s['session_id'] == mine else ''}" for s in sessions] or ["No open sessions."]
        ttk.Label(where, text="\n".join(lines), style="Card.TLabel", justify=tk.LEFT).grid(row=1, column=0, sticky="w",
                                                                                          pady=(4, 6))
        if len(sessions) > 1 and getattr(self.app, "session", None):
            ttk.Button(where, text="Sign out everywhere else", style="Ghost.TButton", command=self._others).grid(
                row=2, column=0, sticky="w")

        act = self._section(3, "Recent activity on your account")
        tree = ttk.Treeview(act, columns=("When", "Event", "Device"), show="headings", height=7)
        for col, width in (("When", 150), ("Event", 190), ("Device", 230)):
            tree.heading(col, text=col, anchor=tk.W)
            tree.column(col, width=width, anchor=tk.W)
        tree.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        p = self.app.palette
        tree.tag_configure("odd", background=p["row_alt"])
        tree.tag_configure("even", background=p["surface"])
        tree.tag_configure("moderate", foreground=p["warning"])
        tree.tag_configure("high", foreground=p["danger"])
        events = self.accounts.security.my_activity(uid, 25)
        ui.fill_tree(tree, [(_short_time(e["occurred_at"]), e["label"], e["device"]) for e in events],
                     lambda i, _v: (SEVERITY_TAG.get(events[i]["severity"], ""),))
        self.activity_tree = tree
        if any(e["event_type"] in (sec.SIGN_IN_FAILED, sec.TWO_STEP_FAILED) for e in events[:10]):
            ttk.Label(act, style="CardDanger.TLabel", wraplength=560, justify=tk.LEFT,
                      text="There were failed sign-in attempts on your account recently. If that wasn't you, change "
                           "your password and turn on 2-step verification.").grid(row=2, column=0, sticky="w",
                                                                                 pady=(6, 0))

    def _ask_password(self, title: str, intro: str) -> Optional[str]:
        from .admin_gui import FormDialog

        holder: Dict[str, str] = {}

        def submit(v: Dict[str, Any]) -> None:
            holder["pw"] = v["pw"]

        dialog = FormDialog(self, title, [("pw", "Current password", "password", ())], on_submit=submit,
                            submit_text="Continue", intro=intro, palette=self.app.palette)
        dialog.wait_window()
        return holder.get("pw")

    def _turn_on(self) -> None:
        dialog = TwoStepSetupDialog(self.app, self.accounts, self.user)
        dialog.wait_window()
        if dialog.codes:
            self.app.toast("2-step verification is on", "success")
            RecoveryCodesDialog(self.app, dialog.codes, self.user["username"]).wait_window()
        self._regrab()

    def _turn_off(self) -> None:
        pw = self._ask_password("Turn off 2-step verification",
                                "Your account will be protected by your password only.")
        if pw is None:
            return self._regrab()
        try:
            self.accounts.disable_two_step(self.user["user_id"], pw)
        except _USER_ERRORS as exc:
            messagebox.showwarning("Not changed", str(exc), parent=self)
            return self._regrab()
        self.app.toast("2-step verification is off", "warning")
        self._regrab()

    def _new_codes(self) -> None:
        pw = self._ask_password("New recovery codes", "Your old recovery codes will stop working.")
        if pw is None:
            return self._regrab()
        try:
            codes = self.accounts.new_recovery_codes(self.user["user_id"], pw)
        except _USER_ERRORS as exc:
            messagebox.showwarning("Not changed", str(exc), parent=self)
            return self._regrab()
        RecoveryCodesDialog(self.app, codes, self.user["username"]).wait_window()
        self._regrab()

    def _change_password(self) -> None:
        from .admin_gui import ChangePasswordDialog

        dialog = ChangePasswordDialog(self, self.accounts, self.user)
        dialog.wait_window()
        if dialog.result is not None:
            self.app.toast("Password changed", "success")
        self._regrab()

    def _others(self) -> None:
        n = self.accounts.security.end_other_sessions(self.user["user_id"], self.app.session["token"])
        self.app.toast(f"Signed out of {n} other session{'s' * (n != 1)}", "success")
        self._regrab()

    def _regrab(self) -> None:
        if self.winfo_exists():
            self.render()
            try:
                self.grab_set()
            except tk.TclError:
                pass


# =============================================================================
# Session guard: heartbeat, idle timeout, remote sign-out
# =============================================================================

class SessionGuard:
    """Keeps a signed-in session alive and ends it when it should end.

    ``on_end(event, message)`` is called once, with the session event to
    record (e.g. :data:`sessions.TIMED_OUT`) and a note for the sign-in screen.
    """

    CHECK_MS = 5000
    WARN_SECONDS = 60

    def __init__(self, app: "ui.ResourceOptimizerApp", service: sec.SecurityService, session: Dict[str, Any],
                 on_end: Callable[[str, str], None]):
        self.app, self.service, self.session, self.on_end = app, service, session, on_end
        self.last_activity = time.monotonic()
        self.last_beat = time.monotonic()
        self.ended = False
        self.banner: Optional[tk.Frame] = None
        self.reload_policy()
        root = app.root
        for seq in ("<Any-KeyPress>", "<Any-ButtonPress>", "<Motion>", "<MouseWheel>"):
            root.bind_all(seq, self._activity, add="+")
        self._job = root.after(self.CHECK_MS, self._tick)

    def reload_policy(self) -> None:
        self.idle_seconds = self.service.policy()["idle_timeout_minutes"] * 60

    def _activity(self, _e: Any = None) -> None:
        self.last_activity = time.monotonic()
        if self.banner is not None:
            self._hide_banner()

    def _tick(self) -> None:
        if self.ended:
            return
        try:
            self.check()
        finally:
            if not self.ended:
                try:
                    self._job = self.app.root.after(self.CHECK_MS, self._tick)
                except tk.TclError:
                    pass

    def check(self, now: Optional[float] = None) -> None:
        now = time.monotonic() if now is None else now
        if now - self.last_beat >= sec.HEARTBEAT_SECONDS:
            self.last_beat = now
            self.reload_policy()
            alive, reason = self.service.heartbeat(self.session["token"])
            if not alive:
                self.end(None, f"You were signed out: {reason[0].lower() + reason[1:]}.")
                return
        if not self.idle_seconds:
            return
        idle = now - self.last_activity
        if idle >= self.idle_seconds:
            minutes = self.idle_seconds // 60
            self.end(sec.TIMED_OUT, f"You were signed out after {minutes} minute{'s' * (minutes != 1)} "
                                    "without activity.")
        elif idle >= self.idle_seconds - self.WARN_SECONDS:
            self._show_banner(int(self.idle_seconds - idle))

    def end(self, event: Optional[str], message: str) -> None:
        if self.ended:
            return
        self.ended = True
        if event:
            self.service.end_session(self.session["token"], event)
        self.on_end(event or "", message)

    def stop(self) -> None:
        self.ended = True

    # -- warning banner -----------------------------------------------------
    def _show_banner(self, seconds: int) -> None:
        p, f = self.app.palette, self.app.fonts
        text = f"Are you still there? For your security you'll be signed out in {max(seconds, 0)} seconds."
        if self.banner is None:
            self.banner = tk.Frame(self.app.root, bg=p["warning_soft"], highlightthickness=1,
                                   highlightbackground=p["warning"])
            self._banner_label = tk.Label(self.banner, text=text, bg=p["warning_soft"], fg=p["text"],
                                          font=f["body_bold"], padx=16, pady=12)
            self._banner_label.pack(side=tk.LEFT)
            ttk.Button(self.banner, text="Stay signed in", style="Accent.TButton", command=self._activity).pack(
                side=tk.LEFT, padx=(0, 12), pady=8)
            self.banner.place(relx=0.5, y=70, anchor="n")
            self.banner.lift()
        else:
            self._banner_label.configure(text=text)

    def _hide_banner(self) -> None:
        try:
            self.banner.destroy()  # type: ignore[union-attr]
        except tk.TclError:
            pass
        self.banner = None
