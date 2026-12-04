"""Tests for the Security Center: sessions, sign-in/out history, alerts, policy, 2-step verification."""
import base64
import datetime
import os
import sys
import tempfile
import time
import unittest

os.environ.setdefault("SURO_PBKDF2_ITERATIONS", "1000")  # keep tests fast
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from app import security  # noqa: E402
from app import sessions as sec  # noqa: E402
from app.accounts import AccountService, AuthError, ValidationError  # noqa: E402
from app.database import DEMO_PASSWORD, ResourceDatabase  # noqa: E402
from app.qrcode import qr_matrix  # noqa: E402


class TotpAndPasswordRules(unittest.TestCase):
    def test_totp_matches_rfc_6238_vectors(self):
        secret = base64.b32encode(b"12345678901234567890").decode()
        # RFC 6238 appendix B (SHA-1), last 6 digits.
        for t, code in ((59, "287082"), (1111111109, "081804"), (1234567890, "005924"), (2000000000, "279037")):
            self.assertEqual(security.totp_code(secret, t), code)
        self.assertTrue(security.verify_totp(secret, "287082", at=59 + 30))  # one step of clock drift
        self.assertFalse(security.verify_totp(secret, "287082", at=59 + 120))
        self.assertFalse(security.verify_totp(secret, "abc123", at=59))

    def test_secret_and_uri(self):
        secret = security.generate_totp_secret()
        self.assertEqual(len(secret), 32)
        uri = security.provisioning_uri(secret, "s2412001")
        self.assertTrue(uri.startswith("otpauth://totp/"))
        self.assertIn(f"secret={secret}", uri)

    def test_recovery_codes_are_unique_and_hash_ignores_format(self):
        codes = security.generate_recovery_codes()
        self.assertEqual(len(set(codes)), 8)
        self.assertEqual(security.hash_recovery_code(codes[0]),
                         security.hash_recovery_code(codes[0].lower().replace("-", " ")))

    def test_policy_rejects_common_and_name_based_passwords(self):
        self.assertIn("common", security.password_problems_for("Password1"))
        self.assertIn("name", security.password_problems_for("Turki2026x", username="talsugair",
                                                              full_name="Turki Al Sugair"))
        self.assertIn("symbol", security.password_problems_for("Harbor77x", {"require_symbol": True}))
        self.assertIn("upper", security.password_problems_for("harbor77x", {"require_mixed_case": True}))
        self.assertIn("12", security.password_problems_for("Harbor77x", {"min_length": 12}))
        self.assertIsNone(security.password_problems_for("Harbor77x!", {"require_symbol": True,
                                                                         "require_mixed_case": True}))

    def test_strength_meter(self):
        self.assertEqual(security.password_strength("password1")[0], 0)
        self.assertLess(security.password_strength("abc12345")[0], security.password_strength("Tr0ub4dor&3xq!")[0])
        self.assertEqual(security.password_strength("Tr0ub4dor&3xq!")[1], "Strong")


class QrCodeTests(unittest.TestCase):
    def test_sizes_and_finder_patterns(self):
        for text, version in (("hi", 1), ("x" * 50, 4), ("y" * 150, 8)):
            m = qr_matrix(text)
            self.assertEqual(len(m), 17 + 4 * version)
            n = len(m)
            for r0, c0 in ((0, 0), (0, n - 7), (n - 7, 0)):
                self.assertTrue(all(m[r0][c0 + i] for i in range(7)), "finder top edge is dark")
                self.assertFalse(m[r0 + 1][c0 + 1], "finder ring is light")
                self.assertTrue(m[r0 + 3][c0 + 3], "finder centre is dark")
            self.assertTrue(m[n - 8][8], "dark module")

    def test_otpauth_uri_fits_and_is_deterministic(self):
        uri = security.provisioning_uri(security.generate_totp_secret(), "s2412001")
        self.assertEqual(qr_matrix(uri), qr_matrix(uri))
        with self.assertRaises(ValueError):
            qr_matrix("z" * 400)


