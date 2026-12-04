"""Web version of the Smart University app (Flask).

Runs the same services as the desktop app (accounts, bookings, courses,
study planner, AI search, campus map, Security Center) in the browser, on
phones too, in English or Arabic, on SQLite or PostgreSQL::

    pip install -e ".[web]"                       # add ,postgres for PostgreSQL
    python -m app --web                           # http://127.0.0.1:8000
    python -m app --web --db postgresql://user:pass@localhost/university --host 0.0.0.0

See README.md ("Web version") for production settings.
"""

from __future__ import annotations

import datetime
import importlib
import os
import secrets
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

from flask import Flask, g, request, session

from . import i18n
from .core import Services, check_csrf, csrf_token, current_user, initials, nav_for, t

# Built-in page modules; each has a ``register(app)`` function.
BUILTIN_MODULES = (
    "app.web.views.auth",
    "app.web.views.home",
    "app.web.views.bookings",
    "app.web.views.academics",
    "app.web.views.search",
    "app.web.views.campus",
    "app.web.views.admin",
    "app.web.views.security",
)
# Feature modules added by other parts of the project (LMS, SIS, sign-up, ...).
EXTRA_MODULES: tuple = ()


def _secret_key(db_target: str) -> str:
    key = os.environ.get("SURO_SECRET_KEY")
    if key:
        return key
    folder = Path.home() / ".smart_university_optimizer"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "web_secret.key"
        if not path.exists():
            path.write_text(secrets.token_hex(32))
            try:
                path.chmod(0o600)
            except OSError:
                pass
        return path.read_text().strip()
    except OSError:
        return secrets.token_hex(32)


def create_app(db: Any = None, db_target: Optional[str] = None, config: Optional[Dict[str, Any]] = None,
               modules: Optional[Iterable[str]] = None, mailer: Any = None) -> Flask:
    """Build the web app around ``db`` (a ResourceDatabase) or open ``db_target`` (path or URL)."""
    from ..database import ResourceDatabase, default_db_path

    if db is None:
        db_target = db_target or default_db_path()
        db = ResourceDatabase(db_target, seed_demo=False)
        from ..population import upgrade_sample_install

        upgrade_sample_install(db)
    app = Flask(__name__, static_folder="static", template_folder="templates")
    app.config.update(
        SECRET_KEY=_secret_key(str(db_target or "")),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("SURO_SECURE_COOKIES", "0") == "1",
        PERMANENT_SESSION_LIFETIME=datetime.timedelta(hours=12),
        MAX_CONTENT_LENGTH=16 * 1024 * 1024,
        SEND_FILE_MAX_AGE_DEFAULT=3600,
        APP_NAME="Smart University",
    )
    if config:
        app.config.update(config)
    svc = Services(db, mailer)
    app.extensions["suro"] = svc
    app.extensions["suro_nav"] = []

    names = list(BUILTIN_MODULES) + list(EXTRA_MODULES)
    names += [m.strip() for m in os.environ.get("SURO_WEB_MODULES", "").split(",") if m.strip()]
    names += list(modules or ())
    with app.app_context():
        for name in dict.fromkeys(names):
            importlib.import_module(name).register(app)

    @app.before_request
    def _before() -> Any:
        # One request at a time touches the shared database connection.
        svc.lock.acquire()
        g._locked = True
        g.lang = session.get("lang") or i18n.best_language(request.headers.get("Accept-Language", ""))
        g.user = None
        if request.endpoint == "static":
            return None
        check_csrf()
        from .views.auth import load_signed_in_user

        return load_signed_in_user()

    @app.teardown_request
    def _teardown(_exc: Any) -> None:
        if g.pop("_locked", False):
            svc.lock.release()

    @app.after_request
    def _headers(resp: Any) -> Any:
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; frame-ancestors 'none'; form-action 'self'")
        if request.endpoint != "static":
            resp.headers.setdefault("Cache-Control", "no-store")
        return resp

    @app.context_processor
    def _context() -> Dict[str, Any]:
        user = current_user()
        lang = getattr(g, "lang", "en")
        unread = svc.notifications.unread_count(user["user_id"]) if user else 0
        return {
            "_": lambda text, **kw: i18n.translate(text, lang, **kw),
            "lang": lang,
            "dir": "rtl" if lang == "ar" else "ltr",
            "user": user,
            "nav": nav_for(user),
            "csrf_token": csrf_token,
            "initials": initials,
            "unread_count": unread,
            "app_name": app.config["APP_NAME"],
            "today": datetime.date.today(),
            "idle_minutes": svc.security.policy()["idle_timeout_minutes"] if user else 0,
        }

    app.jinja_env.filters["t"] = lambda text: t(str(text))
    app.jinja_env.globals["role_label"] = lambda role: t(role)

    @app.errorhandler(403)
    def _forbidden(_e: Any) -> Any:
        from flask import render_template

        return render_template("error.html", code=403, message=t("You don't have access to this page.")), 403

    @app.errorhandler(404)
    def _not_found(_e: Any) -> Any:
        from flask import render_template

        return render_template("error.html", code=404, message=t("This page doesn't exist.")), 404

    @app.errorhandler(400)
    def _bad_request(e: Any) -> Any:
        from flask import render_template

        return render_template("error.html", code=400, message=t(getattr(e, "description", "") or "Bad request")), 400

    return app


def run(db_target: Optional[str] = None, host: str = "127.0.0.1", port: int = 8000, threads: int = 8,
        debug: bool = False) -> None:
    """Serve the web app (waitress when installed, otherwise Flask's development server)."""
    app = create_app(db_target=db_target)
    where = f"http://{'127.0.0.1' if host in ('0.0.0.0', '::') else host}:{port}"
    print(f"Smart University web app: {where}  (Ctrl+C to stop)")
    if debug:
        app.run(host=host, port=port, debug=True)
        return
    try:
        from waitress import serve
    except ImportError:
        print("waitress is not installed; using Flask's development server.")
        app.run(host=host, port=port, threaded=True)
        return
    serve(app, host=host, port=port, threads=threads)
