# Smart University Resource Optimizer v2.0: what changed and why

Prepared for Team 6 (Group 5MA2) before the final defense.

## Summary

v2.0 does everything SDD v1.0 describes and fixes the design weaknesses we found in it. All 29 test cases from the SDD still pass, and 9 new tests cover the fixes (**38/38 pass**). There is also a new, full sample database.

## Changes from SDD v1.0

| # | Problem in SDD v1.0 | What v2.0 does |
|---|---|---|
| 1 | **No authentication.** The RBAC profile switcher let anyone click "Admin". | **Sign-in window** using the password hashes (pbkdf2_sha256). Lockout after 5 wrong passwords, forced password change for new users, sign-out after 15 idle minutes. |
| 2 | Every role saw the same 4 tabs, and students saw a locked Admin tab. | **Role-based views.** Students and faculty see only their own views. Admins also get All bookings, Users and Audit & security log. |
| 3 | Claimed 3NF, but `installed_software` was a comma-separated list, which breaks 1NF. | New table **`facility_software`**, one row per software package. |
| 4 | `time_slot` was free text with nothing checking it. | Trigger **`trg_bookings_valid_slot`** refuses unknown slots. |
| 5 | `audit_logs` needed fake `booking_id = 0` rows for events that aren't bookings. | `audit_logs` holds only real booking events from the triggers. Other events go to **`security_events`**. |
| 6 | Search safety was a word blocklist: it blocked harmless words like "update" and was easy to get around. | Searches run on a **read-only database connection** with parameterised SQL, so they can't change data. |
| 7 | The "ML forecast" used hand-set numbers. | It **learns** slot and weekday patterns from 4 weeks of bookings and shows its backtest error. The formula is unchanged. |
| 8 | "MySQL row locking" was mixed up with SQLite. | Described accurately: SQLite `BEGIN IMMEDIATE` plus the unique index. |
| 9 | "NL2SQL" sounded like an AI model. | Named honestly: a rule-based NL2SQL parser. |

**Unchanged from the SDD:** the 3-tier structure, `create_booking() → (bool, msg)`, `BEGIN IMMEDIATE` and `RLock`, `idx_no_double_booking`, both audit triggers, the lab score (40/25/20/15), the forecast formula, the 8-thread race (tc_db_08), and all 29 SDD tests.

## New database

| Table | Rows |
|---|---|
| users | 299 (3 admins, 30 faculty, 266 students, including the 6 of us) |
| facilities | 26 rooms in CCSIT buildings A–F |
| bookings | ~2,970 (8 weeks back, 3 weeks ahead) |
| audit_logs | ~3,190 (written by the real triggers) |
| security_events / login_sessions | ~9,250 / ~4,350 |

**Logins:** `admin` / `Admin2026` · team usernames (`halhashim`, `talsugair`, `aalmaghshi`, `salsafwan`, `halajmi`, `malkhalb`) / `Team2026` · faculty such as `ralmarri` / `Faculty2026` · students such as `s2211637` / `Student2026`.

## How to run

1. Put `Smart_University_Resource_Optimizer.py` and `smart_university.db` in the same folder.
2. Run `python Smart_University_Resource_Optimizer.py` (Python 3.9 or newer, nothing to install).
3. Optional check: `python Smart_University_Resource_Optimizer.py --self-test` should show 38/38 passed.

`README.md` has the full details and a 4-minute demo script. `DATABASE.md` describes the database.