class Base(unittest.TestCase):
    def setUp(self):
        self.db = ResourceDatabase(":memory:")
        self.acc = AccountService(self.db)
        self.sec = self.acc.security
        self.admin = self.acc.authenticate("halhashim", DEMO_PASSWORD)
        self.student = self.acc.authenticate("salsafwan", DEMO_PASSWORD)

    def events(self, *types):
        return [e for e in self.sec.events(self.admin, None) if not types or e["event_type"] in types]


class SessionTests(Base):
    def test_sign_in_and_out_are_recorded_with_duration(self):
        s = self.sec.start_session(self.student, device="LAPTOP-1 · Windows 11")
        live = self.sec.active_sessions(self.admin)
        self.assertEqual([r["username"] for r in live], ["salsafwan"])
        self.assertEqual(self.sec.heartbeat(s["token"]), (True, ""))
        self.db.conn.execute("UPDATE login_sessions SET started_at = ? WHERE session_id = ?",
                             (sec.stamp(sec.now() - datetime.timedelta(minutes=42)), s["session_id"]))
        self.assertTrue(self.sec.end_session(s["token"], sec.SIGN_OUT))
        self.assertFalse(self.sec.end_session(s["token"], sec.SIGN_OUT), "a session ends only once")
        hist = self.sec.session_history(self.admin, days=1, search="salsaf")
        self.assertEqual(hist[0]["end_reason"], "Signed out")
        self.assertEqual(hist[0]["duration"], "42 min")
        self.assertEqual(self.sec.active_sessions(self.admin), [])
        kinds = [e["event_type"] for e in self.events(sec.SIGN_IN, sec.SIGN_OUT)]
        self.assertIn(sec.SIGN_IN, kinds)
        self.assertIn(sec.SIGN_OUT, kinds)

    def test_silent_session_is_closed_as_connection_lost(self):
        s = self.sec.start_session(self.student)
        self.db.conn.execute("UPDATE login_sessions SET last_seen = ? WHERE session_id = ?",
                             (sec.stamp(sec.now() - datetime.timedelta(minutes=20)), s["session_id"]))
        self.assertEqual(self.sec.active_sessions(self.admin), [])
        self.assertEqual(self.sec.heartbeat(s["token"]), (False, "Connection lost"))

    def test_admin_can_sign_someone_out_and_disabling_ends_sessions(self):
        s = self.sec.start_session(self.student)
        self.sec.revoke_session(self.admin, s["session_id"])
        alive, reason = self.sec.heartbeat(s["token"])
        self.assertFalse(alive)
        self.assertEqual(reason, "Signed out by admin")
        s2 = self.sec.start_session(self.student)
        self.acc.update_user(self.admin, self.student["user_id"], is_active=False)
        self.assertFalse(self.sec.heartbeat(s2["token"])[0])

    def test_session_expires_after_max_hours(self):
        s = self.sec.start_session(self.student)
        self.db.conn.execute("UPDATE login_sessions SET started_at = ? WHERE session_id = ?",
                             (sec.stamp(sec.now() - datetime.timedelta(hours=13)), s["session_id"]))
        self.assertEqual(self.sec.heartbeat(s["token"]), (False, "Session expired"))

    def test_only_admins_see_security_data(self):
        for call in (lambda: self.sec.active_sessions(self.student), lambda: self.sec.events(self.student),
                     lambda: self.sec.alerts(self.student), lambda: self.sec.overview(self.student),
                     lambda: self.sec.update_policy(self.student, {"lockout_minutes": 1})):
            with self.assertRaises(sec.SecurityPermissionError):
                call()

    def test_user_sees_own_activity_and_can_end_other_sessions(self):
        keep = self.sec.start_session(self.student, device="A · macOS")
        other = self.sec.start_session(self.student, device="B · Linux")
        self.assertEqual(len(self.sec.my_sessions(self.student["user_id"])), 2)
        self.assertEqual(self.sec.end_other_sessions(self.student["user_id"], keep["token"]), 1)
        self.assertFalse(self.sec.heartbeat(other["token"])[0])
        self.assertTrue(self.sec.heartbeat(keep["token"])[0])
        labels = [e["label"] for e in self.sec.my_activity(self.student["user_id"])]
        self.assertIn("Signed in", labels)

    def test_overview_numbers(self):
        self.sec.start_session(self.student)
        o = self.sec.overview(self.admin)
        self.assertEqual(o["active_users"], 1)
        self.assertGreaterEqual(o["sign_ins_today"], 1)
        self.assertEqual(len(o["daily"]), 14)
        self.assertEqual(len(o["by_hour"]), 24)


