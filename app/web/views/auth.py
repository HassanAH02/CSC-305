"""Sign-in, 2-step verification, first-run setup, sign-out, password change, language and keep-alive."""

from __future__ import annotations

import time
from typing import Any, Optional

from flask import Blueprint, g, jsonify, redirect, request, session, url_for

from ... import sessions as sec
from ...accounts import AuthError, ValidationError
from ..core import current_user, device_label, fail, login_required, ok, render, services, t

bp = Blueprint("auth", __name__)

PUBLIC_ENDPOINTS = {"auth.login", "auth.two_step", "auth.setup", "auth.set_language", "auth.ping", "static",
                    "auth.logout"}


def _end_web_session(event: str, message: str = "") -> None:
    token = session.get("token")
    if token and event:
        services().security.end_session(token, event)
    lang = session.get("lang")
    session.clear()
    if lang:
        session["lang"] = lang
    if message:
        session["notice"] = message


def load_signed_in_user() -> Optional[Any]:
    """Run before every request: check the session token, idle time and account state."""
    svc = services()
    token = session.get("token")
    if not token:
        if svc.accounts.needs_setup() and request.endpoint not in ("auth.setup", "auth.set_language", "static"):
            return redirect(url_for("auth.setup"))
        return None
    alive, reason = svc.security.heartbeat(token)
    if not alive:
        _end_web_session("", t("You were signed out: {reason}.", reason=t(reason)))
        return _signed_out_response()
    idle_limit = svc.security.policy()["idle_timeout_minutes"] * 60
    last = session.get("active_at", time.time())
    if idle_limit and time.time() - last > idle_limit:
        minutes = idle_limit // 60
        _end_web_session(sec.TIMED_OUT, t("You were signed out after {n} minutes without activity.", n=minutes))
        return _signed_out_response()
    if request.endpoint != "auth.ping" or (request.get_json(silent=True) or {}).get("active"):
        session["active_at"] = time.time()
    user = svc.accounts.get_user(int(session["uid"]))
    if not user or not user.get("is_active"):
        _end_web_session(sec.SESSION_REVOKED, t("Your account was disabled."))
        return _signed_out_response()
    g.user = user
    if not session.get("lang"):
        g.lang = svc.notifications.preferences(user["user_id"])["language"] or g.lang
    return None


def _signed_out_response() -> Any:
    if request.endpoint == "auth.ping":
        return jsonify(signed_out=True, url=url_for("auth.login"))
    if request.endpoint in PUBLIC_ENDPOINTS:
        return None
    return redirect(url_for("auth.login"))


def _start(user: dict) -> Any:
    svc = services()
    nxt = session.pop("next", None)
    lang = session.get("lang")
    session.clear()
    if lang:
        session["lang"] = lang
    sess = svc.security.start_session(user, used_2fa=bool(user.get("used_2fa")), device=device_label())
    session.permanent = True
    session.update(token=sess["token"], uid=user["user_id"], active_at=time.time())
    svc.notifications.sync_security_alerts()
    if user.get("previous_sign_in"):
        failed = user.get("failed_since_last") or 0
        msg = t("Welcome back, {name}. Last sign-in: {when}.", name=user["full_name"],
                when=user["previous_sign_in"][:16])
        if failed:
            msg += " " + t("{n} failed sign-in attempts since then.", n=failed)
        session["_flashes"] = [("warning" if failed else "info", msg)]
    if user.get("must_change_password"):
        return redirect(url_for("auth.change_password"))
    if nxt and nxt.startswith("/") and not nxt.startswith("//"):
        return redirect(nxt)
    return redirect(url_for("home.dashboard"))


@bp.route("/login", methods=["GET", "POST"])
def login() -> Any:
    if current_user():
        return redirect(url_for("home.dashboard"))
    svc = services()
    error = None
    username = ""
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        try:
            user = svc.accounts.authenticate(username, request.form.get("password", ""))
        except AuthError as exc:
            error = str(exc)
        else:
            if user.get("two_step_required"):
                session["two_step_ticket"] = user["two_step_ticket"]
                session["two_step_name"] = user["full_name"]
                return redirect(url_for("auth.two_step"))
            return _start(user)
    notice = session.pop("notice", None)
    return render("auth/login.html", error=error, notice=notice, username=username, title=t("Sign in"))


