"""Sign-in screen and admin management pages (Tkinter / ttk, stdlib only).

Entry points used by :mod:`app.gui`:

* ``run_sign_in(root, db, accounts, palette)`` shows first-run setup (when no
  administrator exists yet), the sign-in form and, when required, a forced
  password change, all inside ``root``. Returns the signed-in user dict, or
  ``None`` if the window was closed.
* ``add_admin_pages(app, accounts)`` adds the admin-only Rooms, Users,
  Time Slots and Security Center pages to the main window.
* ``ChangePasswordDialog`` lets a signed-in user change their own password.

Every permission check lives in :mod:`app.accounts`; the GUI only hides what
a user can't use.
"""

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import gui as ui
from . import security
from .accounts import (
    DISPLAY_PANELS, FACILITY_TYPES, ROLES, AccountService, AdminPermissionError, AuthError, ValidationError,
)
from .database import DEMO_PASSWORD, ResourceDatabase

ADMIN_ICONS = {"rooms": "⌂", "users": "☺", "slots": "◷"}  # ⌂ ☺ ◷

# A field is (key, label, kind, options); kind is "entry", "password", "combo" or "check".
Field = Tuple[str, str, str, Sequence[str]]

_USER_ERRORS = (ValidationError, AuthError, AdminPermissionError, ValueError)


def add_strength_meter(parent: tk.Misc, variable: tk.Variable, row: int) -> tk.Label:
    """A 'Strength: Good' label under a new-password field that updates as you type."""
    palette = getattr(parent.winfo_toplevel(), "_suro_palette", None) or \
        getattr(parent.winfo_toplevel().master, "_suro_palette", None) or ui.LIGHT
    colours = [palette["danger"], palette["danger"], palette["warning"], palette["success"], palette["success"]]
    label = tk.Label(parent, text="", bg=palette["surface"], fg=palette["muted"], anchor="w")
    label.grid(row=row, column=0, sticky="w", pady=(3, 0))

    def update(*_a: Any) -> None:
        score, text = security.password_strength(variable.get())
        if not label.winfo_exists():
            return
        label.configure(text=("Strength: " + "▰" * (score + 1) + "▱" * (4 - score) + "  " + text) if text else "",
                        fg=colours[score])

    variable.trace_add("write", update)
    return label


def _build_fields(parent: tk.Misc, fields: Sequence[Field], values: Dict[str, Any], start_row: int,
                  readonly: Sequence[str] = (), width: int = 34) -> Tuple[Dict[str, tk.Variable], Optional[tk.Widget]]:
    """Grid label/field rows into ``parent``; returns the variables and the first editable widget."""
    variables: Dict[str, tk.Variable] = {}
    first: Optional[tk.Widget] = None
    row = start_row
    for key, label, kind, options in fields:
        if kind == "check":
            var: tk.Variable = tk.BooleanVar(master=parent, value=bool(values.get(key, False)))
            widget: tk.Widget = ttk.Checkbutton(parent, text=label, variable=var, style="Card.TCheckbutton")
            widget.grid(row=row, column=0, sticky="w", pady=(10, 2))
            row += 1
        else:
            ttk.Label(parent, text=label.upper(), style="Field.TLabel").grid(row=row, column=0, sticky="w", pady=(8, 2))
            var = tk.StringVar(master=parent, value="" if values.get(key) is None else str(values.get(key)))
            if kind == "combo":
                widget = ttk.Combobox(parent, textvariable=var, values=list(options), state="readonly", width=width - 2)
            else:
                widget = ttk.Entry(parent, textvariable=var, width=width,
                                   show="•" if kind in ("password", "newpassword") else "")
            if key in readonly:
                widget.configure(state="disabled")
            widget.grid(row=row + 1, column=0, sticky="ew", ipady=2)
            row += 2
            if kind == "newpassword":
                add_strength_meter(parent, var, row)
                row += 1
        variables[key] = var
        if first is None and key not in readonly:
            first = widget
    return variables, first


def _rows_used(fields: Sequence[Field]) -> int:
    return sum({"check": 1, "newpassword": 3}.get(f[2], 2) for f in fields)


# =============================================================================
# Modal form dialog (used inside the main window)
# =============================================================================

