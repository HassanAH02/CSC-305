# smart_university.db: full sample database for v2.0

This database is built for Smart University Resource Optimizer v2.0 and uses exactly the app's schema. Apart from the six team members, every person in it is fictional.

## Files

| File | Use |
|---|---|
| `smart_university.db` | Ready to use. Put it next to `Smart_University_Resource_Optimizer.py`. |
| `smart_university.sql` | The same database as a SQL script (schema, data, indexes and triggers). Rebuild it with `sqlite3 smart_university.db < smart_university.sql` |
| `build_database.py` | The generator. Running `python build_database.py` makes a fresh copy with dates centred on the day you run it. |

## What's inside

| Table | Rows | Contents |
|---|---|---|
| users | 299 | 3 administrators, 30 faculty, 266 students (the 6 team members are included) |
| facilities | 26 | 25 active rooms in CCSIT buildings A–F (AI research labs, computer labs, study rooms, hardware workshops, lecture halls), plus 1 under renovation (`is_active = 0`) |
| facility_software | 133 | One row per installed package (normalised) |
| time_slots | 5 | 08:00–10:00 … 16:00–18:00 |
| bookings | ~2,970 | 8 weeks back and 3 weeks ahead. Sunday–Thursday mostly, with a few Saturdays and no Fridays. Busiest at 10:00–14:00; AI labs and senior-project rooms are the most popular. About 7% are cancelled, and some cancelled slots were later rebooked. |
| audit_logs | ~3,190 | Written by the real triggers (`trg_booking_insert_audit` / `trg_booking_cancel_audit`) in time order. No fake `booking_id = 0` rows. |
| login_sessions | ~4,350 | Sign-in sessions with device names and how each one ended |
| security_events | ~9,250 | Sign-ins and sign-outs, timeouts, ~430 failed attempts, 5 lockouts, password changes and resets, 63 rejected double bookings, 4 refused SQL-style searches |

Checks run after building: integrity OK, no foreign-key errors, 0 double bookings, audit log in time order. The app signs in and all its searches work. The forecast trains on the history (24 days of data, backtest error about ±7 points).

## Sign-in accounts

| Who | Username | Password |
|---|---|---|
| Administrator | `admin` (also `it.helpdesk`, `lab.supervisor`) | `Admin2026` |
| Team members (Student role) | `halhashim`, `talsugair`, `aalmaghshi`, `salsafwan`, `halajmi`, `malkhalb` | `Team2026` |
| Faculty (30) | for example `ralmarri`, `salamri`, `talkhalifa` | `Faculty2026` |
| Students (260) | for example `s2211637`, `s2211981`, `s2212098` | `Student2026` |

**Accounts set up for the demo:**
- `s2414229` and 11 other new students must choose a new password at first sign-in, which shows the forced-change screen.
- `s2434328` is **locked** after 5 failed attempts. Unlock it under Admin → Users.
- `s2434212` is **disabled** (a graduated student).

These passwords are for the demo only. Before real use, have everyone change theirs, or reset them with `--set-password`.
