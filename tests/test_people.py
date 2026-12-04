"""Self sign-up (one account per person), promotion offers that need consent, and profiles."""
import datetime
import os
import sys
import unittest

os.environ.setdefault("SURO_PBKDF2_ITERATIONS", "1000")  # keep tests fast
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.accounts import AccountService, AdminPermissionError, AuthError, ValidationError  # noqa: E402
from app.database import DEMO_PASSWORD, ResourceDatabase  # noqa: E402
from app.people import PeopleService, role_label  # noqa: E402

GOOD_PW = "Harbor77x!"


class Base(unittest.TestCase):
    def setUp(self):
        self.db = ResourceDatabase(":memory:")
        self.acc = AccountService(self.db)
        self.people = PeopleService(self.acc)
        self.admin = self.acc.authenticate("halhashim", DEMO_PASSWORD)
        self.student = self.acc.authenticate("salsafwan", DEMO_PASSWORD)

    def sign_up(self, **kw):
        data = dict(full_name="Noura Alqahtani", username="nalqahtani", email="2412345@iau.edu.sa",
                    university_id="2412345", password=GOOD_PW)
        data.update(kw)
        return self.people.sign_up(**data)


class SignUpTests(Base):
    def test_student_sign_up_works_immediately(self):
        user = self.sign_up()
        self.assertEqual(user["role"], "Student")
        self.assertEqual(user["signup_status"], "approved")
        self.assertFalse(user["must_change_password"])
        signed_in = self.acc.authenticate("nalqahtani", GOOD_PW)
        self.assertEqual(signed_in["user_id"], user["user_id"])
        program = self.db.conn.execute("SELECT program FROM student_programs WHERE user_id = ?",
                                       (user["user_id"],)).fetchone()
        self.assertIsNotNone(program)

    def test_one_account_per_person(self):
        self.sign_up()
        with self.assertRaises(ValidationError) as same_id:
            self.sign_up(username="other1", email="other@iau.edu.sa")
        self.assertIn("university ID", str(same_id.exception))
        with self.assertRaises(ValidationError) as same_email:
            self.sign_up(username="other2", university_id="2499999", email="2412345@IAU.edu.sa")
        self.assertIn("email", str(same_email.exception))
        with self.assertRaises(ValidationError):
            self.sign_up(username="nalqahtani", university_id="2499998", email="x@iau.edu.sa")
        self.assertEqual(self.db.conn.execute("SELECT COUNT(*) FROM users WHERE full_name = 'Noura Alqahtani'")
                         .fetchone()[0], 1)

    def test_database_enforces_unique_identity(self):
        self.sign_up()
        with self.assertRaises(Exception):
            self.db.conn.execute("INSERT INTO users (username, full_name, role, email) VALUES "
                                 "('dup', 'Dup User', 'Student', '2412345@iau.edu.sa')")

    def test_validation(self):
        for kw, word in ((dict(email="me@gmail.com"), "university email"), (dict(email="nope"), "valid email"),
                         (dict(university_id="12ab"), "University ID"), (dict(full_name="Noura"), "full name"),
                         (dict(password="short"), ""), (dict(account_type="Administrator"), "Student")):
            with self.subTest(kw=kw), self.assertRaises(ValidationError) as cm:
                self.sign_up(**kw)
            self.assertIn(word.lower(), str(cm.exception).lower())

    def test_settings_turn_sign_up_off_and_change_domains(self):
        with self.assertRaises(AdminPermissionError):
            self.people.update_settings(self.student, False, False, "")
        self.people.update_settings(self.admin, False, True, "iau.edu.sa")
        self.assertFalse(self.people.signup_open())
        with self.assertRaises(ValidationError):
            self.sign_up()
        self.people.update_settings(self.admin, True, True, "")
        self.sign_up(email="noura@gmail.com")  # any domain now
        with self.assertRaises(ValidationError):
            self.people.update_settings(self.admin, True, True, "not a domain")

    def test_sample_students_already_have_their_id(self):
        db = ResourceDatabase(":memory:", seed_demo=False)
        db.seed_demo_data()
        row = db.conn.execute("SELECT username, university_id, email FROM users WHERE username GLOB 's[0-9]*' "
                              "LIMIT 1").fetchone()
        self.assertEqual(row["university_id"], row["username"][1:])
        acc = AccountService(db)
        acc.create_initial_admin("boss", "Boss Admin", GOOD_PW)
        with self.assertRaises(ValidationError):
            PeopleService(acc).sign_up(full_name="Copy Cat", username="copycat", email="copy@iau.edu.sa",
                                       university_id=row["university_id"], password=GOOD_PW)


