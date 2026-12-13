# Full database

`smart_university.db` is the full sample campus for the app (SQLite, 46 tables, about 61,000 rows):
207 accounts, 103 courses, 1,380 registrations, 226 room bookings, grades and transcripts, fees and payments,
Blackboard content (assignments, quizzes, attendance), office hours and the sign-in history.

## Open the app with it

| Computer | Desktop app | Web version |
|---|---|---|
| Windows | double-click `start.bat` | `start.bat --web` |
| Mac / Linux | `./start.sh` | `./start.sh --web` |

The scripts copy this file to `database/my_university.db` the first time and open that copy, so
`smart_university.db` always stays clean. Delete `my_university.db` to start again from the full data.
Any SQLite tool (for example DB Browser for SQLite) can also open the file.

## Sign in

| Account | Username | Password |
|---|---|---|
| Administrator | `admin` | `Campus#2026` |
| Registrar | `registrar` | `Demo2026!` |
| Any sample instructor, staff member or student (e.g. `s2611001`) | their username | `Demo2026!` |

Sample users must choose a new password at their first sign-in. These are sample passwords:
change them before anyone else uses your copy.

## Make it again

The file is built from the app's own sample data. To rebuild it after the app changes:

```
python -m app --web --db new.db     # open http://127.0.0.1:8000, create the admin, keep "Add sample..." ticked
```
