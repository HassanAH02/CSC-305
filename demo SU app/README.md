# Smart University Resource Optimizer v2.0

Group 5MA2, Team 6, CCSIT, IAU. This version is based on SDD v1.0 and fixes the design problems found in it.

## Files and set-up

Put these in one folder, next to the team's `smart_university.db`:

- `Smart_University_Resource_Optimizer.py`: the application
- `test_optimizer.py`: the tests

You need Python 3.9 or newer, standard library only.

```
python Smart_University_Resource_Optimizer.py                      # open the app
python Smart_University_Resource_Optimizer.py --self-test          # 38 tests on temporary databases, exit 0 = pass
python -m unittest -v test_optimizer                               # same tests through unittest
python Smart_University_Resource_Optimizer.py --set-password admin # set any user's password from the console
```

**Signing in:** use a username from the database. Most accounts are set to "must change password", so after signing in with the current password the app asks for a new one. If nobody knows a password, set one with `--set-password`. If the app can't find a database, it can create a demo one with users `student1`, `faculty1` and `admin`, all with password `Demo1234`.

## Changes from SDD v1.0

| # | Problem in SDD v1.0 | Fix in v2.0 |
|---|---|---|
| 1 | **No authentication.** The "RBAC profile switcher" let anyone click Admin and see the audit log or cancel any booking. | **Sign-in window** that checks `users.password_hash` (pbkdf2_sha256). 5 wrong passwords lock the account for 15 minutes. New users must set their own password. The app signs out after 15 idle minutes. |
| 2 | Every role saw the same 4 tabs, and students saw a locked Admin tab. | **Role-based views** (`RBAC_VIEWS`). Students and faculty see Home, Find a room, Timetable, My bookings and Lab matcher. Admins also get All bookings, Users and Audit & security log. |
| 3 | Claimed 3NF, but `facilities.installed_software` held a comma-separated list, which breaks 1NF. | New table **`facility_software(facility_id, software)`**, filled automatically from the old column on first run. Search and matching use it. |
| 4 | `bookings.time_slot` was free text with nothing checking it. | Trigger **`trg_bookings_valid_slot`**: the database refuses any slot not in `time_slots`. |
| 5 | `audit_logs.booking_id` is required, so non-booking events had to store a fake `0`. | `audit_logs` now holds only real booking events from the two SDD triggers. Sign-ins, rejected double bookings and refused searches go to **`security_events`**. |
| 6 | Search safety relied on a word blocklist. It blocked harmless words like "update" and could be bypassed. | Searches run on a **separate read-only connection** (`mode=ro` + `PRAGMA query_only`) with parameterised SQL, so they cannot change data. Only input shaped like a SQL command is refused and logged. |
| 7 | The "ML forecast" used hand-set numbers; nothing was learned. | `slot_prior` and `day_mult` are **learned from the last 4 weeks of bookings** and checked on the most recent week. The app shows the backtest error. The SDD formula `0.65×(slot_prior×day_mult) + 0.35×live_ratio + 0.08` is unchanged. |
| 8 | "MySQL InnoDB row locking" mixed up with SQLite. | Described accurately: SQLite `BEGIN IMMEDIATE` takes the database write lock, and the unique index is the final guarantee. Same behaviour, honest wording. |
| 9 | "NL2SQL" suggested an AI model. | Called a **rule-based NL2SQL parser** in the app and docs. |

**Kept from the SDD:** the three tiers, `ResourceDatabase.create_booking(...) → (bool, msg)`, `BEGIN IMMEDIATE` and `threading.RLock`, `idx_no_double_booking`, both audit triggers, the lab score (VRAM 40, panel 25, RAM 20, capacity 15), the forecast formula, and all **29 SDD test cases** (tc_db, tc_nl, tc_hw, tc_ml, tc_rbac). There are 9 new tests (tc_auth_01–03, tc_sec_01–04, tc_norm_01, tc_ml_04), **38 in total**.

**Database changes:** only additions. The app creates `facility_software` and `trg_bookings_valid_slot` if they're missing, and leaves existing tables and data alone. Practise on a copy first.

## What each role sees

| View | Student | Faculty | Administrator |
|---|---|---|---|
| Home | ✓ | ✓ | ✓ (dashboard) |
| Find a room (NL2SQL) | ✓ | ✓ | ✓ |
| Timetable & booking | Book; cancel own; others shown as "Booked" | Book; cancel own; sees who booked | Book; cancel any |
| My bookings | ✓ | ✓ | |
| Lab matcher & forecast | ✓ | ✓ | ✓ |
| All bookings + concurrency test | | | ✓ |
| Users (unlock, reset password, enable/disable) | | | ✓ |
| Audit & security log | | | ✓ |

## Demo script (about 4 minutes)

1. **Student:** sign in and set a new password. Search "lab with PyTorch free tomorrow at 10am" and point at the read-only, parameterised SQL. Double-click the result and book it.
2. **Faculty:** open the timetable to show who booked what. Then open Lab matcher & forecast and point at "trained on N days, backtest error ±X".
3. **Administrator:** All bookings, then **Race 8 threads** (1 confirmed, 7 rejected, 0 double-bookings). Search `DROP TABLE bookings; --` to show it being refused and logged. Then open the Audit & security log: the trigger rows are in one table and sign-ins and refusals in the other.
4. **Say this to the panel:** "We reviewed our own SDD and fixed four design flaws: authentication, normalisation, audit integrity and query safety."