@bp.route("/login/verify", methods=["GET", "POST"])
def two_step() -> Any:
    ticket = session.get("two_step_ticket")
    if not ticket:
        return redirect(url_for("auth.login"))
    error = None
    if request.method == "POST":
        try:
            user = services().accounts.verify_two_step(ticket, request.form.get("code", ""))
        except AuthError as exc:
            error = str(exc)
            if "too long" in error or "locked" in error.lower() or "disabled" in error:
                session.pop("two_step_ticket", None)
                session["notice"] = error
                return redirect(url_for("auth.login"))
        else:
            return _start(user)
    return render("auth/two_step.html", error=error, name=session.get("two_step_name", ""),
                  title=t("2-step verification"))


@bp.route("/setup", methods=["GET", "POST"])
def setup() -> Any:
    svc = services()
    if not svc.accounts.needs_setup():
        return redirect(url_for("auth.login"))
    error = None
    form = request.form
    if request.method == "POST":
        if form.get("password") != form.get("confirm"):
            error = t("The passwords don't match.")
        else:
            try:
                user = svc.accounts.create_initial_admin(form.get("username", ""), form.get("full_name", ""),
                                                         form.get("password", ""))
            except (ValidationError, AuthError, PermissionError) as exc:
                error = str(exc)
            else:
                if form.get("samples"):
                    svc.db.seed_demo_data()
                    svc.academics.ensure_terms()
                full = svc.accounts.authenticate(user["username"], form.get("password", ""))
                svc.notifications.notify(user["user_id"], t("Welcome to Smart University"),
                                         t("Your administrator account is ready."), "/", "account")
                return _start(full)
    return render("auth/setup.html", error=error, form=form, rules=svc.accounts.password_rules_text(),
                  title=t("Set up"))


@bp.post("/logout")
def logout() -> Any:
    reason = request.form.get("reason", "")
    if reason == "idle":
        minutes = services().security.policy()["idle_timeout_minutes"]
        _end_web_session(sec.TIMED_OUT, t("You were signed out after {n} minutes without activity.", n=minutes))
    else:
        _end_web_session(sec.SIGN_OUT, t("You signed out."))
    return redirect(url_for("auth.login"))


@bp.route("/account/password", methods=["GET", "POST"])
@login_required
def change_password() -> Any:
    svc = services()
    user = current_user()
    error = None
    if request.method == "POST":
        form = request.form
        if form.get("new") != form.get("confirm"):
            error = t("The new passwords don't match.")
        else:
            try:
                svc.accounts.change_password(user["user_id"], form.get("current", ""), form.get("new", ""))
            except (ValidationError, AuthError) as exc:
                error = str(exc)
            else:
                if form.get("others"):
                    svc.security.end_other_sessions(user["user_id"], session["token"])
                svc.notifications.notify(user["user_id"], t("Your password was changed"),
                                         t("If this wasn't you, contact an administrator now."),
                                         "/account", "account")
                ok(t("Password changed."))
                return redirect(url_for("home.dashboard"))
    return render("auth/change_password.html", error=error, forced=user.get("must_change_password"),
                  rules=svc.accounts.password_rules_text(), title=t("Change password"))


@bp.route("/lang/<code>", methods=["GET", "POST"])
def set_language(code: str) -> Any:
    code = code if code in ("en", "ar") else "en"
    session["lang"] = code
    user = current_user()
    if user:
        services().notifications.set_preferences(user["user_id"], language=code)
    ref = request.referrer or ""
    host = request.host_url
    return redirect(ref if ref.startswith(host) else url_for("home.dashboard"))


@bp.post("/api/ping")
def ping() -> Any:
    """Keep-alive from open pages (every minute): session state and unread notifications."""
    user = current_user()
    if not user:
        return jsonify(signed_out=True, url=url_for("auth.login"))
    svc = services()
    if user.get("role") == "Administrator":
        svc.notifications.sync_security_alerts()
    return jsonify(signed_out=False, unread=svc.notifications.unread_count(user["user_id"]),
                   idle_minutes=svc.security.policy()["idle_timeout_minutes"])


def register(app: Any) -> None:
    app.register_blueprint(bp)
