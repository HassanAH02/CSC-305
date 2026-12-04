"""Sign-up screen, promotion offers and the administrator's Accounts page.

* :func:`show_sign_up` draws the "Create your account" form on the sign-in
  screen (Student, or Faculty / Dr. waiting for approval).
* :class:`OfferDialog` lets someone accept (with their password) or decline a
  promotion an administrator offered them.
* :func:`offer_promotion` is how an administrator offers one.
* :class:`AccountRequestsPage` (admins): faculty sign-ups to approve, every
  promotion offer and the sign-up settings.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any, Callable, Dict, List, Optional

from . import gui as ui
from .accounts import ADMIN_ROLE, ROLES, AdminPermissionError, AuthError, ValidationError
from .people import (
    ROLE_LABELS, ROLE_RANK, SIGNUP_TYPES, STUDENT_ROLE, TEACHER_ROLE, TITLES, PeopleService, role_label,
)

ACCOUNTS_ICON = "✚"  # heavy Greek cross: new accounts and promotions
_ERRORS = (ValidationError, AuthError, AdminPermissionError, ValueError)


# =============================================================================
# Sign-up (on the sign-in screen)
# =============================================================================

def show_sign_up(screen: Any, people: PeopleService) -> None:
    """Replace the sign-in card of ``screen`` (an ``admin_gui.SignInScreen``) with the sign-up form."""
    from .admin_gui import add_strength_meter

    card = screen.card
    for child in card.winfo_children():
        child.destroy()
    settings = people.settings()
    types = [ROLE_LABELS[t] for t in SIGNUP_TYPES if t == STUDENT_ROLE or settings["signup_faculty"]]
    ttk.Label(card, text="Create your account", style="CardTitle.TLabel").grid(row=0, column=0, columnspan=2,
                                                                                sticky="w")
    domains = settings["signup_domains"]
    ttk.Label(card, style="CardMuted.TLabel", wraplength=520, justify=tk.LEFT, text=(
        "One account per person: your university ID and email can only be used once. "
        + (f"Use your @{' or @'.join(domains)} email. " if domains else "")
        + ("Faculty accounts are activated after an administrator approves them." if settings["signup_faculty"]
           else ""))).grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 6))
    card.columnconfigure(0, weight=1, uniform="su")
    card.columnconfigure(1, weight=1, uniform="su")
    v: Dict[str, tk.StringVar] = {k: tk.StringVar(master=card) for k in (
        "type", "full_name", "university_id", "email", "username", "password", "confirm", "title", "department")}
    v["type"].set(types[0])
    v["title"].set("Dr.")
    widgets: Dict[str, tk.Widget] = {}

    def field(key: str, label: str, row: int, col: int, kind: str = "entry", options: tuple = ()) -> None:
        box = ttk.Frame(card, style="CardBody.TFrame")
        box.grid(row=row, column=col, sticky="ew", padx=(0 if col == 0 else 8, 0 if col == 1 else 8))
        box.columnconfigure(0, weight=1)
        ttk.Label(box, text=label.upper(), style="Field.TLabel").grid(row=0, column=0, sticky="w", pady=(8, 2))
        if kind == "combo":
            w: tk.Widget = ttk.Combobox(box, textvariable=v[key], values=list(options), state="readonly", width=24)
        else:
            w = ttk.Entry(box, textvariable=v[key], width=26, show="•" if kind == "password" else "")
        w.grid(row=1, column=0, sticky="ew", ipady=2)
        if key == "password":
            add_strength_meter(box, v[key], 2)
        elif key == "confirm":  # same height as the password box with its strength meter
            ttk.Label(box, text=" ", style="CardMuted.TLabel").grid(row=2, column=0, sticky="w", pady=(3, 0))
        widgets[key] = box

    field("type", "I am a", 2, 0, "combo", tuple(types))
    field("full_name", "Full name", 2, 1)
    field("university_id", "University ID", 3, 0)
    field("email", "University email", 3, 1)
    field("title", "Title (faculty)", 4, 0, "combo", TITLES)
    field("department", "Department (faculty)", 4, 1)
    field("username", "Username", 5, 0)
    ttk.Frame(card, style="CardBody.TFrame").grid(row=5, column=1)
    field("password", "Password", 6, 0, "password")
    field("confirm", "Confirm password", 6, 1, "password")

    def on_type(*_a: Any) -> None:
        faculty = v["type"].get() == ROLE_LABELS[TEACHER_ROLE]
        for key in ("title", "department"):
            if faculty:
                widgets[key].grid()
            else:
                widgets[key].grid_remove()

    v["type"].trace_add("write", on_type)
    on_type()

    def suggest_username(*_a: Any) -> None:
        if v["username"].get():
            return
        email = v["email"].get().strip().lower()
        if "@" in email:
            local = "".join(ch for ch in email.split("@")[0] if ch.isalnum() or ch in "._-")
            if local:
                v["username"].set(("s" + local if local.isdigit() else local)[:32])

    entry = widgets["email"].winfo_children()[1]
    entry.bind("<FocusOut>", suggest_username)

    error = ttk.Label(card, text="", style="CardDanger.TLabel", wraplength=520, justify=tk.LEFT)
    error.grid(row=7, column=0, columnspan=2, sticky="w", pady=(10, 0))

    def submit() -> None:
        values = {k: var.get() for k, var in v.items()}
        try:
            if values["password"] != values["confirm"]:
                raise ValidationError("The two passwords don't match.")
            account_type = TEACHER_ROLE if values["type"] == ROLE_LABELS[TEACHER_ROLE] else STUDENT_ROLE
            user = people.sign_up(full_name=values["full_name"], username=values["username"],
                                  email=values["email"], university_id=values["university_id"],
                                  password=values["password"], account_type=account_type,
                                  title=values["title"], department=values["department"])
        except _ERRORS as exc:
            if error.winfo_exists():
                error.configure(text=str(exc))
                v["password"].set("")
                v["confirm"].set("")
            return
        if user["signup_status"] == "pending":
            screen.show_login(user["username"], notice="Thanks! Your faculty account was created and is waiting for "
                                                       "an administrator to approve it.")
        else:
            screen.show_login(user["username"], notice="Your account is ready. Sign in with your new password.")

    screen._submit = submit
    ttk.Button(card, text="Create account", style="Accent.TButton", command=submit).grid(
        row=8, column=0, columnspan=2, sticky="ew", pady=(14, 0))
    ttk.Button(card, text="I already have an account", style="Ghost.TButton",
               command=lambda: screen.show_login()).grid(row=9, column=0, columnspan=2, sticky="ew", pady=(8, 0))
    widgets["full_name"].winfo_children()[1].focus_set()
    screen.footer.configure(text="Your password is stored as a salted hash. Common passwords and passwords that "
                                 "contain your name are refused.")


# =============================================================================
# Promotion offers
# =============================================================================

class OfferDialog(tk.Toplevel):
    """Shown to the person who received an offer: accept with their password, decline, or decide later."""

    def __init__(self, app: "ui.ResourceOptimizerApp", people: PeopleService, offer: Dict[str, Any]):
        super().__init__(app.root)
        self.app, self.people, self.offer = app, people, offer
        self.result: Optional[str] = None
        p = app.palette
        self.title("Promotion offer")
        self.configure(bg=p["surface"])
        self.resizable(False, False)
        if app.root.winfo_viewable():
            self.transient(app.root)
        b = ttk.Frame(self, style="CardBody.TFrame", padding=(26, 22, 26, 20))
        b.pack(fill=tk.BOTH, expand=True)
        b.columnconfigure(0, weight=1)
        badge = tk.Label(b, text=f"  {role_label(offer['from_role'])}  →  {role_label(offer['to_role'])}  ",
                         bg=p["primary_soft"], fg=p["primary"] if p["name"] == "light" else p["text"],
                         font=app.fonts["small_bold"], pady=3)
        badge.grid(row=0, column=0, sticky="w")
        ttk.Label(b, text=f"You've been offered the {role_label(offer['to_role'])} role", style="CardTitle.TLabel",
                  wraplength=420, justify=tk.LEFT).grid(row=1, column=0, sticky="w", pady=(10, 2))
        ttk.Label(b, style="CardMuted.TLabel", wraplength=420, justify=tk.LEFT, text=(
            f"Offered by {offer['offered_by_name'] or 'an administrator'} on {offer['created_at'][:10]}. "
            f"The offer is open until {offer['expires_at'][:10]}. Nothing changes unless you accept.")).grid(
            row=2, column=0, sticky="w")
        if offer.get("message"):
            msg = tk.Label(b, text=f"“{offer['message']}”", bg=p["surface_alt"], fg=p["text"], wraplength=400,
                           justify=tk.LEFT, padx=12, pady=8, font=app.fonts["body"])
            msg.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        what = {TEACHER_ROLE: "You'll get the teaching portal: your sections, class lists, weekly schedule and "
                              "office hours.",
                ADMIN_ROLE: "You'll be able to manage rooms, users, time slots, sign-ups and the Security Center. "
                            "Turn on 2-step verification after accepting."}.get(offer["to_role"], "")
        if what:
            ttk.Label(b, text=what, style="Card.TLabel", wraplength=420, justify=tk.LEFT).grid(
                row=4, column=0, sticky="w", pady=(10, 0))
        ttk.Label(b, text="PASSWORD (TO ACCEPT)", style="Field.TLabel").grid(row=5, column=0, sticky="w", pady=(12, 2))
        self.pw = tk.StringVar(master=self)
        entry = ttk.Entry(b, textvariable=self.pw, show="•", width=34)
        entry.grid(row=6, column=0, sticky="ew", ipady=2)
        self.error = ttk.Label(b, text="", style="CardDanger.TLabel", wraplength=420, justify=tk.LEFT)
        self.error.grid(row=7, column=0, sticky="w", pady=(8, 0))
        buttons = ttk.Frame(b, style="CardBody.TFrame")
        buttons.grid(row=8, column=0, sticky="e", pady=(12, 0))
        ttk.Button(buttons, text="Later", style="Ghost.TButton", command=self.destroy).pack(side=tk.RIGHT, padx=(8, 0))
        ttk.Button(buttons, text="Decline", style="Danger.TButton", command=self.decline).pack(side=tk.RIGHT,
                                                                                            padx=(8, 0))
        ttk.Button(buttons, text="Accept", style="Accent.TButton", command=self.accept).pack(side=tk.RIGHT)
        self.bind("<Return>", lambda _e: self.accept())
        self.bind("<Escape>", lambda _e: self.destroy())
        self.update_idletasks()
        root = app.root
        if root.winfo_viewable():
            x = root.winfo_rootx() + (root.winfo_width() - self.winfo_reqwidth()) // 2
            y = root.winfo_rooty() + max(20, (root.winfo_height() - self.winfo_reqheight()) // 3)
            self.geometry(f"+{max(0, x)}+{max(0, y)}")
        try:
            self.grab_set()
        except tk.TclError:
            pass
        entry.focus_set()

    def _respond(self, accept: bool) -> None:
        try:
            user = self.people.respond_to_offer(self.app.current_user["user_id"], self.offer["offer_id"], accept,
                                                self.pw.get())
        except _ERRORS as exc:
            self.error.configure(text=str(exc))
            self.pw.set("")
            return
        self.result = "accepted" if accept else "declined"
        self.destroy()
        fresh = dict(self.app.current_user or {})
        fresh.update({k: user[k] for k in ("role", "full_name")})
        self.app.set_current_user(fresh)
        update_offer_button(self.app)
        if accept:
            self.app.toast(f"You're now {role_label(user['role'])}. New pages are in the sidebar.", "success")
        else:
            self.app.toast("Offer declined. Your role hasn't changed.", "info")

    def accept(self) -> None:
        self._respond(True)

    def decline(self) -> None:
        if messagebox.askyesno("Decline offer", f"Decline the {role_label(self.offer['to_role'])} role?",
                               parent=self):
            self._respond(False)


def _people(app: "ui.ResourceOptimizerApp") -> Optional[PeopleService]:
    if app.accounts is None:
        return None
    svc = getattr(app, "_people_service", None)
    if svc is None:
        svc = PeopleService(app.accounts)
        app._people_service = svc  # type: ignore[attr-defined]
    return svc


def open_pending_offer(app: "ui.ResourceOptimizerApp") -> None:
    people = _people(app)
    if people is None or not app.current_user:
        return
    offer = people.pending_offer(app.current_user["user_id"])
    if offer:
        OfferDialog(app, people, offer).wait_window()
    else:
        update_offer_button(app)


def update_offer_button(app: "ui.ResourceOptimizerApp") -> None:
    """Show the "Promotion offer" button in the header while an offer is open."""
    people = _people(app)
    btn = getattr(app, "offer_btn", None)
    if people is None or btn is None or not app.current_user:
        return
    offer = people.pending_offer(app.current_user["user_id"])
    if offer:
        btn.configure(text=f"★  Offer: {role_label(offer['to_role'])}")
        if not btn.winfo_manager():
            btn.pack(side=tk.RIGHT, padx=(12, 0))
    elif btn.winfo_manager():
        btn.pack_forget()


def install_offer_button(app: "ui.ResourceOptimizerApp") -> None:
    """Add the header button and, if an offer is waiting, show it once after sign-in."""
    if app.accounts is None or getattr(app, "offer_btn", None) is not None:
        return
    parent = app.sign_out_btn.master
    app.offer_btn = ttk.Button(parent, text="★  Offer", style="Accent.TButton",  # type: ignore[attr-defined]
                               command=lambda: open_pending_offer(app))
    update_offer_button(app)
    people = _people(app)
    if people and app.current_user and people.pending_offer(app.current_user["user_id"]):
        app.root.after(1400, lambda: _safe(lambda: open_pending_offer(app)))


def _safe(fn: Callable[[], None]) -> None:
    try:
        fn()
    except tk.TclError:
        pass


def offer_promotion(app: "ui.ResourceOptimizerApp", people: PeopleService,
                    user: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Administrator: offer a higher role to ``user``. Returns the offer, or None if cancelled."""
    from .admin_gui import FormDialog

    higher = [r for r in ROLES if ROLE_RANK[r] > ROLE_RANK.get(user["role"], 0)]
    if not higher:
        messagebox.showinfo("Promotion", f"{user['full_name']} already has the highest role.", parent=app.root)
        return None
    labels = [ROLE_LABELS[r] for r in higher]
    made: Dict[str, Any] = {}

    def submit(v: Dict[str, Any]) -> None:
        role = next(r for r in higher if ROLE_LABELS[r] == v["role"])
        try:
            days = int(v["days"] or 14)
        except ValueError:
            raise ValidationError("Days must be a number.")
        made.update(people.offer_role(app.current_user, user["user_id"], role, v["message"], days))

    dialog = FormDialog(app.root, "Offer a promotion",
                        [("role", "New role", "combo", labels), ("message", "Message (optional)", "entry", ()),
                         ("days", "Open for (days)", "entry", ())],
                        {"role": labels[0], "days": "14"}, on_submit=submit, submit_text="Send offer",
                        palette=app.palette,
                        intro=(f"{user['full_name']} is {role_label(user['role'])} now. The new role only starts "
                               "if they accept it with their password. They see the offer when they next use the app."))
    dialog.wait_window()
    return made or None


