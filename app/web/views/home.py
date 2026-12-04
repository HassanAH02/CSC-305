"""Dashboard, notifications and the signed-in user's account page."""

from __future__ import annotations

import datetime
from typing import Any, Dict, List

from flask import Blueprint, redirect, request, session, url_for

from ...academics import DAY_NAMES, describe_day
from ...accounts import AuthError, ValidationError
from ...qrcode import qr_matrix
from ..core import (ADMIN, FACULTY, STUDENT, NavItem, current_user, fail, login_required, ok, register_nav, render,
                    services, t)

bp = Blueprint("home", __name__)


def my_classes_on(user: Dict[str, Any], day: datetime.date) -> List[Dict[str, Any]]:
    """Class meetings on ``day`` for a student (registered) or teacher (instructor)."""
    svc = services()
    term = svc.academics.term_for_date(day)
    if not term:
        return []
    db = svc.db
    base = ("SELECT c.course_code, c.section, c.title, c.instructor, m.time_slot, f.room_code, f.facility_id "
            "FROM course_meetings m JOIN courses c ON c.course_id = m.course_id "
            "JOIN facilities f ON f.facility_id = m.facility_id ")
    if user["role"] == STUDENT:
        sql = base + ("JOIN registrations r ON r.course_id = c.course_id "
                      "WHERE r.user_id = ? AND m.term_id = ? AND m.weekday = ?")
        params: List[Any] = [user["user_id"], term["term_id"], day.weekday()]
    else:
        sql = base + "WHERE c.instructor = ? AND m.term_id = ? AND m.weekday = ?"
        params = [user["full_name"], term["term_id"], day.weekday()]
    return db.execute_readonly_sql(sql + " ORDER BY m.time_slot, c.course_code", params)


def my_bookings(user_id: int, upcoming: bool = True, limit: int = 50) -> List[Dict[str, Any]]:
    sql = ("SELECT b.*, f.room_code, f.facility_name, f.building FROM bookings b "
           "JOIN facilities f ON f.facility_id = b.facility_id WHERE b.user_id = ?")
    params: List[Any] = [user_id]
    if upcoming:
        sql += " AND b.status = 'Confirmed' AND b.booking_date >= ?"
        params.append(datetime.date.today().isoformat())
        sql += " ORDER BY b.booking_date, b.time_slot"
    else:
        sql += " ORDER BY b.booking_date DESC, b.time_slot DESC"
    return services().db.execute_readonly_sql(sql + " LIMIT ?", params + [limit])


@bp.get("/")
@login_required
def dashboard() -> Any:
    svc = services()
    user = current_user()
    today = datetime.date.today()
    term = svc.academics.term_for_date(today)
    q = svc.db.execute_readonly_sql
    stats: Dict[str, Any] = {
        "rooms": q("SELECT COUNT(*) AS n FROM facilities WHERE is_active = 1")[0]["n"],
        "bookings_today": q("SELECT COUNT(*) AS n FROM bookings WHERE status = 'Confirmed' AND booking_date = ?",
                            [today.isoformat()])[0]["n"],
    }
    upcoming = my_bookings(user["user_id"], limit=6)
    classes = my_classes_on(user, today)
    if user["role"] == STUDENT:
        stats["registered"] = len(svc.advisor.registrations(user, term["term_id"])) if term else 0
        stats["credits"] = svc.advisor.passed_credits(user)
        stats["program"] = svc.advisor.program(user).name
    elif user["role"] == FACULTY:
        stats["sections"] = q("SELECT COUNT(*) AS n FROM courses WHERE instructor = ? AND term_id = ?",
                              [user["full_name"], term["term_id"] if term else -1])[0]["n"]
        stats["students"] = q("SELECT COALESCE(SUM(enrolled), 0) AS n FROM courses WHERE instructor = ? AND term_id = ?",
                              [user["full_name"], term["term_id"] if term else -1])[0]["n"]
    if user["role"] == ADMIN:
        ov = svc.security.overview(user, days=7)
        stats.update(active_users=ov["active_users"], open_alerts=ov["open_alerts"],
                     failed_24h=ov["failed_24h"], users=ov["accounts"])
    forecast = svc.ml.forecast_peak_utilization(today.isoformat())
    return render("home/dashboard.html", title=t("Dashboard"), stats=stats, upcoming=upcoming, classes=classes,
                  term_note=describe_day(term, today), forecast=forecast, day_name=DAY_NAMES[today.weekday()],
                  notifications=svc.notifications.list(user["user_id"], limit=5))