class FormDialog(tk.Toplevel):
    """Modal form. ``on_submit(values)`` raising a user error shows it inline."""

    def __init__(self, parent: tk.Misc, title: str, fields: Sequence[Field], values: Optional[Dict[str, Any]] = None,
                 on_submit: Optional[Callable[[Dict[str, Any]], None]] = None, submit_text: str = "Save",
                 intro: str = "", readonly: Sequence[str] = (), palette: Optional[Dict[str, str]] = None):
        super().__init__(parent)
        top = parent.winfo_toplevel()
        palette = palette or getattr(top, "_suro_palette", ui.LIGHT)
        self._suro_palette = palette
        self.configure(bg=palette["surface"])
        self.title(title)
        self.resizable(False, False)
        if top.winfo_viewable():
            # A transient of a withdrawn window is never shown, so only attach when visible.
            self.transient(top)
        self.result: Optional[Dict[str, Any]] = None
        self._on_submit = on_submit

        body = ttk.Frame(self, style="CardBody.TFrame", padding=(26, 22, 26, 20))
        body.pack(fill=tk.BOTH, expand=True)
        body.columnconfigure(0, weight=1)
        ttk.Label(body, text=title, style="CardTitle.TLabel").grid(row=0, column=0, sticky="w")
        row = 1
        if intro:
            ttk.Label(body, text=intro, style="CardMuted.TLabel", wraplength=360, justify=tk.LEFT).grid(
                row=1, column=0, sticky="w", pady=(4, 4))
            row = 2
        self._vars, first = _build_fields(body, fields, values or {}, row, readonly)
        row += _rows_used(fields)
        self.error = ttk.Label(body, text="", style="CardDanger.TLabel", wraplength=360, justify=tk.LEFT)
        self.error.grid(row=row, column=0, sticky="w", pady=(10, 0))
        buttons = ttk.Frame(body, style="CardBody.TFrame")
        buttons.grid(row=row + 1, column=0, sticky="e", pady=(14, 0))
        ttk.Button(buttons, text="Cancel", style="Ghost.TButton", command=self.destroy).pack(side=tk.RIGHT, padx=(8, 0))
        ttk.Button(buttons, text=submit_text, style="Accent.TButton", command=self._submit).pack(side=tk.RIGHT)

        self.bind("<Return>", lambda _e: self._submit())
        self.bind("<Escape>", lambda _e: self.destroy())
        _center(self, top)
        self.grab_set()
        if first is not None:
            first.focus_set()

    def values(self) -> Dict[str, Any]:
        return {k: v.get() for k, v in self._vars.items()}

    def _submit(self) -> None:
        values = self.values()
        try:
            if self._on_submit:
                self._on_submit(values)
        except _USER_ERRORS as exc:
            self.error.configure(text=str(exc))
            return
        self.result = values
        self.destroy()


def _center(win: tk.Toplevel, top: tk.Misc) -> None:
    win.update_idletasks()
    if top.winfo_viewable():
        x = top.winfo_rootx() + (top.winfo_width() - win.winfo_reqwidth()) // 2
        y = top.winfo_rooty() + (top.winfo_height() - win.winfo_reqheight()) // 3
    else:
        x = (win.winfo_screenwidth() - win.winfo_reqwidth()) // 2
        y = (win.winfo_screenheight() - win.winfo_reqheight()) // 3
    win.geometry(f"+{max(0, x)}+{max(0, y)}")


class ChangePasswordDialog(FormDialog):
    def __init__(self, parent: tk.Misc, accounts: AccountService, user: Dict[str, Any]):
        def submit(v: Dict[str, Any]) -> None:
            if v["new"] != v["confirm"]:
                raise ValidationError("The two new passwords don't match.")
            accounts.change_password(user["user_id"], v["current"], v["new"])

        super().__init__(
            parent, "Change your password",
            [("current", "Current password", "password", ()),
             ("new", "New password", "newpassword", ()),
             ("confirm", "Confirm new password", "password", ())],
            on_submit=submit, submit_text="Change password",
            intro=accounts.password_rules_text() + " Common passwords and your own name are not allowed.",
        )


# =============================================================================
# Sign-in screen (inside the root window, before the main app is built)
# =============================================================================