class FacultySignUpTests(Base):
    def test_faculty_waits_for_approval(self):
        user = self.sign_up(account_type="Faculty", title="Dr.", department="Computer Science",
                            username="lalghamdi", email="lalghamdi@iau.edu.sa", university_id="90012",
                            full_name="Lama Alghamdi")
        self.assertEqual(user["role"], "Faculty")
        self.assertEqual(user["signup_status"], "pending")
        with self.assertRaises(AuthError) as cm:
            self.acc.authenticate("lalghamdi", GOOD_PW)
        self.assertIn("approve", str(cm.exception))
        alert = self.db.conn.execute("SELECT * FROM security_alerts WHERE alert_type = 'FACULTY_SIGNUP'").fetchone()
        self.assertIsNotNone(alert)
        self.assertEqual([u["username"] for u in self.people.pending_signups(self.admin)], ["lalghamdi"])
        with self.assertRaises(AdminPermissionError):
            self.people.approve_signup(self.student, user["user_id"])
        self.people.approve_signup(self.admin, user["user_id"])
        me = self.acc.authenticate("lalghamdi", GOOD_PW)
        self.assertEqual(me["role"], "Faculty")
        self.assertEqual(self.people.get_profile(me["user_id"])["display_name"], "Dr. Lama Alghamdi")

    def test_reject_deletes_request(self):
        user = self.sign_up(account_type="Faculty", department="Math")
        self.people.reject_signup(self.admin, user["user_id"])
        self.assertIsNone(self.people.get_profile(user["user_id"]))
        self.sign_up(account_type="Faculty", department="Math")  # can apply again

    def test_faculty_sign_up_can_be_disabled(self):
        self.people.update_settings(self.admin, True, False, "iau.edu.sa")
        with self.assertRaises(ValidationError):
            self.sign_up(account_type="Faculty", department="Math")