# =============================================================================
# Accounts page (administrators)
# =============================================================================

class AccountRequestsPage(ui.Page):
    title = "Sign-ups & Promotions"
    subtitle = "Approve faculty sign-ups, follow promotion offers and choose who can create an account."

    TABS = (("signups", "Sign-up requests"), ("offers", "Promotion offers"), ("settings", "Sign-up settings"))

    def __init__(self, master: tk.Misc, app: "ui.ResourceOptimizerApp", people: PeopleService):
        super().__init__(master, app)
        self.people = people
        self.tab = "signups"
        bar = ttk.Frame(self, style="Page.TFrame")
        bar.pack(fill=tk.X, pady=(0, 12))
        self.tab_buttons: Dict[str, ttk.Button] = {}
        for key, label in self.TABS:
            btn = ttk.Button(bar, text=label, style="Seg.TButton", command=lambda k=key: self.show_tab(k))
            btn.pack(side=tk.LEFT, padx=(0, 6))
            self.tab_buttons[key] = btn
        self.body = ttk.Frame(self, style="Page.TFrame")
        self.body.pack(fill=tk.BOTH, expand=True)
        self.body.rowconfigure(0, weight=1)
        self.body.columnconfigure(0, weight=1)
        self.frames: Dict[str, ttk.Frame] = {}
        for key, _l in self.TABS:
            f = ttk.Frame(self.body, style="Page.TFrame")
            f.grid(row=0, column=0, sticky="nsew")
            self.frames[key] = f
        self._signups: List[Dict[str, Any]] = []
        self._offers: List[Dict[str, Any]] = []
        self._build_signups(self.frames["signups"])
        self._build_offers(self.frames["offers"])
        self._build_settings(self.frames["settings"])

    @property
    def actor(self) -> Dict[str, Any]:
        return self.app.current_user or {}

    def show_tab(self, key: str) -> None:
        self.tab = key
        self.frames[key].tkraise()
        for k, b in self.tab_buttons.items():
            b.configure(style="SegActive.TButton" if k == key else "Seg.TButton")
        self.refresh()

    def refresh(self) -> None:
        if not self.app._is_admin():
            return
        try:
            n = len(self.people.pending_signups(self.actor))
            self.tab_buttons["signups"].configure(text=f"Sign-up requests ({n})" if n else "Sign-up requests")
            getattr(self, f"_refresh_{self.tab}")()
        except AdminPermissionError:
            return
        for k, b in self.tab_buttons.items():
            b.configure(style="SegActive.TButton" if k == self.tab else "Seg.TButton")

    def _act(self, fn: Callable[[], Any], success: str) -> None:
        try:
            fn()
        except _ERRORS as exc:
            messagebox.showwarning("Not allowed", str(exc), parent=self.app.root)
            return
        self.app.refresh_all()
        if success:
            self.app.toast(success)

    def _index(self, tree: ttk.Treeview) -> Optional[int]:
        sel = tree.selection()
        if not sel:
            messagebox.showinfo("Nothing selected", "Select a row first.", parent=self.app.root)
            return None
        return tree.index(sel[0])

    # -- sign-ups ------------------------------------------------------------
    def _build_signups(self, frame: ttk.Frame) -> None:
        bar = ttk.Frame(frame, style="Page.TFrame")
        bar.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(bar, text="Faculty (Dr./teacher) sign-ups wait here. Students' accounts work straight away.",
                  style="PageMuted.TLabel").pack(side=tk.LEFT)
        ttk.Button(bar, text="Reject", style="Danger.TButton", command=self.reject).pack(side=tk.RIGHT, padx=(8, 0))
        ttk.Button(bar, text="Approve", style="Accent.TButton", command=self.approve).pack(side=tk.RIGHT)
        c = self.card(frame)
        c.pack(fill=tk.BOTH, expand=True)
        self.signup_tree = ui.make_tree(self.app, c, (("Requested", 140), ("Name", 220), ("Title", 70),
                                                      ("Department", 170), ("Email", 220), ("University ID", 110),
                                                      ("Username", 120)), height=14, stretch_col="Name")
        self.signup_empty = ttk.Label(frame, text="", style="PageMuted.TLabel")
        self.signup_empty.pack(anchor=tk.W, pady=(8, 0))

    def _refresh_signups(self) -> None:
        self._signups = self.people.pending_signups(self.actor)
        ui.fill_tree(self.signup_tree, [((u["created_at"] or "")[:16], u["full_name"], u["title"], u["department"],
                                         u["email"], u["university_id"], u["username"]) for u in self._signups])
        self.signup_empty.configure(text="" if self._signups else "No sign-ups are waiting for approval.")

    def approve(self) -> None:
        i = self._index(self.signup_tree)
        if i is not None and i < len(self._signups):
            u = self._signups[i]
            self._act(lambda: self.people.approve_signup(self.actor, u["user_id"]),
                      f"{u['full_name']} can now sign in as Faculty")

    def reject(self) -> None:
        i = self._index(self.signup_tree)
        if i is not None and i < len(self._signups):
            u = self._signups[i]
            if messagebox.askyesno("Reject sign-up", f"Reject and delete the faculty sign-up of {u['full_name']} "
                                                     f"({u['email']})?", parent=self.app.root):
                self._act(lambda: self.people.reject_signup(self.actor, u["user_id"]), "Sign-up rejected")

    # -- offers --------------------------------------------------------------
    def _build_offers(self, frame: ttk.Frame) -> None:
        bar = ttk.Frame(frame, style="Page.TFrame")
        bar.pack(fill=tk.X, pady=(0, 10))
        self.offer_filter = tk.StringVar(master=self, value="All")
        combo = ttk.Combobox(bar, textvariable=self.offer_filter, values=["All", "Pending", "Accepted", "Declined",
                                                                         "Withdrawn", "Expired"],
                             state="readonly", width=14)
        combo.pack(side=tk.LEFT)
        combo.bind("<<ComboboxSelected>>", lambda _e: self._refresh_offers())
        self.app.register_combo(combo)
        ttk.Label(bar, text="   New offers: Users page > select someone > Offer promotion.",
                  style="PageMuted.TLabel").pack(side=tk.LEFT)
        ttk.Button(bar, text="Withdraw offer", style="Danger.TButton", command=self.withdraw).pack(side=tk.RIGHT)
        c = self.card(frame)
        c.pack(fill=tk.BOTH, expand=True)
        self.offer_tree = ui.make_tree(self.app, c, (("Offered", 140), ("Person", 220), ("From", 110), ("To", 150),
                                                     ("Status", 90), ("By", 160), ("Answered", 140),
                                                     ("Message", 260)), height=14, stretch_col="Message")

    def _refresh_offers(self) -> None:
        status = self.offer_filter.get()
        self._offers = self.people.list_offers(self.actor, None if status == "All" else status)
        tags = {"Pending": ("moderate",), "Accepted": ("optimal",), "Declined": ("high",),
                "Withdrawn": ("cancelled",), "Expired": ("cancelled",)}
        ui.fill_tree(self.offer_tree, [(o["created_at"][:16], f"{o['full_name']} ({o['username']})",
                                        role_label(o["from_role"]), role_label(o["to_role"]), o["status"],
                                        o["offered_by_name"], (o["responded_at"] or "")[:16], o["message"])
                                       for o in self._offers],
                     lambda i, _v: tags.get(self._offers[i]["status"], ()))

    def withdraw(self) -> None:
        i = self._index(self.offer_tree)
        if i is not None and i < len(self._offers):
            o = self._offers[i]
            self._act(lambda: self.people.withdraw_offer(self.actor, o["offer_id"]), "Offer withdrawn")

    # -- settings ------------------------------------------------------------
    def _build_settings(self, frame: ttk.Frame) -> None:
        c = self.card(frame, padding=(24, 20))
        c.pack(anchor=tk.NW, fill=tk.X)
        ttk.Label(c, text="Who can create an account", style="CardTitle.TLabel").grid(row=0, column=0, sticky="w")
        self.set_enabled = tk.BooleanVar(master=self)
        self.set_faculty = tk.BooleanVar(master=self)
        self.set_domains = tk.StringVar(master=self)
        ttk.Checkbutton(c, text="Let people create their own Student account on the sign-in screen",
                        variable=self.set_enabled, style="Card.TCheckbutton").grid(row=1, column=0, sticky="w",
                                                                                   pady=(12, 2))
        ttk.Checkbutton(c, text="Let faculty (Dr./teachers) sign up too; they wait for your approval",
                        variable=self.set_faculty, style="Card.TCheckbutton").grid(row=2, column=0, sticky="w",
                                                                                   pady=(2, 2))
        ttk.Label(c, text="ALLOWED EMAIL DOMAINS (COMMA SEPARATED, EMPTY = ANY)", style="Field.TLabel").grid(
            row=3, column=0, sticky="w", pady=(14, 2))
        ttk.Entry(c, textvariable=self.set_domains, width=48).grid(row=4, column=0, sticky="w", ipady=2)
        ttk.Label(c, style="CardMuted.TLabel", wraplength=640, justify=tk.LEFT, text=(
            "One account per person is always enforced: each university ID and each email address can belong to "
            "only one account. Promotions (Student to Faculty or Administrator) are always offered and only start "
            "when the person accepts.")).grid(row=5, column=0, sticky="w", pady=(12, 0))
        ttk.Button(c, text="Save settings", style="Accent.TButton", command=self.save_settings).grid(
            row=6, column=0, sticky="w", pady=(16, 0))

    def _refresh_settings(self) -> None:
        s = self.people.settings()
        self.set_enabled.set(s["signup_enabled"])
        self.set_faculty.set(s["signup_faculty"])
        self.set_domains.set(", ".join(s["signup_domains"]))

    def save_settings(self) -> None:
        self._act(lambda: self.people.update_settings(self.actor, self.set_enabled.get(), self.set_faculty.get(),
                                                      self.set_domains.get()), "Sign-up settings saved")