class SignInScreen:
    """Centered card that switches between setup, sign-in and password-change forms."""

    def __init__(self, root: tk.Tk, db: ResourceDatabase, accounts: AccountService, palette: Dict[str, str]):
        self.root, self.db, self.accounts, self.palette = root, db, accounts, palette
        from .people import PeopleService

        self.people = PeopleService(accounts)
        self.user: Optional[Dict[str, Any]] = None
        self.done = tk.BooleanVar(master=root, value=False)
        self.fonts = ui.build_fonts(root)
        style = ttk.Style(root)
        style.theme_use("clam")
        ui.configure_styles(root, style, palette, self.fonts)
        root._suro_palette = palette  # type: ignore[attr-defined]
        root.title(f"Sign in — {ui.APP_NAME}")
        root.geometry("1000x720")
        root.minsize(560, 660)
        root.protocol("WM_DELETE_WINDOW", self._quit)

        self.outer = tk.Frame(root, bg=palette["bg"])
        self.outer.pack(fill=tk.BOTH, expand=True)
        holder = tk.Frame(self.outer, bg=palette["bg"])
        holder.place(relx=0.5, rely=0.48, anchor="center")
        brand = tk.Frame(holder, bg=palette["bg"])
        brand.pack(pady=(0, 18))
        tk.Label(brand, text="SU", font=self.fonts["brand"], width=3, pady=6, bg=palette["primary"],
                 fg=palette["on_primary"]).pack(side=tk.LEFT)
        names = tk.Frame(brand, bg=palette["bg"])
        names.pack(side=tk.LEFT, padx=(10, 0))
        tk.Label(names, text=ui.APP_NAME, font=self.fonts["h3"], bg=palette["bg"], fg=palette["text"]).pack(anchor="w")
        tk.Label(names, text=ui.APP_SUBTITLE, font=self.fonts["small"], bg=palette["bg"], fg=palette["muted"]).pack(anchor="w")
        self.card = ttk.Frame(holder, style="Card.TFrame", padding=(34, 28, 34, 26))
        self.card.pack()
        self.card.columnconfigure(0, weight=1)
        self.footer = tk.Label(holder, text="", font=self.fonts["small"], bg=palette["bg"], fg=palette["muted"],
                               wraplength=420, justify=tk.CENTER)
        self.footer.pack(pady=(14, 0))
        self._submit: Callable[[], None] = lambda: None
        root.bind("<Return>", lambda _e: self._submit())

    # -- helpers ------------------------------------------------------------
    def _form(self, title: str, subtitle: str, fields: Sequence[Field], submit_text: str,
              on_submit: Callable[[Dict[str, Any]], None], values: Optional[Dict[str, Any]] = None,
              secondary: Optional[Tuple[str, Callable[[], None]]] = None, focus_key: Optional[str] = None) -> None:
        for child in self.card.winfo_children():
            child.destroy()
        ttk.Label(self.card, text=title, style="CardTitle.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(self.card, text=subtitle, style="CardMuted.TLabel", wraplength=340, justify=tk.LEFT).grid(
            row=1, column=0, sticky="w", pady=(4, 6))
        variables, first = _build_fields(self.card, fields, values or {}, 2)
        row = 2 + _rows_used(fields)
        error = ttk.Label(self.card, text="", style="CardDanger.TLabel", wraplength=340, justify=tk.LEFT)
        error.grid(row=row, column=0, sticky="w", pady=(10, 0))

        def submit() -> None:
            try:
                on_submit({k: v.get() for k, v in variables.items()})
            except _USER_ERRORS as exc:
                if error.winfo_exists():
                    error.configure(text=str(exc))
                    for key, _label, kind, _o in fields:
                        if kind in ("password", "newpassword"):
                            variables[key].set("")

        self._submit = submit
        ttk.Button(self.card, text=submit_text, style="Accent.TButton", command=submit).grid(
            row=row + 1, column=0, sticky="ew", pady=(14, 0))
        if secondary:
            ttk.Button(self.card, text=secondary[0], style="Ghost.TButton", command=secondary[1]).grid(
                row=row + 2, column=0, sticky="ew", pady=(8, 0))
        target = first
        if focus_key:
            index = [f[0] for f in fields].index(focus_key)
            entries = [w for w in self.card.winfo_children() if isinstance(w, (ttk.Entry, ttk.Combobox))]
            if index < len(entries):
                target = entries[index]
        if target is not None:
            target.focus_set()

    # -- screens ------------------------------------------------------------
    def show_setup(self) -> None:
        def submit(v: Dict[str, Any]) -> None:
            if v["password"] != v["confirm"]:
                raise ValidationError("The two passwords don't match.")
            admin = self.accounts.create_initial_admin(v["username"], v["full_name"], v["password"])
            if v["load_demo"]:
                self.db.seed_demo_data()
            self.show_login(username=admin["username"], notice="Administrator account created. Sign in to continue.")

        self._form(
            "Welcome! Let's set things up",
            "Create the administrator account. It manages rooms, users and time slots.",
            [("full_name", "Full name", "entry", ()), ("username", "Username", "entry", ()),
             ("password", "Password", "newpassword", ()), ("confirm", "Confirm password", "password", ()),
             ("load_demo", "Add sample rooms, accounts and bookings", "check", ())],
            "Create administrator", submit, values={"load_demo": True},
        )
        self.footer.configure(text="Passwords need at least 8 characters with a letter and a number. "
                                   f"Sample accounts use the password {DEMO_PASSWORD} and must change it at first sign-in.")

    def show_login(self, username: str = "", notice: str = "") -> None:
        def submit(v: Dict[str, Any]) -> None:
            user = self.accounts.authenticate(v["username"], v["password"])
            if user.get("two_step_required"):
                self.show_two_step(user, v["password"])
            else:
                self._after_password(user, v["password"])

        signup = self.people.signup_open()
        self._form("Sign in", notice or "Use your university account to book labs and study rooms.",
                   [("username", "Username", "entry", ()), ("password", "Password", "password", ())],
                   "Sign in", submit, values={"username": username}, focus_key="password" if username else None,
                   secondary=("New here? Create an account", self.show_sign_up) if signup else None)
        self.footer.configure(text="Forgot your password? Ask an administrator to reset it."
                                   + ("" if signup else " New accounts are created by an administrator."))

    def show_sign_up(self) -> None:
        from .people_gui import show_sign_up

        show_sign_up(self, self.people)

    def _after_password(self, user: Dict[str, Any], password: str) -> None:
        if user["must_change_password"]:
            self.show_change_password(user, password)
        else:
            self._finish(user)

    def show_two_step(self, user: Dict[str, Any], password: str) -> None:
        def submit(v: Dict[str, Any]) -> None:
            try:
                done = self.accounts.verify_two_step(user["two_step_ticket"], v["code"])
            except AuthError as exc:
                if "too long" in str(exc) or "locked" in str(exc).lower():
                    self.show_login(user["username"], notice=str(exc))
                    return
                raise
            # Keep the sign-in summary for the welcome message.
            self._after_password(done, password)

        self._form("2-step verification",
                   f"Hi {user['full_name'].split(' (')[0]}, enter the 6-digit code from your authenticator app. "
                   "Lost your phone? Enter one of your recovery codes instead.",
                   [("code", "Verification code", "entry", ())], "Verify", submit,
                   secondary=("Back to sign in", lambda: self.show_login(user["username"])))
        self.footer.configure(text="Codes change every 30 seconds. If one fails, wait for the next.")

    def show_change_password(self, user: Dict[str, Any], current_password: str) -> None:
        def submit(v: Dict[str, Any]) -> None:
            if v["new"] != v["confirm"]:
                raise ValidationError("The two passwords don't match.")
            self.accounts.change_password(user["user_id"], current_password, v["new"])
            fresh = self.accounts.get_user(user["user_id"]) or {}
            fresh.update({k: user.get(k) for k in ("previous_sign_in", "previous_device", "failed_since_last",
                                                   "used_2fa")})
            self._finish(fresh)

        self._form("Choose a new password", f"Hi {user['full_name']}, please replace your "
                   f"{'expired' if user.get('password_changed_at') else 'temporary'} password before continuing. "
                   + self.accounts.password_rules_text(),
                   [("new", "New password", "newpassword", ()), ("confirm", "Confirm new password", "password", ())],
                   "Save and continue", submit, secondary=("Back to sign in", lambda: self.show_login(user["username"])))
        self.footer.configure(text="Common passwords and passwords containing your name are refused.")

    def _finish(self, user: Optional[Dict[str, Any]]) -> None:
        self.user = user
        self.done.set(True)

    def _quit(self) -> None:
        self.user = None
        self.done.set(True)

    def run(self, notice: str = "") -> Optional[Dict[str, Any]]:
        if self.accounts.needs_setup():
            self.show_setup()
        else:
            self.show_login(notice=notice)
        self.root.wait_variable(self.done)
        try:
            self.root.unbind("<Return>")
            self.outer.destroy()
        except tk.TclError:
            pass
        return self.user