class PromotionTests(Base):
    def test_promotion_only_after_acceptance(self):
        offer = self.people.offer_role(self.admin, self.student["user_id"], "Faculty", "Join the CS lab team")
        self.assertEqual(offer["status"], "Pending")
        self.assertEqual(self.acc.get_user(self.student["user_id"])["role"], "Student")  # nothing changed yet
        self.assertEqual(self.people.pending_offer(self.student["user_id"])["offer_id"], offer["offer_id"])
        with self.assertRaises(AuthError):
            self.people.respond_to_offer(self.student["user_id"], offer["offer_id"], True, "wrong")
        self.assertEqual(self.acc.get_user(self.student["user_id"])["role"], "Student")
        user = self.people.respond_to_offer(self.student["user_id"], offer["offer_id"], True, DEMO_PASSWORD)
        self.assertEqual(user["role"], "Faculty")
        self.assertIsNone(self.people.pending_offer(self.student["user_id"]))
        events = [r["event_type"] for r in self.db.conn.execute("SELECT event_type FROM security_events")]
        self.assertIn("ROLE_OFFERED", events)
        self.assertIn("ROLE_ACCEPTED", events)

    def test_decline_keeps_role(self):
        offer = self.people.offer_role(self.admin, self.student["user_id"], "Administrator")
        self.people.respond_to_offer(self.student["user_id"], offer["offer_id"], False, note="Not now")
        self.assertEqual(self.acc.get_user(self.student["user_id"])["role"], "Student")
        self.assertEqual(self.people.list_offers(self.admin)[0]["status"], "Declined")
        with self.assertRaises(ValidationError):
            self.people.respond_to_offer(self.student["user_id"], offer["offer_id"], True, DEMO_PASSWORD)

    def test_rules(self):
        with self.assertRaises(AdminPermissionError):
            self.people.offer_role(self.student, self.admin["user_id"], "Administrator")
        with self.assertRaises(ValidationError):
            self.people.offer_role(self.admin, self.admin["user_id"], "Administrator")  # yourself
        with self.assertRaises(ValidationError):
            self.people.offer_role(self.admin, self.student["user_id"], "Student")  # not higher
        self.people.offer_role(self.admin, self.student["user_id"], "Faculty")
        with self.assertRaises(ValidationError):
            self.people.offer_role(self.admin, self.student["user_id"], "Administrator")  # one open offer
        other = self.acc.authenticate("aalmaghshi", DEMO_PASSWORD)
        offer = self.people.pending_offer(self.student["user_id"])
        with self.assertRaises(AdminPermissionError):
            self.people.respond_to_offer(other["user_id"], offer["offer_id"], True, DEMO_PASSWORD)

    def test_withdraw_and_expire(self):
        offer = self.people.offer_role(self.admin, self.student["user_id"], "Faculty")
        self.people.withdraw_offer(self.admin, offer["offer_id"])
        with self.assertRaises(ValidationError):
            self.people.respond_to_offer(self.student["user_id"], offer["offer_id"], True, DEMO_PASSWORD)
        offer = self.people.offer_role(self.admin, self.student["user_id"], "Faculty", days=1)
        past = (datetime.datetime.now() - datetime.timedelta(days=1)).isoformat(sep=" ")
        self.db.conn.execute("UPDATE role_offers SET expires_at = ? WHERE offer_id = ?", (past, offer["offer_id"]))
        self.assertIsNone(self.people.pending_offer(self.student["user_id"]))
        self.assertEqual(self.people.list_offers(self.admin, "Expired")[0]["offer_id"], offer["offer_id"])

    def test_role_changed_since_offer(self):
        offer = self.people.offer_role(self.admin, self.student["user_id"], "Administrator")
        self.db.conn.execute("UPDATE users SET role = 'Faculty' WHERE user_id = ?", (self.student["user_id"],))
        with self.assertRaises(ValidationError):
            self.people.respond_to_offer(self.student["user_id"], offer["offer_id"], True, DEMO_PASSWORD)

    def test_admin_cannot_promote_directly(self):
        with self.assertRaises(ValidationError) as cm:
            self.acc.update_user(self.admin, self.student["user_id"], role="Faculty")
        self.assertIn("consent", str(cm.exception))
        other_admin = self.acc.authenticate("aalmaghshi", DEMO_PASSWORD)
        self.acc.update_user(self.admin, other_admin["user_id"], role="Student")  # lowering still works
        self.assertEqual(role_label("Faculty"), "Faculty (Dr./Teacher)")


class ProfileTests(Base):
    def test_self_and_admin_edits(self):
        self.people.update_profile(self.student, self.student["user_id"], office="Library", phone="+966 13 333 3333")
        with self.assertRaises(AdminPermissionError):
            self.people.update_profile(self.student, self.student["user_id"], email="new@iau.edu.sa")
        with self.assertRaises(AdminPermissionError):
            self.people.update_profile(self.student, self.admin["user_id"], office="Hacked")
        self.people.update_profile(self.admin, self.student["user_id"], email="S1@IAU.edu.sa", university_id="2400001")
        prof = self.people.get_profile(self.student["user_id"])
        self.assertEqual(prof["email"], "s1@iau.edu.sa")
        with self.assertRaises(ValidationError):
            self.people.update_profile(self.admin, self.admin["user_id"], university_id="2400001")
        with self.assertRaises(ValidationError):
            self.people.update_profile(self.student, self.student["user_id"], title="King")


if __name__ == "__main__":
    unittest.main()
