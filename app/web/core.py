"""Shared pieces of the web app: services, navigation registry, sign-in guard, CSRF and helpers.

Adding a page from another module takes three steps::

    from flask import Blueprint
    from app.web.core import NavItem, login_required, register_nav, render, services

    bp = Blueprint("gradebook", __name__)

    @bp.get("/gradebook")
    @login_required(roles=("Faculty", "Administrator"))
    def index():
        return render("gradebook.html", title="Gradebook")

    def register(app):                       # called by create_app
        app.register_blueprint(bp)
        register_nav(NavItem("gradebook", "gradebook.index", "Gradebook", "book", section="Learning",
                             roles=("Faculty", "Administrator"), order=40))

and list the module in ``EXTRA_MODULES`` (or the ``SURO_WEB_MODULES``
environment variable, comma-separated).
"""

from __future__ import annotations

import datetime
import functools
import hmac
import re
import secrets
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from flask import abort, current_app, flash, g, redirect, render_template, request, session, url_for

from . import i18n

ADMIN = "Administrator"
FACULTY = "Faculty"
STUDENT = "Student"


# -----------------------------------------------------------------------------
# Services
# -----------------------------------------------------------------------------

class Services:
    """Every back-end service, built once per web app around one database."""

    def __init__(self, db, mailer=None):
        from ..academics import AcademicService
        from ..accounts import AccountService
        from ..advisor import AdvisorService
        from ..llm_sql import ClaudeSQL
        from ..matcher import HardwareAndMLEngine
        from ..nl2sql import NL2SQLEngine
        from ..notifications import NotificationService

        self.db = db
        self.lock = db._lock
        self.accounts = AccountService(db)
        self.security = self.accounts.security
        self.academics = AcademicService(db)
        self.academics.ensure_terms()
        self.advisor = AdvisorService(db, self.academics)
        self.ml = HardwareAndMLEngine(db)
        import os

        self.nl2sql = NL2SQLEngine(db, llm=ClaudeSQL(db, api_key=os.environ.get("ANTHROPIC_API_KEY")))
        self.notifications = NotificationService(db, mailer)


def services() -> Services:
    return current_app.extensions["suro"]


# -----------------------------------------------------------------------------
# Navigation registry
# -----------------------------------------------------------------------------

@dataclass
class NavItem:
    key: str
    endpoint: str
    label: str                       # English text; translated with i18n
    icon: str = "dot"
    section: str = "Main"
    roles: Optional[Tuple[str, ...]] = None   # None = every signed-in user
    order: int = 100
    badge: Optional[Callable[[Dict[str, Any]], Any]] = None
    mobile: bool = False             # show in the bottom bar on phones

    def visible_to(self, user: Optional[Dict[str, Any]]) -> bool:
        return bool(user) and (self.roles is None or user.get("role") in self.roles)


SECTION_ORDER = ["Main", "Campus", "Academics", "Learning", "Student services", "Administration"]


def register_nav(item: NavItem) -> None:
    nav: List[NavItem] = current_app.extensions.setdefault("suro_nav", [])
    nav[:] = [n for n in nav if n.key != item.key] + [item]


def nav_for(user: Optional[Dict[str, Any]]) -> List[Tuple[str, List[NavItem]]]:
    items = [n for n in current_app.extensions.get("suro_nav", []) if n.visible_to(user)]
    sections: Dict[str, List[NavItem]] = {}
    for n in sorted(items, key=lambda n: n.order):
        sections.setdefault(n.section, []).append(n)
    order = {s: i for i, s in enumerate(SECTION_ORDER)}
    return sorted(sections.items(), key=lambda kv: order.get(kv[0], 50))


# -----------------------------------------------------------------------------
# Sign-in guard
# -----------------------------------------------------------------------------

def current_user() -> Optional[Dict[str, Any]]:
    return getattr(g, "user", None)


def login_required(view: Optional[Callable] = None, *, roles: Optional[Sequence[str]] = None):
    """Require a signed-in user (optionally with one of ``roles``)."""
    def decorate(fn: Callable) -> Callable:
        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            user = current_user()
            if user is None:
                if request.method == "GET":
                    session["next"] = request.full_path if request.query_string else request.path
                return redirect(url_for("auth.login"))
            if user.get("must_change_password") and request.endpoint not in ("auth.change_password", "auth.logout"):
                return redirect(url_for("auth.change_password"))
            if roles and user.get("role") not in roles:
                abort(403)
            return fn(*args, **kwargs)
        wrapper.login_required = True  # type: ignore[attr-defined]
        return wrapper
    return decorate(view) if view is not None else decorate


def is_admin() -> bool:
    u = current_user()
    return bool(u and u.get("role") == ADMIN)


# -----------------------------------------------------------------------------
# CSRF
# -----------------------------------------------------------------------------

def csrf_token() -> str:
    token = session.get("csrf")
    if not token:
        token = session["csrf"] = secrets.token_urlsafe(24)
    return token


def check_csrf() -> None:
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    sent = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token", "")
    if not sent or not hmac.compare_digest(sent, session.get("csrf", "")):
        abort(400, description="Your form expired. Reload the page and try again.")


# -----------------------------------------------------------------------------
# Rendering helpers
# -----------------------------------------------------------------------------

def t(text: str, **kwargs: Any) -> str:
    return i18n.translate(text, getattr(g, "lang", "en"), **kwargs)


def render(template: str, **context: Any) -> str:
    return render_template(template, **context)


def ok(message: str) -> None:
    flash(message, "success")


def fail(message: str) -> None:
    flash(message, "error")


def back(default_endpoint: str, **values: Any):
    target = request.form.get("next") or request.args.get("next")
    if target and target.startswith("/") and not target.startswith("//"):
        return redirect(target)
    return redirect(url_for(default_endpoint, **values))


def parse_date(text: Optional[str], default: Optional[datetime.date] = None) -> datetime.date:
    try:
        return datetime.date.fromisoformat((text or "").strip())
    except ValueError:
        return default or datetime.date.today()


def int_arg(name: str, default: Optional[int] = None, source: Optional[Dict[str, Any]] = None) -> Optional[int]:
    src = source if source is not None else request.values
    try:
        return int(src.get(name, ""))
    except (TypeError, ValueError):
        return default


def device_label() -> str:
    """'Web · Chrome on Windows · 10.0.0.5' from the request."""
    ua = request.headers.get("User-Agent", "")
    browser = next((b for k, b in (("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"),
                                   ("Chrome/", "Chrome"), ("Safari/", "Safari")) if k in ua), "Browser")
    system = next((s for k, s in (("Windows", "Windows"), ("Android", "Android"), ("iPhone", "iPhone"),
                                  ("iPad", "iPad"), ("Mac OS", "macOS"), ("Linux", "Linux")) if k in ua), "")
    ip = request.headers.get("X-Forwarded-For", request.remote_addr or "").split(",")[0].strip()
    parts = ["Web", f"{browser} on {system}" if system else browser]
    if ip:
        parts.append(ip)
    return " · ".join(parts)[:120]


def initials(name: str) -> str:
    words = [w for w in re.split(r"\s+", re.sub(r"\(.*?\)", "", name or "").strip()) if w]
    return "".join(w[0] for w in words[:2]).upper() or "?"


def chunk(items: Iterable[Any], size: int) -> List[List[Any]]:
    items = list(items)
    return [items[i:i + size] for i in range(0, len(items), size)]


@dataclass
class Table:
    """Simple data table passed to the ``table`` macro."""
    columns: List[str]
    rows: List[List[Any]] = field(default_factory=list)