def run_sign_in(root: tk.Tk, db: ResourceDatabase, accounts: AccountService,
                palette: Optional[Dict[str, str]] = None, notice: str = "") -> Optional[Dict[str, Any]]:
    return SignInScreen(root, db, accounts, palette or ui.LIGHT).run(notice)


# =============================================================================
# Admin pages
# =============================================================================

class _AdminPage(ui.Page):
    """Toolbar + themed table; subclasses define columns, rows and actions."""

    columns: Sequence[Tuple[str, int]] = ()
    stretch_col: Optional[str] = None
    key_field = ""
    disable_text, enable_text = "Disable", "Enable"

    def __init__(self, master: tk.Misc, app: "ui.ResourceOptimizerApp", accounts: AccountService):
        super().__init__(master, app)
        self.accounts = accounts
        bar = ttk.Frame(self, style="Page.TFrame")
        bar.pack(fill=tk.X, pady=(0, 12))
        self.bar = bar
        self.search_var = tk.StringVar(master=self)
        self.search_var.trace_add("write", lambda *_: self.refresh())
        ttk.Label(bar, text=ui.ICONS["search"], style="PageMuted.TLabel").pack(side=tk.LEFT, padx=(0, 6))
        ttk.Entry(bar, textvariable=self.search_var, width=22).pack(side=tk.LEFT, ipady=3)
        card = self.card()
        card.pack(fill=tk.BOTH, expand=True)
        self.tree = ui.make_tree(app, card, self.columns, height=16, stretch_col=self.stretch_col)
        self.tree.configure(selectmode="browse")
        self.tree.bind("<Double-1>", lambda _e: self.edit())
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._update_toggle())
        self._rows: List[Dict[str, Any]] = []
        self._toggle_btn: Optional[ttk.Button] = None

    def button(self, text: str, command: Callable[[], None], style: str = "Ghost.TButton") -> ttk.Button:
        btn = ttk.Button(self.bar, text=text, command=command, style=style)
        btn.pack(side=tk.RIGHT, padx=(8, 0))
        return btn

    @property
    def actor(self) -> Dict[str, Any]:
        return self.app.current_user or {}

    def show(self, rows: List[Dict[str, Any]], values: Callable[[Dict[str, Any]], Sequence[Any]]) -> None:
        needle = self.search_var.get().strip().lower()
        if needle:
            rows = [r for r in rows if needle in " ".join(str(v) for v in values(r)).lower()]
        previous = self.selected(quiet=True)
        self._rows = rows
        ui.fill_tree(self.tree, [values(r) for r in rows],
                     lambda i, _v: () if rows[i].get("is_active", True) else ("cancelled",))
        if previous is not None:
            for iid, row in zip(self.tree.get_children(), rows):
                if row[self.key_field] == previous[self.key_field]:
                    self.tree.selection_set(iid)
        self._update_toggle()

    def selected(self, quiet: bool = False) -> Optional[Dict[str, Any]]:
        sel = self.tree.selection()
        if not sel:
            if not quiet:
                messagebox.showinfo("Nothing selected", "Select a row first.", parent=self.app.root)
            return None
        index = self.tree.index(sel[0])
        return self._rows[index] if index < len(self._rows) else None

    def _update_toggle(self) -> None:
        if self._toggle_btn is not None:
            row = self.selected(quiet=True)
            active = row.get("is_active", True) if row else True
            self._toggle_btn.configure(text=self.disable_text if active else self.enable_text)

    def form(self, title: str, fields: Sequence[Field], values: Dict[str, Any],
             on_submit: Callable[[Dict[str, Any]], Any], submit_text: str = "Save", success: str = "",
             **kw: Any) -> bool:
        dialog = FormDialog(self.app.root, title, fields, values, on_submit=on_submit, submit_text=submit_text,
                            palette=self.app.palette, **kw)
        dialog.wait_window()
        if dialog.result is None:
            return False
        self.changed(success)
        return True

    def act(self, action: Callable[[], Any], success: str) -> None:
        try:
            action()
        except _USER_ERRORS as exc:
            messagebox.showwarning("Not allowed", str(exc), parent=self.app.root)
            return
        self.changed(success)

    def changed(self, message: str) -> None:
        # Reload every page so booking forms, timetable and matcher see the change.
        self.app.refresh_all()
        if message:
            self.app.toast(message, "success")

    def edit(self) -> None:  # pragma: no cover - overridden
        pass


