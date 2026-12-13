# ARTI 303 — Programming for AI
**IAU | College of Computer Science and Information Technology**

**Computer Engineering Department**

Lab material for ARTI 303. Each folder contains a `README.md` and a notebook for students.

## Course overview

This lab teaching Python programming in the context of AI development — data handling, NumPy, Pandas, PyTorch, computer vision, NLP, sequential data, and modern AI tooling. No model training; the focus is on writing clean, reproducible, well-tested code that works with AI systems.

## Labs

| Lab | Topic | Week |
|---|---|---|
| [lab01](./lab01) | Building Your AI Development Environment | 1 |
| [lab02](./lab02) | Python 2 & Your First Module | 2 |
| [lab03](lab03.ipynb) | Environments, Project Structure & Reliable | 3 |

## ARTI 303 Final Project: Smart Campus Occupancy Intelligence

**Start here for the ARTI 303 final project: [`arti303_project/`](./arti303_project).**

An AI application (Sustainability topic) that detects whether a room is really in use from environmental sensors
(UCI Occupancy Detection dataset, CC BY 4.0), with a Streamlit app, and joins the result with the CSC 305 booking
system below to find ghost bookings and wasted energy.

| Deliverable | Link |
|---|---|
| Source code, `app.py`, modules, `requirements.txt`, config example, sample data, tests | [`arti303_project/`](./arti303_project) · [README and run steps](./arti303_project/README.md) |
| Project report (PDF) | [`arti303_project/docs/ARTI303_Project_Report.pdf`](./arti303_project/docs/ARTI303_Project_Report.pdf) |
| AI usage report | [`arti303_project/docs/AI_Usage_Report.md`](./arti303_project/docs/AI_Usage_Report.md) |
| Presentation (PPTX) | [`arti303_project/docs/ARTI303_Presentation.pptx`](./arti303_project/docs/ARTI303_Presentation.pptx) |

```
cd arti303_project
pip install -r requirements.txt
python scripts/run_pipeline.py     # data workflow + training + evaluation
streamlit run app.py               # Streamlit app
pytest                             # tests
```

Team (Group 5MA2, Team 6): Hassan Adnan ALHashim, Anas Almaghshi, Mishary Al-Khalb, Hilan Alajmi, Turki Al Sugair, Salman Al Safwan.

## Smart University Resource Optimizer (CSC 305, Group 5MA2 Team 6)

