"""Courses (term catalogue and room usage) and the AI study planner."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from flask import Blueprint, redirect, request, session, url_for

from ...academics import DAY_NAMES, TEACHING_DAYS
from ...advisor import DEFAULT_MAX_CREDITS, MAX_CREDITS, MIN_CREDITS, PROGRAMS, SEMESTER_NAMES, AdvisorError
from ..core import (ADMIN, FACULTY, STUDENT, NavItem, current_user, fail, int_arg, login_required, ok, register_nav,
                    render, services, t)

bp = Blueprint("academics", __name__)


def _term(term_id: Optional[int]) -> Optional[Dict[str, Any]]:
    svc = services()
    terms = svc.academics.academic_year_terms()
    term = svc.academics.get_term(term_id) if term_id else None
    return term or svc.academics.default_term() or (terms[0] if terms else None)


@bp.get("/courses")
@login_required
def courses() -> Any:
    svc = services()
    user = current_user()
    term = _term(int_arg("term"))
    terms = svc.academics.list_terms()
    rows = svc.academics.list_courses(term["term_id"]) if term else []
    mine = request.args.get("mine") == "1"
    if mine and user["role"] == FACULTY:
        rows = [r for r in rows if r["instructor"] == user["full_name"]]
    elif mine and user["role"] == STUDENT:
        ids = {r["course_id"] for r in svc.advisor.registrations(user, term["term_id"])} if term else set()
        rows = [r for r in rows if r["course_id"] in ids]
    q = request.args.get("q", "").strip().lower()
    if q:
        rows = [r for r in rows if q in " ".join(str(r.get(k, "")) for k in
                                                 ("course_code", "title", "instructor", "department")).lower()]
    usage = svc.academics.room_usage(term["term_id"]) if term and user["role"] == ADMIN else []
    return render("academics/courses.html", title=t("Courses"), term=term, terms=terms, rows=rows, mine=mine, q=q,
                  usage=usage)


@bp.post("/courses/admin")
@login_required(roles=(ADMIN,))
def courses_admin() -> Any:
    svc = services()
    action = request.form.get("action")
    term_id = int_arg("term_id", source=request.form)
    if action == "samples":
        report = svc.academics.load_sample_courses()
        ok(report.summary())
    elif action == "schedule" and term_id:
        report = svc.academics.schedule_term(term_id)
        ok(report.summary())
    return redirect(url_for("academics.courses", term=term_id or ""))


# ---------------------------------------------------------------- planner
@bp.route("/planner", methods=["GET", "POST"])
@login_required(roles=(STUDENT,))
def planner() -> Any:
    svc = services()
    user = current_user()
    term = _term(int_arg("term"))
    if term is None:
        fail(t("No term is set up yet."))
        return redirect(url_for("home.dashboard"))
    max_credits = int_arg("max_credits", session.get("max_credits", DEFAULT_MAX_CREDITS)) or DEFAULT_MAX_CREDITS
    max_credits = max(MIN_CREDITS, min(MAX_CREDITS, max_credits))
    session["max_credits"] = max_credits
    answer = None
    if request.method == "POST":
        action = request.form.get("action")
        try:
            if action == "program":
                prog = svc.advisor.set_program(user, request.form.get("program", ""))
                ok(t("Program set to {name}.", name=prog.name))
            elif action == "register":
                codes = request.form.getlist("code")
                result = svc.advisor.auto_register(user, term["term_id"], codes, max_credits)
                _report(user, result)
            elif action == "register_plan":
                result = svc.advisor.register_plan_term(user, term["term_id"], max_credits)
                _report(user, result)
            elif action == "drop":
                code = svc.advisor.drop(user, int(request.form.get("registration_id", "0")))
                ok(t("Dropped {code}.", code=code))
            elif action == "passed":
                done = set(request.form.getlist("passed"))
                current = svc.advisor.completed(user)
                program = svc.advisor.program(user)
                for code in list(program.courses) + list(program.electives):
                    if code in done and code not in current:
                        svc.advisor.set_completed(user, code, True)
                    elif code not in done and code in current:
                        svc.advisor.set_completed(user, code, False)
                ok(t("Passed courses saved."))
            elif action == "ask":
                reply = svc.advisor.ask(user, term["term_id"], request.form.get("question", ""), max_credits)
                answer = {"q": request.form.get("question", ""), "a": reply["answer"]}
                if reply.get("action") == "register" and reply.get("result") and reply["result"].registered:
                    _report(user, reply["result"], flash_it=False)
        except AdvisorError as exc:
            fail(str(exc))
        if answer is None:
            return redirect(url_for("academics.planner", term=term["term_id"], tab=request.form.get("tab", "")))
    program = svc.advisor.program(user)
    regs = svc.advisor.registrations(user, term["term_id"])
    options = svc.advisor.course_options(user, term["term_id"])
    plan = svc.advisor.study_plan(user, term["term_id"], max_credits)
    done = svc.advisor.completed(user)
    week = _week_grid(regs, svc.db.get_time_slots())
    return render("academics/planner.html", title=t("Study planner"), term=term,
                  terms=svc.academics.academic_year_terms(), program=program, programs=PROGRAMS, regs=regs,
                  options=options, plan=plan, done=done, answer=answer, max_credits=max_credits,
                  credits=sum(r["credits"] for r in regs), passed_credits=svc.advisor.passed_credits(user),
                  week=week, tab=request.args.get("tab") or ("ask" if answer else "register"),
                  semester_names=SEMESTER_NAMES, min_credits=MIN_CREDITS, max_allowed=MAX_CREDITS)


def _week_grid(regs: List[Dict[str, Any]], slots: List[str]) -> Dict[str, Any]:
    cells: Dict[Any, Dict[str, Any]] = {}
    for r in regs:
        for day, slot in r["meetings"]:
            cells[(day, slot)] = r
    used = sorted({s for (_d, s) in cells} | set(slots))
    return {"days": [(d, DAY_NAMES[d]) for d in TEACHING_DAYS], "slots": used, "cells": cells}


def _report(user: Dict[str, Any], result: Any, flash_it: bool = True) -> None:
    if flash_it:
        (ok if result.registered else fail)(result.summary())
    if result.registered:
        services().notifications.notify(
            user["user_id"], t("Registration updated"),
            ", ".join(f"{r['course_code']} ({r['section']})" for r in result.registered), "/planner", "course")


def register(app: Any) -> None:
    app.register_blueprint(bp)
    register_nav(NavItem("courses", "academics.courses", "Courses", "book", "Academics", order=20))
    register_nav(NavItem("planner", "academics.planner", "Study planner", "route", "Academics", roles=(STUDENT,),
                         order=21, mobile=True))