class AlertTests(Base):
    def _fail(self, username, times):
        for _ in range(times):
            with self.assertRaises(AuthError):
                self.acc.authenticate(username, "wrong-password")

    def test_password_guessing_and_lockout_raise_alerts(self):
        self._fail("talsugair", 3)
        types = [a["alert_type"] for a in self.sec.alerts(self.admin, "Open")]
        self.assertEqual(types.count("PASSWORD_GUESSING"), 1)
        self._fail("talsugair", 2)
        alerts = self.sec.alerts(self.admin, "Open")
        self.assertEqual(alerts[0]["alert_type"], "ACCOUNT_LOCKED")
        self.assertEqual(alerts[0]["severity"], "critical")
        self.assertEqual(len(self.events(sec.ACCOUNT_LOCKED)), 1)
        self.assertTrue(next(u for u in self.acc.list_users(self.admin) if u["username"] == "talsugair")["locked"])
        user = next(u for u in self.acc.list_users(self.admin) if u["username"] == "talsugair")
        self.acc.unlock_user(self.admin, user["user_id"])
        self.assertTrue(self.acc.authenticate("talsugair", DEMO_PASSWORD))

    def test_unknown_usernames_raise_one_alert(self):
        for name in ("admin", "root", "test", "guest", "user", "support"):
            with self.assertRaises(AuthError):
                self.acc.authenticate(name, "x")
        types = [a["alert_type"] for a in self.sec.alerts(self.admin)]
        self.assertEqual(types.count("USERNAME_GUESSING"), 1)

    def test_new_device_and_concurrent_sessions(self):
        self.sec.start_session(self.student, device="LAPTOP · Windows 11")
        self.sec.start_session(self.student, device="PHONE · iOS")
        types = {a["alert_type"] for a in self.sec.alerts(self.admin)}
        self.assertIn("NEW_DEVICE", types)
        self.assertIn("CONCURRENT_SESSIONS", types)

    def test_disabled_account_with_correct_password_alerts(self):
        self.acc.update_user(self.admin, self.student["user_id"], is_active=False)
        with self.assertRaises(AuthError):
            self.acc.authenticate("salsafwan", DEMO_PASSWORD)
        self.assertIn("DISABLED_ACCOUNT_USED", {a["alert_type"] for a in self.sec.alerts(self.admin)})

    def test_acknowledge(self):
        self._fail("talsugair", 3)
        open_alerts = self.sec.alerts(self.admin, "Open")
        self.assertEqual(self.sec.acknowledge_alerts(self.admin, [open_alerts[0]["alert_id"]]), 1)
        self.sec.acknowledge_alerts(self.admin, None)
        self.assertEqual(self.sec.alerts(self.admin, "Open"), [])
        self.assertEqual(self.sec.alerts(self.admin)[0]["acknowledged_by"], "halhashim")


