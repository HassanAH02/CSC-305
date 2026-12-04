"""Security Center for administrators: overview, signed-in sessions, history, events, alerts and policy."""

from __future__ import annotations

from typing import Any

from flask import Blueprint, redirect, request, session, url_for

from ... import sessions as sec
from ...accounts import ValidationError
from ..core import ADMIN, NavItem, current_user, fail, int_arg, login_required, ok, register_nav, render, services, t
from .bookings import _csv

bp = Blueprint("security", __name__, url_prefix="/security")
ADMIN_ONLY = (ADMIN,)


def _open_alerts(_user: Any) -> int:
    return services().db.execute_readonly_sql(
        "SELECT COUNT(*) AS n FROM security_alerts WHERE status = 'Open'")[0]["n"]


@bp.get("/")
@login_required(roles=ADMIN_ONLY)
def overview() -> Any:
    svc = services()
    me = current_user()
    ov = svc.security.overview(me, days=14)
    peak = max([max(ok_, bad) for _d, ok_, bad in ov["daily"]] + [1])
    hour_peak = max(ov["by_hour"] + [1])
    return render("security/overview.html", title=t("Security Center"), ov=ov, peak=peak, hour_peak=hour_peak,
                  alerts=svc.security.alerts(me, "Open", 6), tab="overview")


@bp.route("/sessions", methods=["GET", "POST"])
@login_required(roles=ADMIN_ONLY)
def active() -> Any:
    svc = services()
    me = current_user()
    if request.method == "POST":
        try:
            sid = int_arg("session_id", source=request.form)
            name = svc.security.revoke_session(me, sid)
            ok(t("Signed out {name}.", name=name))
        except ValidationError as exc:
            fail(str(exc))
        return redirect(url_for("security.active"))
    rows = svc.security.active_sessions(me)
    mine = svc.db.execute_readonly_sql("SELECT session_id FROM login_sessions WHERE token = ?", [session["token"]])
    return render("security/sessions.html", title=t("Signed in now"), rows=rows, tab="sessions",
                  my_session=mine[0]["session_id"] if mine else None)


@bp.get("/history")
@login_required(roles=ADMIN_ONLY)
def history() -> Any:
    svc = services()
    days = int_arg("days", 30)
    q = request.args.get("q", "")
    rows = svc.security.session_history(current_user(), days=days or None, search=q, limit=3000)
    if request.args.get("format") == "csv":
        return _csv("sign_in_history.csv", ["session_id", "username", "full_name", "role", "started_at", "ended_at",
                                            "duration", "end_reason", "device", "used_2fa"], rows)
    return render("security/history.html", title=t("Sign-in history"), rows=rows[:500], total=len(rows), days=days,
                  q=q, tab="history")


@bp.get("/events")
@login_required(roles=ADMIN_ONLY)
def events() -> Any:
    svc = services()
    days = int_arg("days", 7)
    q = request.args.get("q", "")
    kind = request.args.get("type", "")
    rows = svc.security.events(current_user(), days=days or None, event_types=[kind] if kind else None, search=q)
    if request.args.get("format") == "csv":
        return _csv("security_events.csv", ["event_id", "occurred_at", "label", "severity", "username", "full_name",
                                            "device", "details"], rows)
    return render("security/events.html", title=t("Security events"), rows=rows[:500], total=len(rows), days=days,
                  q=q, kind=kind, labels=sec.EVENT_LABELS, tab="events")


@bp.route("/alerts", methods=["GET", "POST"])
@login_required(roles=ADMIN_ONLY)
def alerts() -> Any:
    svc = services()
    me = current_user()
    if request.method == "POST":
        ids = [int(i) for i in request.form.getlist("alert_id") if i.isdigit()]
        n = svc.security.acknowledge_alerts(me, ids if request.form.get("action") != "all" else None)
        ok(t("{n} alerts marked as reviewed.", n=n))
        return redirect(url_for("security.alerts"))
    status = request.args.get("status", "Open")
    rows = svc.security.alerts(me, status if status in ("Open", "Acknowledged") else None)
    return render("security/alerts.html", title=t("Alerts"), rows=rows, status=status, tab="alerts")


@bp.route("/policy", methods=["GET", "POST"])
@login_required(roles=ADMIN_ONLY)
def policy() -> Any:
    svc = services()
    if request.method == "POST":
        values = {k: request.form.get(k, "") for k in sec.POLICY_FIELDS}
        for k in sec.BOOLEAN_POLICY:
            values[k] = "1" if request.form.get(k) else "0"
        try:
            svc.security.update_policy(current_user(), values)
            ok(t("Security policy saved."))
        except ValidationError as exc:
            fail(str(exc))
        return redirect(url_for("security.policy"))
    return render("security/policy.html", title=t("Security policy"), policy=svc.security.policy(),
                  fields=sec.POLICY_FIELDS, booleans=sec.BOOLEAN_POLICY, tab="policy")


def register(app: Any) -> None:
    app.register_blueprint(bp)
    register_nav(NavItem("security", "security.overview", "Security Center", "shield", "Administration",
                         roles=ADMIN_ONLY, order=85, badge=_open_alerts))
