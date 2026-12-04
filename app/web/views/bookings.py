"""Room booking: find a room, book, cancel, the room-by-slot timetable and CSV export."""

from __future__ import annotations

import csv
import datetime
import io
from typing import Any, Dict, List

from flask import Blueprint, Response, request, url_for

from ...accounts import DISPLAY_PANELS, FACILITY_TYPES
from ..core import (ADMIN, NavItem, back, current_user, fail, int_arg, is_admin, login_required, ok, parse_date,
                    register_nav, render, services, t)
from .home import my_bookings

bp = Blueprint("bookings", __name__, url_prefix="/bookings")


def _rooms(active_only: bool = True) -> List[Dict[str, Any]]:
    return services().accounts.list_rooms(include_inactive=not active_only)


@bp.get("/")
@login_required
def index() -> Any:
    svc = services()
    user = current_user()
    day = parse_date(request.args.get("date"))
    filters = {
        "vram": int_arg("vram", 0) or 0,
        "panel": request.args.get("panel", "Any"),
        "capacity": int_arg("capacity", 1) or 1,
        "software": request.args.get("software", "").strip(),
        "type": request.args.get("type", ""),
    }
    searched = any(k in request.args for k in ("vram", "panel", "capacity", "software", "type"))
    matches = svc.ml.match_hardware(filters["vram"], filters["panel"], filters["capacity"], filters["software"])
    if filters["type"]:
        matches = [m for m in matches if m["facility_type"] == filters["type"]]
    slots = svc.db.get_time_slots()
    taken = {(r["facility_id"], r["time_slot"]) for r in svc.db.execute_readonly_sql(
        "SELECT facility_id, time_slot FROM bookings WHERE status = 'Confirmed' AND booking_date = ?",
        [day.isoformat()])}
    classes = svc.academics.classes_on(day)
    for m in matches:
        m["free_slots"] = [s for s in slots if (m["facility_id"], s) not in taken and (m["facility_id"], s) not in classes]
    return render("bookings/index.html", title=t("Book a room"), day=day, slots=slots, matches=matches,
                  filters=filters, searched=searched, panels=DISPLAY_PANELS, types=FACILITY_TYPES,
                  rooms=_rooms(), mine=my_bookings(user["user_id"], limit=20),
                  preselect_room=int_arg("room"), preselect_slot=request.args.get("slot", ""))


@bp.post("/new")
@login_required
def create() -> Any:
    svc = services()
    user = current_user()
    form = request.form
    facility_id = int_arg("facility_id", source=form)
    day = parse_date(form.get("date"))
    slot = form.get("slot", "")
    if facility_id is None or not slot:
        fail(t("Choose a room and a time slot."))
        return back("bookings.index")
    if day < datetime.date.today():
        fail(t("You can't book a date in the past."))
        return back("bookings.index")
    owner = user
    if is_admin() and form.get("for_user"):
        target = svc.accounts.get_user(int(form["for_user"])) if form["for_user"].isdigit() else None
        if target:
            owner = target
    success, message = svc.db.create_booking(facility_id, owner["user_id"], day.isoformat(), slot,
                                             form.get("purpose", "").strip()[:200])
    if success:
        ok(message)
        room = next((r for r in _rooms(False) if r["facility_id"] == facility_id), {})
        svc.notifications.notify(owner["user_id"], t("Booking confirmed"),
                                 f"{room.get('room_code', '')} · {day.isoformat()} · {slot}", "/bookings", "booking")
    else:
        fail(message)
    return back("bookings.index", date=day.isoformat())


