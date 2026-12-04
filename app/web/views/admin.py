"""Administration: users, rooms, time slots and the audit log."""

from __future__ import annotations

import secrets
from typing import Any, Dict

from flask import Blueprint, redirect, request, url_for

from ...accounts import DISPLAY_PANELS, FACILITY_TYPES, ROLES, ROOM_FIELDS, AdminPermissionError, ValidationError
from ..core import (ADMIN, NavItem, current_user, fail, int_arg, login_required, ok, register_nav, render, services,
                    t)
from .bookings import _csv

bp = Blueprint("admin", __name__, url_prefix="/admin")
ADMIN_ONLY = (ADMIN,)


def _temp_password() -> str:
    """A random password that meets the current password policy."""
    length = max(10, services().security.policy()["min_password_length"])
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789"
    return "".join(secrets.choice(alphabet) for _ in range(length)) + "!7aK"


# ------------------------------------------------------------------- users
@bp.route("/users", methods=["GET", "POST"])
@login_required(roles=ADMIN_ONLY)
def users() -> Any:
    svc = services()
    me = current_user()
    if request.method == "POST":
        form = request.form
        action = form.get("action")
        uid = int_arg("user_id", source=form)
        try:
            if action == "create":
                password = form.get("password") or _temp_password()
                user = svc.accounts.create_user(me, form.get("username", ""), form.get("full_name", ""),
                                                form.get("role", "Student"), password, must_change_password=True)
                if form.get("email"):
                    svc.notifications.set_preferences(user["user_id"], email=form["email"], email_notifications=True)
                svc.notifications.notify(user["user_id"], t("Welcome to Smart University"),
                                         t("Your account was created by {name}.", name=me["full_name"]), "/", "account")
                ok(t("Account '{u}' created. Temporary password: {p}", u=user["username"], p=password))
            elif action == "update" and uid:
                before = svc.accounts.get_user(uid)
                after = svc.accounts.update_user(me, uid, full_name=form.get("full_name"), role=form.get("role"),
                                                 is_active=bool(form.get("is_active")))
                if before and before["role"] != after["role"]:
                    svc.notifications.notify(uid, t("Your role changed"),
                                             t("You are now: {role}.", role=t(after["role"])), "/", "account")
                ok(t("Saved {name}.", name=after["full_name"]))
            elif action == "reset" and uid:
                password = _temp_password()
                svc.accounts.reset_password(me, uid, password)
                svc.notifications.notify(uid, t("Your password was reset"),
                                         t("An administrator reset your password. Ask them for the temporary one."),
                                         "/account", "account", email=True)
                ok(t("Temporary password: {p} (they must change it when they sign in).", p=password))
            elif action == "unlock" and uid:
                svc.accounts.unlock_user(me, uid)
                ok(t("Account unlocked."))
            elif action == "reset_2fa" and uid:
                svc.accounts.reset_two_step(me, uid)
                ok(t("2-step verification turned off for this account."))
            elif action == "signout" and uid:
                n = svc.accounts.sign_out_everywhere(me, uid)
                ok(t("Ended {n} sessions.", n=n))
        except (ValidationError, AdminPermissionError, ValueError) as exc:
            fail(str(exc))
        return redirect(url_for("admin.users", q=request.args.get("q", "")))
    rows = svc.accounts.list_users(me)
    q = request.args.get("q", "").strip().lower()
    role = request.args.get("role", "")
    if q:
        rows = [u for u in rows if q in (u["username"] + " " + u["full_name"]).lower()]
    if role:
        rows = [u for u in rows if u["role"] == role]
    counts = {r: sum(1 for u in svc.accounts.list_users(me) if u["role"] == r) for r in ROLES}
    return render("admin/users.html", title=t("Users"), rows=rows[:500], total=len(rows), q=q, role=role,
                  roles=ROLES, counts=counts, rules=svc.accounts.password_rules_text())


# ------------------------------------------------------------------- rooms
def _room_form(form: Any) -> Dict[str, Any]:
    return {f: form.get(f, "") for f in ROOM_FIELDS}