class PolicyTests(Base):
    def test_policy_validation_and_lockout_threshold(self):
        with self.assertRaises(ValidationError):
            self.sec.update_policy(self.admin, {"max_failed_attempts": 1})
        with self.assertRaises(ValidationError):
            self.sec.update_policy(self.admin, {"idle_timeout_minutes": "soon"})
        self.sec.update_policy(self.admin, {"max_failed_attempts": 3, "require_symbol": True})
        self.assertEqual(self.sec.policy()["max_failed_attempts"], 3)
        for _ in range(2):
            with self.assertRaises(AuthError):
                self.acc.authenticate("talsugair", "bad")
        with self.assertRaises(AuthError) as ctx:
            self.acc.authenticate("talsugair", "bad")
        self.assertIn("locked", str(ctx.exception))
        with self.assertRaises(ValidationError):
            self.acc.change_password(self.student["user_id"], DEMO_PASSWORD, "Harbor77x")
        self.acc.change_password(self.student["user_id"], DEMO_PASSWORD, "Harbor77x!")
        self.assertIn(sec.POLICY_CHANGED, [e["event_type"] for e in self.events()])

    def test_password_history_blocks_reuse(self):
        uid = self.student["user_id"]
        self.acc.change_password(uid, DEMO_PASSWORD, "Harbor77x")
        self.acc.change_password(uid, "Harbor77x", "Lantern42y")
        with self.assertRaises(ValidationError) as ctx:
            self.acc.change_password(uid, "Lantern42y", "Harbor77x")
        self.assertIn("recently", str(ctx.exception))
        self.sec.update_policy(self.admin, {"password_history": 0})
        self.acc.change_password(uid, "Lantern42y", "Harbor77x")

    def test_expired_password_must_be_changed(self):
        uid = self.student["user_id"]
        self.acc.change_password(uid, DEMO_PASSWORD, "Harbor77x")
        self.sec.update_policy(self.admin, {"password_max_age_days": 30})
        self.assertFalse(self.acc.authenticate("salsafwan", "Harbor77x")["must_change_password"])
        old = (datetime.datetime.now() - datetime.timedelta(days=45)).isoformat(sep=" ")
        self.db.conn.execute("UPDATE users SET password_changed_at = ? WHERE user_id = ?", (old, uid))
        self.assertTrue(self.acc.authenticate("salsafwan", "Harbor77x")["must_change_password"])

    def test_sign_in_summary_reports_failures_since_last_visit(self):
        self.sec.start_session(self.student)
        with self.assertRaises(AuthError):
            self.acc.authenticate("salsafwan", "bad")
        user = self.acc.authenticate("salsafwan", DEMO_PASSWORD)
        self.assertEqual(user["failed_since_last"], 1)
        self.assertIsNotNone(user["previous_sign_in"])


class TwoStepTests(Base):
    def _enable(self):
        uid = self.student["user_id"]
        setup = self.acc.begin_two_step_setup(uid)
        with self.assertRaises(ValidationError):
            self.acc.enable_two_step(uid, setup["secret"], "000000", DEMO_PASSWORD)
        with self.assertRaises(AuthError):
            self.acc.enable_two_step(uid, setup["secret"], security.totp_code(setup["secret"]), "wrong")
        codes = self.acc.enable_two_step(uid, setup["secret"], security.totp_code(setup["secret"]), DEMO_PASSWORD)
        return setup["secret"], codes

    def test_sign_in_needs_the_code(self):
        secret, codes = self._enable()
        self.assertEqual(len(codes), 8)
        step = self.acc.authenticate("salsafwan", DEMO_PASSWORD)
        self.assertTrue(step["two_step_required"])
        with self.assertRaises(AuthError):
            self.acc.verify_two_step(step["two_step_ticket"], "123456")
        user = self.acc.verify_two_step(step["two_step_ticket"], security.totp_code(secret))
        self.assertFalse(user["two_step_required"])
        self.assertTrue(user["used_2fa"])
        with self.assertRaises(AuthError):
            self.acc.verify_two_step(step["two_step_ticket"], security.totp_code(secret))  # ticket used up
        self.assertIn(sec.TWO_STEP_FAILED, [e["event_type"] for e in self.events()])

    def test_recovery_code_works_once(self):
        _secret, codes = self._enable()
        step = self.acc.authenticate("salsafwan", DEMO_PASSWORD)
        self.acc.verify_two_step(step["two_step_ticket"], codes[0].lower())
        self.assertEqual(self.acc.recovery_codes_left(self.student["user_id"]), 7)
        step = self.acc.authenticate("salsafwan", DEMO_PASSWORD)
        with self.assertRaises(AuthError):
            self.acc.verify_two_step(step["two_step_ticket"], codes[0])

    def test_wrong_codes_lock_the_account(self):
        self._enable()
        step = self.acc.authenticate("salsafwan", DEMO_PASSWORD)
        for _ in range(4):
            with self.assertRaises(AuthError) as ctx:
                self.acc.verify_two_step(step["two_step_ticket"], "000000")
            self.assertIn("didn't work", str(ctx.exception))
        with self.assertRaises(AuthError) as ctx:
            self.acc.verify_two_step(step["two_step_ticket"], "000000")
        self.assertIn("locked", str(ctx.exception).lower())

    def test_expired_ticket(self):
        self._enable()
        step = self.acc.authenticate("salsafwan", DEMO_PASSWORD)
        uid, _exp = self.acc._pending_two_step[step["two_step_ticket"]]
        self.acc._pending_two_step[step["two_step_ticket"]] = (uid, datetime.datetime.now() - datetime.timedelta(1))
        with self.assertRaises(AuthError) as ctx:
            self.acc.verify_two_step(step["two_step_ticket"], "000000")
        self.assertIn("too long", str(ctx.exception))

    def test_disable_and_admin_reset(self):
        self._enable()
        self.acc.disable_two_step(self.student["user_id"], DEMO_PASSWORD)
        self.assertFalse(self.acc.authenticate("salsafwan", DEMO_PASSWORD)["two_step_required"])
        self._enable()
        with self.assertRaises(Exception):
            self.acc.reset_two_step(self.student, self.student["user_id"])
        self.acc.reset_two_step(self.admin, self.student["user_id"])
        self.assertFalse(self.acc.get_user(self.student["user_id"])["totp_enabled"])