class RoomsPage(_AdminPage):
    title = "Rooms & Labs"
    subtitle = "Add rooms, update their hardware and software, or close them for booking."
    columns = (("Code", 90), ("Name", 230), ("Type", 130), ("Building", 130), ("Seats", 60), ("GPU", 150),
               ("VRAM", 70), ("Panel", 60), ("RAM", 70), ("Status", 80))
    stretch_col = "Name"
    key_field = "facility_id"
    disable_text, enable_text = "Close for booking", "Re-open"

    FIELDS: Sequence[Field] = (
        ("room_code", "Room code", "entry", ()),
        ("facility_name", "Name", "entry", ()),
        ("facility_type", "Type", "combo", FACILITY_TYPES),
        ("building", "Building", "entry", ()),
        ("capacity", "Seats", "entry", ()),
        ("gpu_model", "GPU model", "entry", ()),
        ("gpu_vram_gb", "GPU VRAM (GB)", "entry", ()),
        ("display_panel", "Display panel", "combo", DISPLAY_PANELS),
        ("ram_gb", "RAM (GB)", "entry", ()),
        ("installed_software", "Installed software (comma separated)", "entry", ()),
    )

    def __init__(self, master: tk.Misc, app: "ui.ResourceOptimizerApp", accounts: AccountService):
        super().__init__(master, app, accounts)
        self.button("Delete", self.delete, "Danger.TButton")
        self._toggle_btn = self.button(self.disable_text, self.toggle)
        self.button("Edit", self.edit)
        self.button("+  Add room", self.add, "Accent.TButton")

    def refresh(self) -> None:
        self.show(self.accounts.list_rooms(), lambda r: (
            r["room_code"], r["facility_name"], r["facility_type"], r["building"], r["capacity"], r["gpu_model"],
            f"{r['gpu_vram_gb']} GB", r["display_panel"], f"{r['ram_gb']} GB", "Open" if r["is_active"] else "Closed"))

    def add(self) -> None:
        defaults = {"facility_type": FACILITY_TYPES[0], "display_panel": DISPLAY_PANELS[0], "capacity": 20,
                    "gpu_vram_gb": 8, "ram_gb": 16}
        self.form("Add room", self.FIELDS, defaults, lambda v: self.accounts.create_room(self.actor, v),
                  "Add room", "Room added")

    def edit(self) -> None:
        room = self.selected()
        if room:
            self.form(f"Edit {room['room_code']}", self.FIELDS, room,
                      lambda v: self.accounts.update_room(self.actor, room["facility_id"], v), success="Room updated")

    def toggle(self) -> None:
        room = self.selected()
        if room:
            opening = not room["is_active"]
            self.act(lambda: self.accounts.set_room_active(self.actor, room["facility_id"], opening),
                     f"{room['room_code']} {'re-opened' if opening else 'closed for booking'}")

    def delete(self) -> None:
        room = self.selected()
        if room and messagebox.askyesno("Delete room", f"Delete {room['room_code']} permanently?", parent=self.app.root):
            self.act(lambda: self.accounts.delete_room(self.actor, room["facility_id"]), f"{room['room_code']} deleted")