@bp.route("/rooms", methods=["GET", "POST"])
@login_required(roles=ADMIN_ONLY)
def rooms() -> Any:
    svc = services()
    me = current_user()
    edit = None
    if request.method == "POST":
        form = request.form
        action = form.get("action")
        fid = int_arg("facility_id", source=form)
        try:
            if action == "create":
                room = svc.accounts.create_room(me, _room_form(form))
                ok(t("Room {code} added.", code=room["room_code"]))
            elif action == "update" and fid:
                room = svc.accounts.update_room(me, fid, _room_form(form))
                ok(t("Room {code} saved.", code=room["room_code"]))
            elif action in ("open", "close") and fid:
                svc.accounts.set_room_active(me, fid, action == "open")
                ok(t("Room opened for booking.") if action == "open" else t("Room closed for booking."))
            elif action == "delete" and fid:
                svc.accounts.delete_room(me, fid)
                ok(t("Room deleted."))
        except (ValidationError, AdminPermissionError) as exc:
            fail(str(exc))
        return redirect(url_for("admin.rooms"))
    rows = svc.accounts.list_rooms(include_inactive=True)
    edit_id = int_arg("edit")
    if edit_id:
        edit = next((r for r in rows if r["facility_id"] == edit_id), None)
    return render("admin/rooms.html", title=t("Rooms"), rows=rows, edit=edit, types=FACILITY_TYPES,
                  panels=DISPLAY_PANELS)


# -------------------------------------------------------------- time slots
@bp.route("/slots", methods=["GET", "POST"])
@login_required(roles=ADMIN_ONLY)
def slots() -> Any:
    svc = services()
    me = current_user()
    if request.method == "POST":
        form = request.form
        action = form.get("action")
        sid = int_arg("slot_id", source=form)
        try:
            if action == "create":
                svc.accounts.create_time_slot(me, form.get("start", ""), form.get("end", ""))
                ok(t("Time slot added."))
            elif action == "update" and sid:
                svc.accounts.update_time_slot(me, sid, form.get("start", ""), form.get("end", ""))
                ok(t("Time slot saved."))
            elif action in ("open", "close") and sid:
                svc.accounts.set_time_slot_active(me, sid, action == "open")
                ok(t("Time slot updated."))
            elif action == "delete" and sid:
                svc.accounts.delete_time_slot(me, sid)
                ok(t("Time slot deleted."))
        except (ValidationError, AdminPermissionError) as exc:
            fail(str(exc))
        return redirect(url_for("admin.slots"))
    return render("admin/slots.html", title=t("Time slots"), rows=svc.accounts.list_time_slots(True))


# ---------------------------------------------------------------- audit log
@bp.get("/audit")
@login_required(roles=ADMIN_ONLY)
def audit() -> Any:
    svc = services()
    q = request.args.get("q", "").strip().lower()
    rows = svc.db.execute_readonly_sql(
        "SELECT a.*, COALESCE(u.username, '') AS username FROM audit_logs a "
        "LEFT JOIN users u ON u.user_id = a.user_id ORDER BY a.log_id DESC LIMIT 2000")
    if q:
        rows = [r for r in rows if q in " ".join(str(v) for v in r.values()).lower()]
    if request.args.get("format") == "csv":
        return _csv("audit_log.csv", ["log_id", "logged_at", "event_type", "username", "booking_id", "facility_id",
                                      "details"], rows)
    return render("admin/audit.html", title=t("Audit log"), rows=rows[:500], total=len(rows), q=q)


def register(app: Any) -> None:
    app.register_blueprint(bp)
    register_nav(NavItem("users", "admin.users", "Users", "users", "Administration", roles=ADMIN_ONLY, order=80))
    register_nav(NavItem("rooms", "admin.rooms", "Rooms", "door", "Administration", roles=ADMIN_ONLY, order=82))
    register_nav(NavItem("slots", "admin.slots", "Time slots", "clock", "Administration", roles=ADMIN_ONLY, order=83))
    register_nav(NavItem("audit", "admin.audit", "Audit log", "scroll", "Administration", roles=ADMIN_ONLY, order=84))