@bp.get("/notifications")
@login_required
def notifications() -> Any:
    svc = services()
    user = current_user()
    items = svc.notifications.list(user["user_id"], limit=200)
    return render("home/notifications.html", title=t("Notifications"), items=items)


@bp.post("/notifications/read")
@login_required
def mark_read() -> Any:
    svc = services()
    user = current_user()
    nid = request.form.get("id")
    svc.notifications.mark_read(user["user_id"], [int(nid)] if nid and nid.isdigit() else None)
    go = request.form.get("go", "")
    if go.startswith("/") and not go.startswith("//"):
        return redirect(go)
    return redirect(url_for("home.notifications"))


def _qr_svg(text: str, scale: int = 5) -> str:
    m = qr_matrix(text)
    n = len(m) + 8
    cells = "".join(f'<rect x="{x + 4}" y="{y + 4}" width="1" height="1"/>'
                    for y, row in enumerate(m) for x, dark in enumerate(row) if dark)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" width="{n * scale}" height="{n * scale}" '
            f'shape-rendering="crispEdges" role="img" aria-label="QR code"><rect width="{n}" height="{n}" fill="#fff"/>'
            f'<g fill="#000">{cells}</g></svg>')


@bp.route("/account", methods=["GET", "POST"])
@login_required
def account() -> Any:
    svc = services()
    user = current_user()
    if request.method == "POST":
        action = request.form.get("action")
        try:
            if action == "prefs":
                svc.notifications.set_preferences(user["user_id"], email=request.form.get("email", ""),
                                                  email_notifications=bool(request.form.get("email_notifications")),
                                                  language=request.form.get("language", "en"))
                session["lang"] = request.form.get("language", "en")
                ok(t("Settings saved."))
            elif action == "test_email":
                svc.notifications.notify(user["user_id"], t("Test notification"),
                                         t("Notifications reach you here."), "/notifications", "system")
                ok(t("Test notification sent."))
            elif action == "end_others":
                n = svc.security.end_other_sessions(user["user_id"], session["token"])
                ok(t("Signed out of {n} other sessions.", n=n))
            elif action == "disable_2fa":
                svc.accounts.disable_two_step(user["user_id"], request.form.get("password", ""))
                ok(t("2-step verification is off."))
            elif action == "new_codes":
                session["recovery_codes"] = svc.accounts.new_recovery_codes(user["user_id"],
                                                                            request.form.get("password", ""))
                return redirect(url_for("home.recovery_codes"))
        except (ValueError, ValidationError, AuthError) as exc:
            fail(str(exc))
        return redirect(url_for("home.account"))
    prefs = svc.notifications.preferences(user["user_id"])
    return render("home/account.html", title=t("My account"), prefs=prefs,
                  sessions=svc.security.my_sessions(user["user_id"]),
                  activity=svc.security.my_activity(user["user_id"], 15),
                  codes_left=svc.accounts.recovery_codes_left(user["user_id"]),
                  mail_ready=svc.notifications.mailer.configured, token=session.get("token"))


@bp.route("/account/two-step", methods=["GET", "POST"])
@login_required
def two_step_setup() -> Any:
    svc = services()
    user = current_user()
    if request.method == "GET" or "two_step_secret" not in session:
        setup = svc.accounts.begin_two_step_setup(user["user_id"])
        session["two_step_secret"] = setup["secret"]
    else:
        try:
            codes = svc.accounts.enable_two_step(user["user_id"], session["two_step_secret"],
                                                 request.form.get("code", ""), request.form.get("password", ""))
        except (ValidationError, AuthError) as exc:
            fail(str(exc))
        else:
            session.pop("two_step_secret", None)
            session["recovery_codes"] = codes
            svc.notifications.notify(user["user_id"], t("2-step verification is on"),
                                     t("Your account now asks for a code from your authenticator app."),
                                     "/account", "security")
            return redirect(url_for("home.recovery_codes"))
    from ...security import format_secret, provisioning_uri

    secret = session["two_step_secret"]
    uri = provisioning_uri(secret, user["username"])
    return render("home/two_step_setup.html", title=t("Turn on 2-step verification"), qr=_qr_svg(uri),
                  secret=format_secret(secret))


@bp.get("/account/recovery-codes")
@login_required
def recovery_codes() -> Any:
    codes = session.pop("recovery_codes", None)
    if not codes:
        return redirect(url_for("home.account"))
    return render("home/recovery_codes.html", title=t("Recovery codes"), codes=codes)


def register(app: Any) -> None:
    app.register_blueprint(bp)
    register_nav(NavItem("dashboard", "home.dashboard", "Dashboard", "home", "Main", order=1, mobile=True))