class SampleHistoryTests(unittest.TestCase):
    def test_demo_install_gets_a_month_of_history_but_the_owner_does_not(self):
        db = ResourceDatabase(":memory:", seed_demo=False)
        acc = AccountService(db)
        owner = acc.create_initial_admin("owner", "Lab Owner", "Lantern2026")
        db.seed_demo_data()
        q = db.conn.execute
        self.assertGreater(q("SELECT COUNT(*) FROM login_sessions").fetchone()[0], 500)
        self.assertEqual(q("SELECT COUNT(*) FROM login_sessions WHERE ended_at IS NULL").fetchone()[0], 0)
        self.assertEqual(q("SELECT COUNT(*) FROM login_sessions WHERE user_id = ?", (owner["user_id"],)).fetchone()[0], 0)
        latest = q("SELECT MAX(ended_at) FROM login_sessions").fetchone()[0]
        self.assertLess(latest, sec.stamp())
        types = {r[0] for r in q("SELECT alert_type FROM security_alerts")}
        self.assertTrue({"ACCOUNT_LOCKED", "USERNAME_GUESSING", "NEW_DEVICE"} <= types)
        from app.security_seed import seed_sign_in_history

        self.assertEqual(seed_sign_in_history(db), {}, "runs once")


class SearchGuardTests(unittest.TestCase):
    def test_ai_sql_cannot_read_security_tables(self):
        from app.llm_sql import check_sql, scrub_rows

        for sql in ("SELECT * FROM login_sessions", "SELECT totp_secret FROM users",
                    "SELECT token FROM login_sessions", "SELECT * FROM security_alerts"):
            with self.assertRaises(PermissionError):
                check_sql(sql)
        self.assertEqual(scrub_rows([{"username": "a", "password_hash": "x", "totp_secret": "y"}]), [{"username": "a"}])


# ----------------------------------------------------------------------------- GUI
from tk_support import new_window, shared_root  # noqa: E402

HAVE_TK = shared_root() is not None
if HAVE_TK:
    import tkinter as tk
    from tkinter import ttk


