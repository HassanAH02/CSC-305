# Test accounts

Accounts for teammates testing the app (desktop and web version). All of these are **sample data only**. Never reuse these passwords on a real install.

## 1. First launch: create the administrator

A fresh install has no accounts. On first launch the app shows **"Welcome! Let's set things up"**:

1. Create the administrator. Suggested values for the team so we all test the same way:

   | Field | Value |
   |---|---|
   | Full name | `Test Administrator` |
   | Username | `admin` |
   | Password | `Campus#2026` |

2. Leave **"Add sample rooms, accounts and bookings"** ticked. This loads everything below.

Password rules: at least 8 characters with a letter and a number, not a common password, and must not contain your name or username.

To start over, delete the database file (`~/.smart_university_optimizer/optimizer.db`) or point the app at a new one with `SURO_DB_PATH=/path/to/test.db`.

## 2. Sample accounts

**Every sample account uses the password `Demo2026!`** and must choose a new password at first sign-in. None of them is an administrator.

### Staff

| Username | Name | What to test |
|---|---|---|
| `registrar` | Registrar Office (CCSIT) | Registrar powers in the SIS: registration periods, seat limits, approving student requests, submitting and publishing grades, fees |
| `it.helpdesk` | IT Help Desk (CCSIT) | Staff (Faculty role) view, room bookings |
| `lab.supervisor` | Eng. Mohammed Alyami | Staff (Faculty role) view, lab bookings |
| `dr_advisor` | Course Instructor / Advisor | Faculty view |

### Instructors (Faculty)

Each one teaches real sections in the current term, so they have rosters, Blackboard course pages, coursework, grading, attendance (QR check-in) and office hours.

| Username | Name | Sample courses |
|---|---|---|
| `halsubaie` | Eng. Huda Alsubaie | CSC 305, ARTI 310, CYS 305 |
| `nalqahtani` | Dr. Noura Alqahtani | ARTI 303, CIS 311, CYS 107 |
| `aalanazi` | Eng. Ahmed Alanazi | CSC 401, CSC 403, CYS 453 |
| `aalbuainain` | Dr. Amal Albuainain | CSC 331, CSC 236, CYS 209 |
| `falharbi` | Dr. Faisal Alharbi | CIS 304, ARTI 308, CYS 403 |
| `kalotaibi` | Dr. Khalid Alotaibi | CSC 237, ARTI 309, CYS 302 |
| `lalghamdi` | Dr. Lama Alghamdi | CIS 302, CYS 401, MATH 306 |
| `malshehri` | Dr. Majed Alshehri | CSC 231, CSC 404, CYS 406 |
| `oaldossary` | Dr. Omar Aldossary | ARTI 406, ARTI 407, CYS 301 |
| `ralshammari` | Dr. Reem Alshammari | CSC 301, CSC 402, CIS 401 |
| `salzahrani` | Dr. Sara Alzahrani | CSC 401, CIS 308, CYS 404 |
| `yalmutairi` | Dr. Yousef Almutairi | CIS 401, CIS 426, ARTI 401 |

### Team accounts (no data attached)

When samples are loaded through the first-run screen these are plain accounts with no courses or registrations. Useful for testing an empty account.

| Username | Role |
|---|---|
| `halhashim`, `aalmaghshi`, `malkhalb`, `halajmi`, `dr_advisor` | Faculty |
| `talsugair`, `salsafwan` | Student |

### Students (186 accounts)

Usernames follow `s` + entry year (2 digits) + program digit + study year + number:

* Program digit: **1 = CS, 2 = AI, 3 = CIS, 4 = CYS**
* Study year: 1 to 4

Each student has a transcript (passed courses with grades), clash-free registrations for the current term, coursework, and bookings.

| Example username | Program | Year |
|---|---|---|
| `s2611001` | CS | 1st year |
| `s2621001` | AI | 1st year |
| `s2512001` | CS | 2nd year |
| `s2522001` | AI | 2nd year |
| `s2413001` | CS | 3rd year |
| `s2433001` | CIS | 3rd year |
| `s2314001` | CS | 4th year (senior, graduation project) |
| `s2344001` | CYS | 4th year |

Ranges in the 2026/27 term: `s2314001`–`s2344008` (year 4), `s2413001`–`s2443010` (year 3), `s2512001`–`s2542010` (year 2), `s2611001`–`s2641012` (year 1). The entry-year digits follow the academic year, so in a later academic year they shift by one. The admin **Users** page always shows the current list.

## 3. 2-step verification

No sample account has 2-step verification turned on. To test it, sign in as any account, open the **Security Center**, and turn on 2-step verification with an authenticator app (Google Authenticator, Microsoft Authenticator, etc.). Keep the recovery codes it shows. An administrator can reset a user's password and 2-step from the **Users** page.

## 4. Suggested test pass

1. `admin`: Rooms, Users (reset a password, lock/unlock), time slots, account requests, Security Center alerts.
2. `registrar`: SIS periods, seat limits, student requests, grade submission and publishing.
3. `halsubaie`: CSC 305 roster, course content, assignments and quizzes, grading, attendance, office hours.
4. `s2611001` (and a senior like `s2314001`): timetable, registration and study planner, coursework and quizzes, grades, bookings, campus map.
5. Sign-up: create a new account from the sign-in screen, then approve it as `admin`.
6. Wrong-password lockout: enter a wrong password several times for one student, then check the Security Center as `admin`.