class UsersPage(_AdminPage):
    title = "Users"
    subtitle = ("Create accounts, offer promotions (they start when the person accepts), reset passwords "
                "or disable access.")
    columns = (("Username", 130), ("Full name", 220), ("Role", 150), ("Status", 120), ("University ID", 100),
               ("Email", 200), ("Last sign-in", 150), ("Password", 100), ("2-step", 60))
    stretch_col = "Full name"
    key_field = "user_id"

    def __init__(self, master: tk.Misc, app: "ui.ResourceOptimizerApp", accounts: AccountService):
        super().__init__(master, app, accounts)
        self.more_btn = self.button("Security ▾", self.more_menu)
        self.button("★ Promote", self.offer_promotion)
        self._toggle_btn = self.button(self.disable_text, self.toggle)
        self.button("Reset password", self.reset_password)
        self.button("Edit", self.edit)
        self.button("+  Add user", self.add, "Accent.TButton")

    def more_menu(self) -> None:
        user = self.selected()
        if not user:
            return
        p = self.app.palette
        menu = tk.Menu(self, tearoff=0, bg=p["surface"], fg=p["text"], activebackground=p["primary"],
                       activeforeground=p["on_primary"])
        menu.add_command(label="View sign-in activity", command=lambda: self.view_activity(user))
        menu.add_command(label="Unlock account", state="normal" if user.get("locked") else "disabled",
                         command=lambda: self.act(lambda: self.accounts.unlock_user(self.actor, user["user_id"]),
                                                  f"{user['username']} unlocked"))
        menu.add_command(label="Sign out everywhere",
                         command=lambda: self.act(lambda: self.accounts.sign_out_everywhere(self.actor, user["user_id"]),
                                                  f"{user['username']} signed out everywhere"))
        menu.add_command(label="Reset 2-step verification", state="normal" if user.get("totp_enabled") else "disabled",
                         command=lambda: self.reset_two_step(user))
        x, y = self.more_btn.winfo_rootx(), self.more_btn.winfo_rooty() + self.more_btn.winfo_height()
        try:
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()

    def view_activity(self, user: Dict[str, Any]) -> None:
        page = self.app.pages.get("security")
        if page is not None:
            self.app.show_page("security")
            page.show_user_activity(user["username"])

    def reset_two_step(self, user: Dict[str, Any]) -> None:
        if messagebox.askyesno("Reset 2-step verification",
                               f"Turn off 2-step verification for {user['full_name']}? Do this only after checking "
                               "who is asking (for example, they lost their phone).", parent=self.app.root):
            self.act(lambda: self.accounts.reset_two_step(self.actor, user["user_id"]),
                     f"2-step verification reset for {user['username']}")

    def refresh(self) -> None:
        if not self.app._is_admin():
            return  # page is hidden; listing users needs admin rights

        def pw_state(u: Dict[str, Any]) -> str:
            if not u["has_password"]:
                return "Not set"
            return "Must change" if u["must_change_password"] else "Set"

        def status(u: Dict[str, Any]) -> str:
            if u.get("signup_status") == "pending":
                return "Awaiting approval"
            if u.get("offer"):
                return "Offer: " + u["offer"]
            if not u["is_active"]:
                return "Disabled"
            return "Locked" if u.get("locked") else "Active"

        from .people import role_label

        people = self.people
        users = people.list_people(self.actor)
        offers = {o["user_id"]: o["to_role"] for o in people.list_offers(self.actor, "Pending")}
        for u in users:
            u["offer"] = offers.get(u["user_id"])
        self.show(users, lambda u: (
            u["username"], u["full_name"], role_label(u["role"]), status(u), u.get("university_id") or "",
            u.get("email") or "", u["last_login"] or "Never", pw_state(u), "On" if u.get("totp_enabled") else "Off"))

    @property
    def people(self) -> Any:
        from .people_gui import _people

        return _people(self.app)

    def offer_promotion(self) -> None:
        from .people import role_label
        from .people_gui import offer_promotion

        user = self.selected()
        if user and offer_promotion(self.app, self.people, user):
            self.changed(f"Offer sent. {user['full_name']} stays {role_label(user['role'])} until they accept.")

    def add(self) -> None:
        def submit(v: Dict[str, Any]) -> None:
            if v["password"] != v["confirm"]:
                raise ValidationError("The two passwords don't match.")
            user = self.accounts.create_user(self.actor, v["username"], v["full_name"], v["role"], v["password"],
                                             must_change_password=v["must_change"])
            if v["email"] or v["university_id"]:
                try:
                    self.people.update_profile(self.actor, user["user_id"], email=v["email"],
                                               university_id=v["university_id"])
                except _USER_ERRORS:
                    self.accounts.conn.execute("DELETE FROM users WHERE user_id = ?", (user["user_id"],))
                    raise

        self.form("Add user",
                  [("full_name", "Full name", "entry", ()), ("username", "Username", "entry", ()),
                   ("role", "Role", "combo", ROLES), ("university_id", "University ID (optional)", "entry", ()),
                   ("email", "Email (optional)", "entry", ()),
                   ("password", "Temporary password", "password", ()),
                   ("confirm", "Confirm password", "password", ()),
                   ("must_change", "Ask for a new password at first sign-in", "check", ())],
                  {"role": "Student", "must_change": True}, submit, "Create user", "User created")

    def edit(self) -> None:
        user = self.selected()
        if user:
            def submit(v: Dict[str, Any]) -> None:
                self.people.update_profile(self.actor, user["user_id"], email=v["email"],
                                           university_id=v["university_id"], department=v["department"])
                self.accounts.update_user(self.actor, user["user_id"], full_name=v["full_name"], role=v["role"])

            self.form(f"Edit {user['username']}",
                      [("username", "Username", "entry", ()), ("full_name", "Full name", "entry", ()),
                       ("role", "Role", "combo", ROLES), ("university_id", "University ID", "entry", ()),
                       ("email", "Email", "entry", ()), ("department", "Department", "entry", ())], user, submit,
                      success="User updated", readonly=("username",),
                      intro="To give someone a higher role, use Offer promotion: it starts when they accept.")

    def reset_password(self) -> None:
        user = self.selected()
        if not user:
            return

        def submit(v: Dict[str, Any]) -> None:
            if v["password"] != v["confirm"]:
                raise ValidationError("The two passwords don't match.")
            self.accounts.reset_password(self.actor, user["user_id"], v["password"])

        self.form(f"Reset password for {user['username']}",
                  [("password", "Temporary password", "password", ()), ("confirm", "Confirm password", "password", ())],
                  {}, submit, "Reset password", "Password reset",
                  intro="They will be asked to choose a new password the next time they sign in.")

    def toggle(self) -> None:
        user = self.selected()
        if user:
            enabling = not user["is_active"]
            self.act(lambda: self.accounts.update_user(self.actor, user["user_id"], is_active=enabling),
                     f"{user['username']} {'enabled' if enabling else 'disabled'}")


