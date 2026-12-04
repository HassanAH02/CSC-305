"""Automated QA self-test suite (Owner: Salman Al Safwan)."""

import datetime

from .database import TIME_SLOTS, ResourceDatabase
from .matcher import HardwareAndMLEngine
from .nl2sql import NL2SQLEngine

def run_automated_verification_suite() -> bool:
    """Runs automated unit, NL2SQL benchmark, and concurrency tests."""
    print("=" * 78)
    print("SMART UNIVERSITY RESOURCE OPTIMIZER — AUTOMATED QA & VERIFICATION SUITE")
    print("Group 5MA2 - Team 6 (CSC 305: Software Engineering)")
    print("=" * 78)

    db = ResourceDatabase(":memory:")
    nl2sql = NL2SQLEngine(db)
    ml_engine = HardwareAndMLEngine(db)
    today = datetime.date.today().isoformat()

    # Test 1: NL2SQL High-VRAM & IPS Translation
    q1 = "Show me labs with at least 16GB VRAM and IPS displays"
    sql1, exp1, rows1 = nl2sql.query(q1)
    assert len(rows1) >= 3, "Expected at least 3 facilities with >=16GB VRAM and IPS display"
    assert all(r["gpu_vram_gb"] >= 16 and r["display_panel"] == "IPS" for r in rows1)
    print(f"[PASS] Test 1 (NL2SQL Hardware Filter): '{q1}' -> {len(rows1)} matching labs found.")

    # Test 2: NL2SQL Security Guardrail against SQL Injection / Destructive Queries
    blocked = False
    try:
        nl2sql.query("DROP TABLE bookings; --")
    except PermissionError:
        blocked = True
    assert blocked, "NL2SQL failed to block destructive DROP TABLE command!"
    print("[PASS] Test 2 (NL2SQL Security Guardrail): Successfully blocked destructive SQL injection attempt.")

    # Test 3: Database Concurrency & Double-Booking Prevention
    ok1, msg1 = db.create_booking(1, 5, today, "14:00 - 16:00", "Deep Learning Model Training")
    assert ok1, f"First booking should succeed: {msg1}"
    ok2, msg2 = db.create_booking(1, 6, today, "14:00 - 16:00", "Duplicate Conflicting Booking")
    assert not ok2 and "CONFLICT DETECTED" in msg2, "Second booking on same room/date/slot MUST be blocked!"
    print(f"[PASS] Test 3 (ACID Concurrency Control): Double-booking prevented -> {msg2}")

    # Test 4: RBAC Enforcement & Automated SQL Trigger Audit Logging
    ok_rbac, msg_rbac = db.cancel_booking(booking_id=1, requesting_user_id=6, requesting_role="Student")
    assert not ok_rbac, "Student should not be permitted to cancel another user's reservation!"
    ok_admin, msg_admin = db.cancel_booking(booking_id=1, requesting_user_id=1, requesting_role="Administrator")
    assert ok_admin, f"Administrator should be able to cancel booking: {msg_admin}"
    logs = db.execute_readonly_sql("SELECT * FROM audit_logs ORDER BY log_id DESC")
    assert any(l["event_type"] == "BOOKING_CANCELLED" for l in logs), "SQL Trigger did not log cancellation!"
    print(f"[PASS] Test 4 (RBAC & SQL Audit Triggers): {len(logs)} audit trigger events verified.")

    # Test 5: Hardware Matching & ML Peak Utilization Forecaster
    matches = ml_engine.match_hardware(min_vram_gb=12, preferred_panel="IPS", min_capacity=20, required_software="Python")
    assert len(matches) >= 3 and matches[0]["match_score"] >= matches[-1]["match_score"]
    forecast = ml_engine.forecast_peak_utilization(today)
    assert len(forecast) == len(TIME_SLOTS)
    optimal_slots = [f["time_slot"] for f in forecast if "Optimal" in f["status_recommendation"]]
    print(
        f"[PASS] Test 5 (Hardware Matcher & ML Forecaster): Top match = {matches[0]['room_code']} "
        f"(Score: {matches[0]['match_score']}/100) | Optimal Study Slots = {', '.join(optimal_slots)}"
    )

    # Test 6: Blackboard import, two-term calendar and class-aware booking
    from .academics import AcademicService

    academics = AcademicService(db)
    sync = academics.load_sample_courses()
    terms = academics.list_terms()
    assert len(terms) == 2 and len(sync.courses_by_term) == 2, "Expected two terms with Blackboard courses"
    for term in terms:
        usage = academics.room_usage(term["term_id"])
        assert all(u["class_slots"] > 0 and u["study_slots"] > 0 for u in usage), "Every room needs classes and study time"
    lesson_day = datetime.date.fromisoformat(terms[0]["start_date"])
    classes = academics.classes_on(lesson_day)
    (fac_id, slot), lesson = next(iter(classes.items()))
    ok6, msg6 = db.create_booking(fac_id, 5, lesson_day.isoformat(), slot, "Study")
    assert not ok6 and "CLASS IN SESSION" in msg6, "A study booking on a class must be refused"
    print(
        f"[PASS] Test 6 (Blackboard & Two-Term Timetable): {sum(len(v) for v in sync.courses_by_term.values())} "
        f"sections in {len(terms)} terms; booking over {lesson['course_code']} refused."
    )

    # Test 7: Security Center - sessions, lockout alert, 2-step verification
    from . import security
    from .accounts import AccountService, AuthError
    from .database import DEMO_PASSWORD

    accounts = AccountService(db)
    admin = accounts.authenticate("halhashim", DEMO_PASSWORD)
    session = accounts.security.start_session(admin)
    for _ in range(5):
        try:
            accounts.authenticate("salsafwan", "wrong-password")
        except AuthError:
            pass
    alerts = {a["alert_type"] for a in accounts.security.alerts(admin, "Open")}
    assert "ACCOUNT_LOCKED" in alerts, "A lockout must raise a security alert"
    student_id = next(u["user_id"] for u in accounts.list_users(admin) if u["username"] == "talsugair")
    setup = accounts.begin_two_step_setup(student_id)
    accounts.enable_two_step(student_id, setup["secret"], security.totp_code(setup["secret"]), DEMO_PASSWORD)
    step = accounts.authenticate("talsugair", DEMO_PASSWORD)
    assert step["two_step_required"], "2-step accounts must be asked for a code"
    accounts.verify_two_step(step["two_step_ticket"], security.totp_code(setup["secret"]))
    accounts.security.end_session(session["token"])
    history = accounts.security.session_history(admin, days=1)
    assert history and history[0]["end_reason"] == "Signed out", "Sign-out must be recorded"
    print(f"[PASS] Test 7 (Security Center): sign-in/out recorded ({history[0]['duration']}), lockout alert raised, "
          "2-step code required and accepted.")

    # Test 8: self sign-up (one account per person), promotion with consent, teaching portal
    from .accounts import ValidationError
    from .people import PeopleService
    from .teaching import TeachingService

    people = PeopleService(accounts)
    pw = "Harbor77x!"
    new = people.sign_up(full_name="Self Test Student", username="selftest.student", email="7000001@iau.edu.sa",
                         university_id="7000001", password=pw)
    try:
        people.sign_up(full_name="Self Test Twin", username="selftest.twin", email="twin@iau.edu.sa",
                       university_id="7000001", password=pw)
        raise AssertionError("A second account for the same university ID must be refused")
    except ValidationError:
        pass
    offer = people.offer_role(admin, new["user_id"], "Faculty")
    assert accounts.get_user(new["user_id"])["role"] == "Student", "A promotion must wait for acceptance"
    promoted = people.respond_to_offer(new["user_id"], offer["offer_id"], True, pw)
    assert promoted["role"] == "Faculty", "Accepting must apply the new role"
    teaching = TeachingService(db)
    teaching.add_office_hour(promoted, new["user_id"], "Saturday", "10:00", "11:00", "Library", "In person")
    print(f"[PASS] Test 8 (Sign-up & Teaching): one account per university ID, promotion applied only after "
          f"acceptance, {len(teaching.teachers())} teachers in the directory.")

    print("-" * 78)
    print("ALL 8 VERIFICATION SUITES PASSED (100% PASS RATE | 0 DOUBLE-BOOKINGS)")
    print("=" * 78)
    return True