[![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://codespaces.new/HassanAH02/CSC-305?quickstart=1)

**Try it in your browser, no download:** click the badge above (or *Code > Codespaces > Create codespace*), wait for it to build, then open the **Desktop (app)** port (6080) from the *Ports* tab and click **Connect**. The app is already running there. Details in [.devcontainer/README.md](.devcontainer/README.md).

### Run the full app with the full database

The repository includes the full sample campus database, [database/smart_university.db](database/smart_university.db) (207 accounts, 103 courses, registrations, bookings, grades, fees, Blackboard content and sign-in history). To open the app with it, install Python 3.10 or newer, download the repository (*Code > Download ZIP*, or `git clone`), then:

| Computer | Desktop app | Web version (`pip install -e ".[web]"` first) |
|---|---|---|
| Windows | double-click `start.bat` | `start.bat --web` |
| Mac / Linux | `./start.sh` | `./start.sh --web` |

Sign in as `admin` with password `Campus#2026`, or as any sample user (for example `registrar` or the student `s2611001`) with `Demo2026!`. Your changes are saved in `database/my_university.db`; delete it to start again from the full data. More in [database/README.md](database/README.md).

**Host it for other people with Docker:** `docker compose up -d` starts the web version with its own PostgreSQL database on http://localhost:8000. The first visit creates the administrator and can add the same sample campus. Set `POSTGRES_PASSWORD` and `SURO_SECRET_KEY` in a `.env` file first.

### Download for Mac and Linux

**[Download the latest version](https://github.com/HassanAH02/CSC-305/releases/latest)**, then pick your file under *Assets*:

| Computer | File |
|---|---|
| Mac with Apple Silicon (M1 and newer) | `ResourceOptimizer-…-macos-arm64.dmg` |
| Mac with Intel | `ResourceOptimizer-…-macos-x86_64.dmg` |
| Ubuntu / Debian | `resource-optimizer_…_amd64.deb` |
| Other Linux | `resource-optimizer-…-linux-amd64.tar.gz` |

No Python needed. The Mac app isn't signed by Apple, so the first time you open it, go to **System Settings > Privacy & Security** and click **Open Anyway**. Install steps for each system are in [packaging/README.md](packaging/README.md).

A desktop and web app for booking university labs and study rooms: plain-English search (NL2SQL), conflict-free booking with role-based cancel rights, GPU/display hardware matching, peak-load forecasting and an SQL-trigger audit log. Python 3.10+; the desktop app uses the standard library only (Tkinter + SQLite), the web version adds Flask.

```
python -m app                  # open the desktop app (Windows, macOS, Linux)
python -m app --self-test      # headless 8-suite check
python -m app --db my.db       # use a specific database file
python -m app --web            # web version on http://127.0.0.1:8000 (pip install -e ".[web]" first)
python -m pytest               # full test suite (pip install -e ".[dev]" first)
```

After `pip install -e .` the app is also available as `smart-university-optimizer`. By default the database lives in `~/.smart_university_optimizer/optimizer.db` (override with `--db` or the `SURO_DB_PATH` environment variable). On Linux, `python3-tk` must be installed.

The desktop app has a light and a dark theme (toggle in the header or with Ctrl+D, Cmd+D on macOS), sidebar navigation (Ctrl+1 to Ctrl+9), a clickable room-by-slot timetable, CSV export for bookings, courses, search results and the audit log, and remembers your theme, window size and last page.

### Accounts and administration

The app now opens on a sign-in screen. On first launch it asks you to create the administrator account and can add sample rooms, accounts and bookings (sample accounts use the password `Demo2026!` and must change it at first sign-in).

* Passwords are stored as salted PBKDF2-SHA256 hashes (600,000 iterations), never in plain text. Five wrong passwords lock the account for 5 minutes (administrators can change this in the Security Center).
* Roles are Student, Faculty and Administrator. Students and Faculty can book and cancel their own bookings. Administrators also see the **Audit Log**, **Rooms**, **Users** and **Time Slots** pages.
* **Rooms**: add rooms, edit their hardware and software, close a room for booking, or delete one that was never booked.
* **Users**: create accounts, change roles, reset passwords (the user must pick a new one at next sign-in) and disable access. You can't remove the last administrator or your own admin rights.
* **Time slots**: add, edit, close or delete daily booking periods. Overlapping slots are rejected, and slots that already have bookings can be closed but not changed.
* Every sign-in and admin change is written to the audit log. Permission checks run in `app/accounts.py`, so they hold even outside the GUI.
* Databases from the earlier demo version are upgraded automatically; the first-run screen then lets you claim an existing username as administrator.

### Security Center: who signs in and out

![Security Center overview](docs/screenshots/security_overview.png)

Administrators get a **Security** page in the sidebar with six tabs:

* **Overview**: people signed in now, sign-ins today, failed attempts in the last 24 hours, locked accounts and open alerts, a 14-day chart of sign-ins vs failed attempts, the busiest sign-in hours, the latest alerts and 2-step adoption.
* **Signed in now**: every open session with its device, sign-in time, how long it has lasted and when it was last active (updates every 30 seconds). **Sign out selected** ends someone's session; their app returns to the sign-in screen within a minute.
* **Sign-in history**: every session with sign-in time, sign-out time, duration, how it ended (signed out, timed out, closed the app, connection lost, signed out by admin, expired) and the device. Search by name, username or device; filter by today, 7 days, 30 days or all time; export to CSV.
* **Security events**: every sign-in, failed attempt, lockout, unlock, password change or reset and 2-step change, colour-coded by severity.
* **Alerts**: raised automatically for password guessing (3 failures in 10 minutes), locked accounts, username guessing (5 unknown usernames in 10 minutes), a sign-in right after failures, a new device, an administrator signing in between midnight and 5 AM, the same account on two devices, a disabled account used with the right password, and recovery codes being used. Mark them reviewed, unlock the account, or jump to the user's activity.
* **Policy**: idle sign-out time (default 15 minutes), longest session, failed attempts before lockout and lockout length, minimum password length, upper/lower-case and symbol rules, blocking reuse of the last N passwords, and password expiry.

![Sign-in history](docs/screenshots/security_history.png)

For everyone:

* **My account** (top bar) shows your 2-step status, when your password was last changed, where you're signed in (with *Sign out everywhere else*) and your recent sign-in activity, including failed attempts.
* **2-step verification**: scan the QR code with Google or Microsoft Authenticator, Authy or 1Password (or type the key), confirm a code and your password, and save the 8 one-time recovery codes. Sign-in then asks for the 6-digit code. Administrators can reset it for someone who lost their phone (Users > Security).
* **Automatic sign-out**: after the idle time a banner warns you a minute before, then the app signs you out and says why on the sign-in screen.
* After you sign in, a message tells you when and on which device you last signed in, and warns you if there were failed attempts on your account since.
* New passwords show a strength meter, and common passwords (`Password1`, `Welcome1`...) or passwords containing your name or username are refused.
* The Users page shows who is locked and who uses 2-step, with **Unlock**, **Sign out everywhere**, **Reset 2-step** and **View sign-in activity**.
* AI Search can never read password, 2-step or session data.

The sample data includes a month of realistic sign-in history for the sample accounts and a few incidents to explore (a password-guessing attack that locked an account, someone trying `admin` and `root` at night, a sign-in from a new device). Your own administrator account starts with a clean history.

![2-step verification setup](docs/screenshots/security_two_step.png)

### Sign-up, promotions and the Dr./teacher portal

![Teaching portal overview](docs/screenshots/teacher_overview.png)

**Create your own account.** The sign-in screen has *New here? Create an account*. Pick Student or Faculty (Dr./Teacher) and enter your full name, university ID, university email, a username and a password.

* **One account per person**: each university ID and each email can belong to only one account (checked on sign-up and enforced by unique indexes in the database). The sample students already carry their ID, so they can't sign up twice.
![Create your account](docs/screenshots/sign_up.png)

* Student accounts work straight away. Faculty sign-ups wait for an administrator, who approves or rejects them on **Sign-ups & Offers > Sign-up requests** (an alert is raised for each one).
* Administrators can turn sign-up off, turn faculty sign-up off, or change the allowed email domains (default `iau.edu.sa`) in **Sign-ups & Offers > Sign-up settings**.

**Promotions need the person's consent.** On the **Users** page, select someone and click **★ Promote** to offer a higher role (Student to Faculty or Administrator, Faculty to Administrator), with an optional message and an expiry (default 14 days). Nothing changes until that person accepts: they see the offer when they open the app (and a **★ Offer** button in the top bar) and accept with their password, or decline. Administrators can follow and withdraw offers on **Sign-ups & Offers > Promotion offers**. Raising someone's role from the Edit form is refused; lowering a role still works there.

![Promotion offer](docs/screenshots/offer_dialog.png)

**Teaching portal (Faculty).** Faculty get **My teaching** in the sidebar:

* **Overview**: sections and students this term, teaching and office hours per week, the next class, this week's classes and the teacher's profile (title, department, office, email, phone; *Edit profile*).
* **Sections & class lists**: every section with its schedule, room and registered/seats; select one for the class list (university ID, name, program, email) and export it to CSV.
* **Weekly schedule**: a Sunday-to-Thursday calendar of classes (purple) and office hours (green).
* **Office hours**: add, edit or delete office hours (in person, online or both). They can't overlap each other or the teacher's own classes.
* **Faculty directory**: every teacher's department, office, email, courses this term and office hours.

Administrators get the same portal for any teacher they pick, plus *Assign a section* and *Remove from section*. Students see the **Faculty** page as the directory, limited to their own teachers by default.

![Weekly schedule](docs/screenshots/teacher_schedule.png)

For developers: the teacher role is `Faculty` (`app.accounts.TEACHER_ROLE`). `course_instructors` links faculty accounts to sections (filled from the Blackboard instructor names, editable by admins) and `TeachingService.teaches(user_id, course_id)` / `sections(user_id)` in `app/teaching.py` are the checks other modules should use. New columns on `users`: `email`, `university_id`, `title`, `department`, `office`, `phone`, `signup_status`, `created_at`; new tables `role_offers`, `course_instructors` and `office_hours`.

### Student Records: registration, transcript, fees and exams (like the IAU student system)

![Student Records: registration with seats and waitlists](docs/screenshots/records_registration.png)

A **Student Records** page in the sidebar is the registrar's system (`app/sis.py`, screens in `app/sis_gui.py`). What you see depends on who signs in:

**Students**

* **Overview**: cumulative GPA, academic standing, credits earned and this term's credits against your limit, balance due, holds that block registration, your next final exams, the registration calendar of each term and notifications (a seat opened, a request was decided, a grade was published, a payment arrived).
* **Registration**: every section of the term with its schedule, room, instructor, **seats left** and **waitlist**. *Add course* checks the registration period, holds, prerequisites, clashes with your timetable and your credit limit (21, 14 on academic warning, 24 with an approved overload). A full section puts you on its **waitlist**; when someone drops, or the registrar adds seats, the first student who still fits is registered automatically and notified. You can drop freely during *Registration* and *Add / drop*; after that the button becomes **Withdraw (W)** until the withdrawal deadline. The Study Planner's auto-registration follows the same rules.
* **Transcript**: every term with its courses, grades, points, **term GPA**, **cumulative GPA** and standing, on the Saudi 5-point scale (A+ 5.0, A 4.75, B+ 4.5, B 4.0, C+ 3.5, C 3.0, D+ 2.5, D 2.0, F 1.0). W and IP don't count; a repeated course counts its latest grade. Standing: Excellent (4.5+), Very good (3.75+), Good (2.75+), Pass (2.0+), **Academic warning** below 2.0; three warnings in a row put an academic hold on registration. A term GPA of 4.5+ with 12+ credits makes the honours list. *Open printable transcript* opens it in your browser to print or save as PDF.
* **Degree audit**: your official study plan grouped into University requirements, Mathematics and science, College requirements, Major requirements, Major electives and Co-op / graduation project, with each course done, in progress or remaining, the percentage complete and the expected graduation term.
* **Fees** (simulated, no money moves): tuition by fee category (government sponsored: no tuition; self-funded parallel program: SAR 1,100 per credit hour; international scholarship: covered), the student services fee and lab fees, recalculated when you add or drop in the add / drop week. Pay by Mada, Visa / Mastercard (the card is checked and only the last 4 digits are kept; try `4111 1111 1111 1111`), Apple Pay, SADAD or bank transfer and get a receipt number. An unpaid balance after the due date is a **financial hold**.
* **Requests**: absence excuse, make-up exam and grade appeal go to the course instructor; course withdrawal, term withdrawal, credit overload, change of program, exam conflict and official transcript go to the registrar. Attach a document, follow the status, cancel while it waits. Approved withdrawals give a W at once, an overload raises the limit to 24 and a change of program switches your study plan.
* **Exams**: your final exam timetable with dates, times and rooms.

**Instructors (Dr. / teacher accounts)**

* **Final grades**: your sections and class lists. Type a total out of 100 (the letter follows the scale) or a grade such as DN (denied for absence) or IC, or **Import from LMS** to take the totals from a gradebook, then **Submit to registrar**. Published grades can only be changed by the registrar (after a grade appeal).
* **Requests to review**: the absence excuses, make-up exams and grade appeals of your own students, to approve or reject with a note.
* **Exams**: the final exams of your courses.

**Registrar** (the `registrar` account and administrators)

* Pick any student at the top to see and act on their registration (no period or prerequisite limits), transcript, audit, fees (add a charge, fine, waiver or refund, change the fee category) and requests; a list of every student with a balance, overdue first.
* **Grades**: the grade status of every section (not started, entered, submitted, published). **Publish** makes grades visible, updates GPAs, notifies students and feeds passed courses into the Study Planner's prerequisites.
* **Inbox**: every request, with approve / reject.
* **Exams**: **Generate timetable** places every course's final exam in the exam weeks (Sunday to Thursday, three sittings a day) so no student has two exams at once and as few as possible have two in a day, in rooms with enough seats; move an exam (clashes are reported), publish or hide it.
* **Calendar & seats**: the dates of registration, add / drop, withdrawal, final exams and grade submission for each term (defaults follow the term dates), and the sections that are full or have a waitlist. *Set seats…* on the Registration tab changes a section's limit.

The sample campus gets a full record: every student's past terms with grades (a few repeated or withdrawn courses and three students on academic warning), fee categories, charges and payments for every term (some overdue, with late fees), early registration for next term with full sections and waitlists, draft and submitted grades in some sections, about 25 requests waiting or decided, and a published final exam timetable. An LMS gradebook can supply final totals through `app.sis.register_grade_source(name, fn)` or a module `app/lms.py` with `final_totals(db, course_id)`. AI Search never reads grades, fees, payments or requests. The tables are also in `schema/schema_mysql.sql`.

![Transcript](docs/screenshots/records_transcript.png)
![Degree audit, dark mode](docs/screenshots/records_degree_audit_dark.png)
![Fees and payments](docs/screenshots/records_fees.png)
![Registrar: requests inbox](docs/screenshots/records_requests_inbox.png)
![Registrar: final exam timetable](docs/screenshots/records_exams.png)

### Blackboard courses and the two-term calendar

The university year has two terms, **First Semester** (late August to early January) and **Second Semester** (mid January to the end of May). Classes run Sunday to Thursday.

* **Courses & Terms** page (everyone): switch between the two terms, search every course section with its instructor, class size, room and meeting times, and see any room's week, with class slots and the slots that stay open for study. Double-click a *Study* cell to book it on the timetable.
* **Blackboard Learn connector** (`app/blackboard.py`): imports the terms, courses, instructors and class sizes through the Blackboard Learn REST API (OAuth 2 client credentials, paged `/learn/api/public/v3/courses`, `/v1/terms` and `/v1/courses/{id}/users`). Administrators press **Sync with Blackboard**, pick *Live Blackboard Learn server* and enter the address (`https://…`), the REST application key and the secret. The address and key are remembered; the secret is never saved (it can also come from `BLACKBOARD_APP_SECRET`). The Blackboard admin must register the application key on the server and give its integration user read access to courses, terms and memberships.
* Without a server the same connector reads a built-in **sample catalogue** with every course of the CCSIT study plans (CS, AI, CIS and Cybersecurity) for both terms, which is also loaded with the first-run sample data.
* **Every room gets courses.** After each sync the scheduler places every section in a room that fits it (GPU courses in AI labs, hardware courses in the workshop, seminars in study rooms, enough seats), makes sure each open room teaches at least one course, never gives an instructor two classes at once, and keeps at least 40% of each lab's week and 80% of each study room's week **free for study bookings**. Existing study bookings keep their slots. **Rebuild schedule** re-runs it for the selected term and **Term dates** changes a term's dates.
* The **Timetable** shows classes in purple with the course code, and the term and week for the chosen day. A booking on a class slot is refused ("Class in session"); every green cell can be booked for study. Outside the two terms all rooms are open for study.
* The Dashboard counts today's classes and lists them in today's schedule.

![Courses & Terms](docs/screenshots/courses_terms.png)

### Study Planner: AI course registration and a plan for every year

The **Study Planner** page is an AI academic advisor built on the official CCSIT study plans (`app/study_plans.py`, all course titles in English):

| Program | Credits | Notes |
|---|---|---|
| BSc in Computer Science (CS) | 128 | 3 electives |
| BSc in Artificial Intelligence (AI) | 125 | summer co-op (ARTI 333), 2 electives |
| BSc in Computer Information Systems (CIS) | 129 | summer co-op (CIS 333), 3 electives |
| BSc in Cybersecurity (CYS) | 127 | summer co-op (CYS 444), 2 electives from an 11-course list |

Year 1 is the same for every program (COMP 108, ARAB 182, MATH 104, ENGL 101, CIS 105, then ENGL 102, ISLM 181, MATH 109, ARTI 106, CYS 107). Each student picks their program on the page.

* **Ask the advisor** in plain English: "Sign me up for all courses I can take", "Register me for Calculus and Data Structure", "Register my plan", "Drop MATH 232", "What do I need for Software Engineering?", "Plan my years". It understands course codes (`csc231`, `MATH 109`), official titles and common short names (math, calculus, stats, OOP, ML, databases, crypto).
* **Automatic registration.** Pick courses (or let the advisor pick your semester of the plan, or everything you can take) and press **Auto-register**. It checks every prerequisite (for example MATH 104 General Mathematics before MATH 109 Calculus), and searches all sections for a timetable with no clashes (including courses you are already registered for), free seats and at most your credit limit (3 to 24, default 21). Anything it can't register comes back with the reason: missing prerequisite, other semester, full, clash, credit limit, or an elective slot that needs a real elective course. Courses registered in the First Semester count for Second Semester registration.
* **Study plan until graduation.** A student who is on track gets exactly the official plan, semester by semester (including the summer co-op). A student who is behind catches up: courses are never planned earlier than the official plan puts them, prerequisites always come first, and late courses and the ones that open the longest prerequisite chains go first. Export the plan to CSV or press **Register this term's plan**.
* **Prerequisites.** Each course lists what it needs and what it opens, with a full prerequisite tree, contact hours, and what you have passed (mark courses as passed on this view). Elective courses you pass fill your elective slots.
* The sample Blackboard catalogue now offers every course of the four plans, and the timetable keeps each plan semester clash-free so a cohort can take its whole semester together.
* A few entries in the published plans can't be applied literally and are shown as notes on the course: ARTI 406 and ARTI 407 are each used for two AI courses (Deep Learning and Graduation Project Implementation are shown as ARTI 406D and ARTI 407P), and some prerequisites name courses that are not in that program (CS 444, ARTI 309, CIS 512, CIS 426) or come later in the plan (ARTI 308 needing ARTI 406).
* Programs, registrations and passed courses are stored in the `student_programs`, `registrations` and `completed_courses` tables (also in the MySQL schema), and every registration, drop and change is written to the audit log.

![Study Planner, auto-registration](docs/screenshots/planner_register.png)
![Study plan until graduation](docs/screenshots/planner_plan.png)
![Prerequisite tree, dark mode](docs/screenshots/planner_prereq.png)

### AI Search and a populated campus

**AI Search** now understands questions about people, courses and schedules, not only rooms. Ask things like:

* "Who in math?" or "Who is in MATH 104?" (instructors first, then the registered students)
* "Who teaches databases?", "Students in ARTI 303", "Cybersecurity students in year 3"
* "How many students are in each program?", "How many students in AI courses?"
* "When does MATH 104 meet?", "Classes in LAB-A101 on Sunday", "What does Omar Aldossary teach?"
* "Bookings today", "Cancelled bookings this week", "Busiest rooms", "My classes", "My bookings"
* The room questions still work: "Labs with at least 16GB VRAM and IPS displays", "Which rooms are free at 10:00?"

The built-in engine (`app/nl2sql.py`) works offline. It recognises subjects (math, AI, networks, databases...), course codes (`CS 444`, `math104`, `AI 303` for ARTI 303), room codes, people's names, weekdays, dates and counting questions, and only looks in the other term when nothing matches this term. All values travel as SQL parameters. A question it can't place now gets a clear "I couldn't match ..." answer with suggestions you can double-click, instead of the full room list.

**Optional Claude mode** (`app/llm_sql.py`): press **AI engine settings** on the page and paste an Anthropic API key (or set `ANTHROPIC_API_KEY`), and install the SDK with `pip install -e ".[ai]"`. Questions then go to Claude (`claude-opus-5-5`) with the database schema; the SQL it writes must be a single SELECT that touches no password data, and it still goes through the database's read-only guard. If Claude is unreachable the built-in engine answers.

**A campus full of users.** The sample data (`app/population.py`) now adds about 185 students across CS, AI, CIS and CYS in years 1 to 4 (student IDs like `s2611001`), an account for every instructor in the course catalogue plus registrar, help desk and lab supervisor accounts, each student's passed courses with grades, clash-free registrations for the current term, recent sign-ins, and about 250 study-room and lab bookings over the last three weeks and the next ten days (some cancelled). A sample database made by an earlier version gets this population the next time the app starts. All sample accounts use the password `Demo2026!` and none of them is an administrator.

![AI Search: who in math](docs/screenshots/search_people.png)

### Campus map

The **Campus Map** page is an in-app wayfinding map of the CCSIT building, laid out like the [IAU CCSIT wayfinding map](https://wayfinding-map.com/map):

* Detailed floor plans for floors 1, 2 and 3 with every wing (Laboratories 1 to 4, Administrative Affairs, College Administration, Computer Information Systems, Computer Science, Computer Engineering, Networks & Communications), the atrium, halls, restrooms, stairs, elevators, entrances, food court, cafe and prayer room. Restricted areas on floor 3 are shown as outlines.
* Zoom (buttons or mouse wheel), drag to pan, re-centre, and a floor switcher.
* Side panel with search (room codes, lab names, places, wings), the nearest restroom, prayer room, food and cafe from the main entrance, and step-by-step directions drawn on the map, with a step-free (elevator) option.
* Every room has a number shown on the map when you zoom in: labs are `LA` + floor + number (`LA104`), other rooms `G` + floor + number (`G212`). Rooms are numbered wing by wing, from the atrium outwards, and the numbers are searchable.
* Bookable rooms are highlighted and placed by their booking code: the digit is the floor, and labs go to a Laboratories wing (`LAB-B201` sits in `LA204`, Laboratories 4, floor 2). Select one to see its details and press **Book this room**.
* **Open web map** still opens the full web map; point it elsewhere with `SURO_MAP_URL` or `map_url` in the settings file.

The floor plans are a schematic drawn after the web map (`app/campus_plan.py`); use the web map for exact room-level positions.

![Campus map, first floor](docs/screenshots/map_floor1.png)
![Campus map, second floor](docs/screenshots/map_floor2.png)
![Campus map, third floor](docs/screenshots/map_floor3.png)

### Web version (browser and phone)

![Web dashboard](docs/screenshots/web_dashboard.png)

The whole app also runs as a website, so students, teachers and administrators can use it from any browser or phone without installing anything. It uses the same services and the same database as the desktop app, so both can run side by side.

**Run it on your computer (Windows, macOS or Linux):**

```
pip install -e ".[web]"          # Flask + waitress, once
python -m app --web              # then open http://127.0.0.1:8000
```

The first visit asks you to create the administrator account and can add the sample campus (rooms, courses, about 200 students and teachers, bookings). Everyone else signs in with the accounts the administrator creates. To let other devices on your network (your phone, classmates) open it, run `python -m app --web --host 0.0.0.0` and browse to `http://<your-computer's-IP>:8000`. Other options: `--port 8080`, `--db my.db`, `--threads 16`.

**Pages:** sign-in with 2-step verification, dashboard (bookings, today's classes, AI room-demand forecast, notifications), Book a room (hardware matcher with one-click free slots), Timetable (every room by slot, click a free slot to book), Courses, Study planner (registration, plan to graduation, passed courses, advisor chat), AI search, Campus map (floor plans, search, nearest places and directions), My account (e-mail, language, 2-step setup with QR code, sessions), and for administrators Users, Rooms, Time slots, All bookings, Audit log and the Security Center.

* **Phones and tablets:** the layout adapts to small screens with a slide-out menu and a bottom bar; it can be added to the home screen.
* **Arabic and English:** the ع / EN button (or the browser's language) switches the interface, with a full right-to-left layout in Arabic. Messages that come from the back-end services are still in English.
* **Dark and light themes**, remembered per browser.
* **Notifications:** booking confirmations, a booking cancelled by an administrator, registration changes, role changes, password resets and Security Center alerts appear under the bell. Users who add an e-mail address in *My account* can get them by e-mail too.
* **Security:** the same accounts, lockout, password policy and 2-step verification as the desktop app; every web sign-in shows up in the Security Center with its browser and IP address, administrators can sign a web session out, and the idle-timeout policy signs inactive browsers out. Forms are protected against CSRF, cookies are HttpOnly and SameSite, and pages send strict security headers.

**PostgreSQL instead of the SQLite file.** For many users, run the app on a PostgreSQL server; the tables are created on first start:

```
pip install -e ".[web,postgres]"
python -m app --web --db postgresql://user:password@localhost:5432/university
```

`app/dbcompat.py` lets every existing service run unchanged on PostgreSQL by translating the SQLite statements, and the whole test suite runs against PostgreSQL in CI. `SURO_DB_URL` can hold the URL instead of `--db`. The desktop app accepts the same URL.

**Settings for a real server** (environment variables):

| Variable | Use |
|---|---|
| `SURO_SECRET_KEY` | Long random string that signs the session cookies (otherwise one is generated in `~/.smart_university_optimizer/web_secret.key`) |
| `SURO_SECURE_COOKIES=1` | Send cookies over HTTPS only (set it when the site runs behind HTTPS) |
| `SURO_DB_URL` | Database file or `postgresql://` URL |
| `SURO_SMTP_HOST`, `SURO_SMTP_PORT`, `SURO_SMTP_USER`, `SURO_SMTP_PASSWORD`, `SURO_SMTP_FROM` | Outgoing e-mail for notifications (STARTTLS on 587 by default, `SURO_SMTP_SSL=1` for 465). Without them, notifications stay in the app |
| `SURO_PUBLIC_URL` | The site's address, used for links in e-mails |
| `ANTHROPIC_API_KEY` | Optional: lets AI search use Claude |

Run one web process (it can use many threads with `--threads`); the 2-step sign-in step is held in that process's memory.

**Adding pages.** Each page group is a small Flask blueprint in `app/web/views/` with a `register(app)` function that adds its routes and its menu entry (`NavItem`: label, icon, menu section, which roles see it). New features such as an LMS, student records or a teacher portal add their own module the same way and list it in `EXTRA_MODULES` in `app/web/__init__.py` (or the `SURO_WEB_MODULES` environment variable); the menu, sign-in check, roles, CSRF, translations and notifications come for free. See the docstring in `app/web/core.py`.

![Arabic, dark mode](docs/screenshots/web_arabic_dark.png)
![Study planner](docs/screenshots/web_planner.png)
![Phone](docs/screenshots/web_mobile.png)

![Dashboard](docs/screenshots/light_dashboard.png)
![Timetable, dark mode](docs/screenshots/dark_timetable.png)

| Path | Contents |
|---|---|
| `app/database.py` | SQLite schema, triggers, ACID booking and cancel (MySQL reference DDL too) |
| `app/nl2sql.py`, `app/llm_sql.py` | Natural language to parameterized SQL (people, courses, schedules, bookings, rooms) with guardrails, and the optional Claude engine |
| `app/population.py` | Sample campus: students, faculty, transcripts, registrations and bookings |
| `app/matcher.py` | Hardware matcher and peak-utilization forecaster |
| `app/accounts.py`, `app/security.py` | Sign-in, password hashing and policy, 2-step verification (TOTP), roles, and admin management of rooms, users and time slots |
| `app/academics.py`, `app/blackboard.py`, `app/courses_gui.py` | Two-term calendar, course timetable scheduler, Blackboard Learn connector and the Courses & Terms page |
| `app/study_plans.py`, `app/advisor.py`, `app/planner_gui.py` | Official CCSIT study plans (CS, AI, CIS, CYS), AI advisor: prerequisites, automatic clash-free registration, year-by-year plan, plain-English requests, and the Study Planner page |
| `app/campus_map.py`, `app/campus_plan.py` | Campus Map page and the floor plans, search and routing behind it |
| `app/admin_gui.py` | Sign-in / first-run screen (with the 2-step code step) and the admin pages |
| `app/people.py`, `app/people_gui.py` | Self sign-up (one account per person), faculty sign-up approval, promotion offers that need the person's consent, profiles, and the Sign-ups & Offers page |
| `app/teaching.py`, `app/teaching_gui.py` | Dr./teacher portal: sections, class lists, weekly schedule, office hours, section assignment and the faculty directory |
| `app/sessions.py`, `app/security_gui.py` | Security Center: sessions, sign-in/sign-out history, security events, alerts, policy, My account window and idle sign-out |
| `app/qrcode.py`, `app/security_seed.py` | QR code generator for 2-step setup, and the sample sign-in history |
| `app/gui.py` | Desktop GUI: sidebar app with dashboard, visual timetable, bookings, AI search, matcher, forecast and audit log; dark/light theme |
| `app/web/` | Web version: Flask app, pages (`views/`), templates, CSS/JS, English/Arabic text |
| `app/dbcompat.py` | PostgreSQL support behind the sqlite3 interface |
| `app/notifications.py` | In-app notifications, e-mail delivery and user preferences |
| `app/selftest.py`, `tests/` | Self-test suite and unit tests (run in CI on Windows, macOS and Linux) |
| `schema/schema_mysql.sql` | MySQL 8 production DDL |
| `docs/diagrams/` | PlantUML ER, use-case, class and sequence diagrams |

## How to use this repo

**Students** — your instructor will share the link to the relevant lab folder each week. Clone or download that folder, follow the `README.md` inside it, and submit via your own repository as instructed.

---

Maintained by [hindalzahrani10](https://github.com/hindalzahrani10)
  