class TimeSlotsPage(_AdminPage):
    title = "Time Slots"
    subtitle = "The booking periods offered each day. Slots that have bookings can be closed but not changed."
    columns = (("Slot", 180), ("Start", 100), ("End", 100), ("Length", 100), ("Status", 100))
    stretch_col = "Slot"
    key_field = "slot_id"
    disable_text, enable_text = "Close slot", "Re-open"

    FIELDS: Sequence[Field] = (("start_time", "Start time (HH:MM, 24-hour)", "entry", ()),
                               ("end_time", "End time (HH:MM, 24-hour)", "entry", ()))

    def __init__(self, master: tk.Misc, app: "ui.ResourceOptimizerApp", accounts: AccountService):
        super().__init__(master, app, accounts)
        self.button("Delete", self.delete, "Danger.TButton")
        self._toggle_btn = self.button(self.disable_text, self.toggle)
        self.button("Edit", self.edit)
        self.button("+  Add slot", self.add, "Accent.TButton")

    @staticmethod
    def _length(s: Dict[str, Any]) -> str:
        sh, sm = map(int, s["start_time"].split(":"))
        eh, em = map(int, s["end_time"].split(":"))
        mins = (eh * 60 + em) - (sh * 60 + sm)
        return f"{mins // 60}h {mins % 60:02d}m" if mins % 60 else f"{mins // 60}h"

    def refresh(self) -> None:
        self.show(self.accounts.list_time_slots(), lambda s: (
            s["label"], s["start_time"], s["end_time"], self._length(s), "Open" if s["is_active"] else "Closed"))

    def add(self) -> None:
        self.form("Add time slot", self.FIELDS, {"start_time": "18:00", "end_time": "20:00"},
                  lambda v: self.accounts.create_time_slot(self.actor, v["start_time"], v["end_time"]),
                  "Add slot", "Time slot added")

    def edit(self) -> None:
        slot = self.selected()
        if slot:
            self.form(f"Edit {slot['label']}", self.FIELDS, slot,
                      lambda v: self.accounts.update_time_slot(self.actor, slot["slot_id"], v["start_time"], v["end_time"]),
                      success="Time slot updated")

    def toggle(self) -> None:
        slot = self.selected()
        if slot:
            opening = not slot["is_active"]
            self.act(lambda: self.accounts.set_time_slot_active(self.actor, slot["slot_id"], opening),
                     f"{slot['label']} {'re-opened' if opening else 'closed'}")

    def delete(self) -> None:
        slot = self.selected()
        if slot and messagebox.askyesno("Delete slot", f"Delete {slot['label']} permanently?", parent=self.app.root):
            self.act(lambda: self.accounts.delete_time_slot(self.actor, slot["slot_id"]), f"{slot['label']} deleted")


def add_admin_pages(app: "ui.ResourceOptimizerApp", accounts: AccountService) -> None:
    """Add the admin-only management pages to the main window's sidebar."""
    app.add_page("rooms", "Rooms", ADMIN_ICONS["rooms"], lambda m: RoomsPage(m, app, accounts), admin_only=True)
    app.add_page("users", "Users", ADMIN_ICONS["users"], lambda m: UsersPage(m, app, accounts), admin_only=True)
    app.add_page("slots", "Time Slots", ADMIN_ICONS["slots"], lambda m: TimeSlotsPage(m, app, accounts),
                 admin_only=True)
    from .security_gui import SECURITY_ICON, SecurityCenterPage

    app.add_page("security", "Security", SECURITY_ICON, lambda m: SecurityCenterPage(m, app, accounts),
                 admin_only=True)
    from .people_gui import ACCOUNTS_ICON, AccountRequestsPage, _people

    app.add_page("accounts", "Sign-ups & Offers", ACCOUNTS_ICON,
                 lambda m: AccountRequestsPage(m, app, _people(app)), admin_only=True)