@unittest.skipUnless(HAVE_TK, "Tkinter display not available")
class SecurityGuiTests(unittest.TestCase):
    def setUp(self):
        from app import gui

        self.gui = gui
        self._old = gui.SETTINGS_PATH
        gui.SETTINGS_PATH = os.path.join(tempfile.mkdtemp(), "settings.json")
        self.db = ResourceDatabase(":memory:")
        self.acc = AccountService(self.db)
        self.admin = self.acc.authenticate("halhashim", DEMO_PASSWORD)
        self.student = self.acc.authenticate("salsafwan", DEMO_PASSWORD)
        self.root = new_window()
        self.ended = []

    def tearDown(self):
        self.gui.SETTINGS_PATH = self._old
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def _app(self, user, session=None):
        return self.gui.ResourceOptimizerApp(self.root, self.db, settings={}, accounts=self.acc, user=user,
                                             on_sign_out=lambda: None, session=session,
                                             on_session_end=lambda e, m: self.ended.append((e, m)))

    def test_security_center_renders_every_tab(self):
        session = self.acc.security.start_session(self.admin)
        self.acc.security.start_session(self.student, device="LAB-PC · Windows 11")
        app = self._app(self.admin, session)
        app.show_page("security")
        page = app.pages["security"]
        for key, _label in page.TABS:
            page.show_tab(key)
            self.root.update_idletasks()
        page.show_tab("live")
        self.assertEqual(len(page.live_tree.get_children()), 2)
        page.show_tab("history")
        self.assertGreaterEqual(len(page.history_tree.get_children()), 2)
        page.policy_vars["idle_timeout_minutes"].set("20")
        page._save_policy()
        self.assertEqual(self.acc.security.policy()["idle_timeout_minutes"], 20)
        self.assertEqual(app.session_guard.idle_seconds, 20 * 60)
        app.session_guard.stop()

    def test_student_cannot_open_security_center(self):
        app = self._app(self.student)
        app.show_page("security")
        self.assertEqual(app.current_page, "dashboard")

    def test_idle_timeout_signs_out_with_warning_first(self):
        session = self.acc.security.start_session(self.student)
        app = self._app(self.student, session)
        guard = app.session_guard
        start = guard.last_activity
        guard.check(now=start + 15 * 60 - 30)
        self.assertIsNotNone(guard.banner, "a warning appears a minute before")
        guard._activity()
        self.assertIsNone(guard.banner)
        guard.check(now=guard.last_activity + 15 * 60 + 1)
        self.assertEqual(self.ended[0][0], sec.TIMED_OUT)
        self.assertIn("15 minutes", self.ended[0][1])
        self.assertEqual(self.acc.security.session_history(self.admin, 1, "salsafwan")[0]["end_reason"],
                         "Timed out (inactive)")

    def test_admin_sign_out_reaches_the_app(self):
        session = self.acc.security.start_session(self.student)
        app = self._app(self.student, session)
        self.acc.security.revoke_session(self.admin, session["session_id"])
        app.session_guard.check(now=app.session_guard.last_beat + sec.HEARTBEAT_SECONDS + 1)
        self.assertTrue(self.ended)
        self.assertIn("signed out by admin", self.ended[0][1])

    def test_account_security_dialog_and_two_step_setup(self):
        from app.security_gui import AccountSecurityDialog, TwoStepSetupDialog

        session = self.acc.security.start_session(self.student)
        app = self._app(self.student, session)
        dialog = TwoStepSetupDialog(app, self.acc, self.student)
        dialog.code_var.set(security.totp_code(dialog.setup["secret"]))
        dialog.pw_var.set(DEMO_PASSWORD)
        dialog.submit()
        self.assertEqual(len(dialog.codes), 8)
        self.assertTrue(self.acc.get_user(self.student["user_id"])["totp_enabled"])
        acct = AccountSecurityDialog(app, self.acc)
        self.assertGreater(len(acct.activity_tree.get_children()), 0)
        acct.destroy()
        app.session_guard.stop()

    def test_sign_in_screen_asks_for_the_code(self):
        from app import admin_gui

        uid = self.student["user_id"]
        self.acc.change_password(uid, DEMO_PASSWORD, "Harbor77x")
        setup = self.acc.begin_two_step_setup(uid)
        self.acc.enable_two_step(uid, setup["secret"], security.totp_code(setup["secret"]), "Harbor77x")
        win = new_window()
        try:
            screen = admin_gui.SignInScreen(win, self.db, self.acc, admin_gui.ui.LIGHT)
            screen.show_login()

            def fill(*values):
                entries = [w for w in screen.card.winfo_children() if isinstance(w, ttk.Entry)]
                for entry, value in zip(entries, values):
                    entry.delete(0, tk.END)
                    entry.insert(0, value)
                screen._submit()

            fill("salsafwan", "Harbor77x")
            self.assertFalse(screen.done.get())
            fill("999999")
            self.assertFalse(screen.done.get())
            fill(security.totp_code(setup["secret"]))
            self.assertTrue(screen.done.get())
            self.assertTrue(screen.user["used_2fa"])
        finally:
            win.destroy()


if __name__ == "__main__":
    unittest.main()