@bp.post("/<int:booking_id>/cancel")
@login_required
def cancel(booking_id: int) -> Any:
    svc = services()
    user = current_user()
    row = svc.db.execute_readonly_sql(
        "SELECT b.*, f.room_code FROM bookings b JOIN facilities f ON f.facility_id = b.facility_id "
        "WHERE b.booking_id = ?", [booking_id])
    success, message = svc.db.cancel_booking(booking_id, user["user_id"], user["role"])
    if success:
        ok(message)
        if row and row[0]["user_id"] != user["user_id"]:
            b = row[0]
            svc.notifications.notify(b["user_id"], t("Your booking was cancelled"),
                                     t("{room} on {date} ({slot}) was cancelled by {name}.", room=b["room_code"],
                                       date=b["booking_date"], slot=b["time_slot"], name=user["full_name"]),
                                     "/bookings", "booking")
    else:
        fail(message)
    return back("bookings.index")


@bp.get("/timetable")
@login_required
def timetable() -> Any:
    svc = services()
    day = parse_date(request.args.get("date"))
    rooms = _rooms()
    kind = request.args.get("type", "")
    if kind:
        rooms = [r for r in rooms if r["facility_type"] == kind]
    slots = svc.db.get_time_slots()
    bookings = {(r["facility_id"], r["time_slot"]): r for r in svc.db.execute_readonly_sql(
        "SELECT b.booking_id, b.facility_id, b.time_slot, b.purpose, b.user_id, u.full_name FROM bookings b "
        "JOIN users u ON u.user_id = b.user_id WHERE b.status = 'Confirmed' AND b.booking_date = ?",
        [day.isoformat()])}
    classes = svc.academics.classes_on(day)
    free = sum(1 for r in rooms for s in slots
               if (r["facility_id"], s) not in bookings and (r["facility_id"], s) not in classes)
    return render("bookings/timetable.html", title=t("Timetable"), day=day, rooms=rooms, slots=slots,
                  bookings=bookings, classes=classes, free=free, types=FACILITY_TYPES, kind=kind,
                  prev_day=day - datetime.timedelta(days=1), next_day=day + datetime.timedelta(days=1))


@bp.get("/all")
@login_required(roles=(ADMIN,))
def all_bookings() -> Any:
    svc = services()
    day = request.args.get("date", "")
    status = request.args.get("status", "Confirmed")
    sql = ("SELECT b.*, f.room_code, u.full_name, u.username, u.role FROM bookings b "
           "JOIN facilities f ON f.facility_id = b.facility_id JOIN users u ON u.user_id = b.user_id WHERE 1 = 1")
    params: List[Any] = []
    if day:
        sql += " AND b.booking_date = ?"
        params.append(parse_date(day).isoformat())
    if status in ("Confirmed", "Cancelled"):
        sql += " AND b.status = ?"
        params.append(status)
    rows = svc.db.execute_readonly_sql(sql + " ORDER BY b.booking_date DESC, b.time_slot LIMIT 1000", params)
    if request.args.get("format") == "csv":
        return _csv("bookings.csv", ["booking_id", "booking_date", "time_slot", "room_code", "full_name",
                                     "username", "role", "purpose", "status"], rows)
    return render("bookings/all.html", title=t("All bookings"), rows=rows, day=day, status=status,
                  users=[u for u in services().accounts.list_users(current_user()) if u["is_active"]],
                  rooms=_rooms(), slots=svc.db.get_time_slots())


@bp.get("/mine.csv")
@login_required
def export_mine() -> Any:
    rows = my_bookings(current_user()["user_id"], upcoming=False, limit=5000)
    return _csv("my_bookings.csv", ["booking_id", "booking_date", "time_slot", "room_code", "facility_name",
                                    "purpose", "status"], rows)


def _csv(name: str, columns: List[str], rows: List[Dict[str, Any]]) -> Response:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(columns)
    for r in rows:
        w.writerow([r.get(c, "") for c in columns])
    return Response("﻿" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={name}"})


def register(app: Any) -> None:
    app.register_blueprint(bp)
    register_nav(NavItem("book", "bookings.index", "Book a room", "calendar-plus", "Campus", order=10, mobile=True))
    register_nav(NavItem("timetable", "bookings.timetable", "Timetable", "grid", "Campus", order=11, mobile=True))
    register_nav(NavItem("all_bookings", "bookings.all_bookings", "All bookings", "list", "Administration",
                         roles=(ADMIN,), order=81))
