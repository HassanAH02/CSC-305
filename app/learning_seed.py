"""Sample learning content for the demo campus.

Gives every course section of the current term a lived-in course page:
a syllabus and a lecture PDF for every week taught so far, announcements,
discussion threads with student replies, assignments (graded ones with
feedback, one open now and a project due soon), quizzes and a midterm with
marked attempts, a quiz open right now, a scheduled final exam and a full
attendance record for every class held so far.

Everything comes from a fixed seed, so every machine gets the same data, and
``seed_learning`` does nothing when learning content already exists.
"""

from __future__ import annotations

import datetime
import json
import random
import secrets
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .learning import LearningService, fmt_ts

# ---------------------------------------------------------------------------
# Subject banks: weekly lecture topics and quiz questions per subject area.
# Question tuple: (kind, prompt, choices, answer index / "True"/"False" / model answer)
# ---------------------------------------------------------------------------
BANKS: Dict[str, Dict[str, Any]] = {
    "programming": {
        "topics": ["Course introduction and tools", "Variables, types and expressions", "Control flow",
                   "Functions and scope", "Arrays and lists", "Strings and text processing", "Recursion",
                   "Object-oriented design", "Inheritance and polymorphism", "Exceptions and testing",
                   "Files and streams", "Searching and sorting", "Complexity and Big-O", "Data structures review",
                   "Final review"],
        "questions": [
            ("MCQ", "What is the time complexity of binary search on a sorted array?",
             ["O(n)", "O(log n)", "O(n log n)", "O(1)"], 1),
            ("MCQ", "Which keyword creates a subclass in Java?", ["implements", "extends", "inherits", "super"], 1),
            ("TF", "A recursive function must have a base case to stop.", None, "True"),
            ("MCQ", "Which data structure works first-in, first-out?", ["Stack", "Queue", "Tree", "Heap"], 1),
            ("TF", "In Python, lists are immutable.", None, "False"),
            ("MCQ", "What does 'encapsulation' mean?",
             ["Hiding internal state behind methods", "Running code in parallel", "Copying objects", "Sorting data"], 0),
            ("Short", "Name the sorting algorithm that repeatedly swaps adjacent out-of-order elements.", None,
             "bubble sort"),
        ],
    },
    "ai": {
        "topics": ["What is AI? History and agents", "Python for AI: NumPy and pandas", "Search: BFS, DFS, A*",
                   "Knowledge representation", "Probability and Bayes' rule", "Supervised learning",
                   "Linear and logistic regression", "Decision trees and ensembles", "Model evaluation",
                   "Neural networks", "Convolutional networks", "Sequence models and transformers",
                   "Unsupervised learning", "Ethics and responsible AI", "Final review"],
        "questions": [
            ("MCQ", "Which algorithm uses a heuristic to guide search?", ["BFS", "DFS", "A*", "Uniform cost"], 2),
            ("TF", "Overfitting means the model does well on training data but poorly on new data.", None, "True"),
            ("MCQ", "Which metric is best for a very imbalanced classification problem?",
             ["Accuracy", "F1-score", "Mean squared error", "R squared"], 1),
            ("MCQ", "What does a ReLU activation output for a negative input?", ["The input", "0", "1", "-1"], 1),
            ("TF", "K-means is a supervised learning algorithm.", None, "False"),
            ("MCQ", "Which library is mainly used for data frames in Python?",
             ["NumPy", "pandas", "Matplotlib", "Flask"], 1),
            ("Short", "What is the name of the technique that splits data into k folds to validate a model?", None,
             "cross validation"),
        ],
    },
    "systems": {
        "topics": ["Introduction to information systems", "Business processes", "Requirements gathering",
                   "Use cases and user stories", "Data modelling and ER diagrams", "Normalisation", "SQL basics",
                   "Advanced SQL and views", "System design and UML", "User interface design",
                   "Project management", "Testing and quality", "Deployment and maintenance",
                   "Enterprise systems and ERP", "Final review"],
        "questions": [
            ("MCQ", "Which normal form removes partial dependencies?", ["1NF", "2NF", "3NF", "BCNF"], 1),
            ("MCQ", "Which SQL clause filters groups after aggregation?", ["WHERE", "GROUP BY", "HAVING", "ORDER BY"], 2),
            ("TF", "A primary key can contain NULL values.", None, "False"),
            ("MCQ", "In UML, which diagram shows the order of messages between objects?",
             ["Class diagram", "Sequence diagram", "Use case diagram", "Deployment diagram"], 1),
            ("TF", "A foreign key references the primary key of another table.", None, "True"),
            ("MCQ", "Which methodology delivers work in short sprints?", ["Waterfall", "Agile Scrum", "V-model", "Spiral"], 1),
            ("Short", "What does the 'S' in SQL stand for?", None, "structured"),
        ],
    },
    "security": {
        "topics": ["Security goals: the CIA triad", "Threats, attacks and attackers", "Cryptography basics",
                   "Symmetric encryption", "Public-key cryptography", "Hashing and digital signatures",
                   "Authentication and passwords", "Access control", "Network security and firewalls",
                   "Web application security", "Malware and defence", "Security operations and logging",
                   "Incident response", "Law, ethics and policy", "Final review"],
        "questions": [
            ("MCQ", "What does the 'I' in the CIA triad stand for?",
             ["Identity", "Integrity", "Inspection", "Isolation"], 1),
            ("MCQ", "Which of these is an asymmetric algorithm?", ["AES", "DES", "RSA", "RC4"], 2),
            ("TF", "Hashing is reversible if you know the key.", None, "False"),
            ("MCQ", "Which attack tricks users into giving away credentials?",
             ["Phishing", "Buffer overflow", "SQL injection", "Replay"], 0),
            ("TF", "Two-step verification adds a second factor to a password.", None, "True"),
            ("MCQ", "Which port does HTTPS use by default?", ["21", "80", "443", "8080"], 2),
            ("Short", "What do we call software that encrypts files and demands payment?", None, "ransomware"),
        ],
    },
    "math": {
        "topics": ["Review of functions", "Limits and continuity", "Derivatives", "Rules of differentiation",
                   "Applications of derivatives", "Integrals", "Techniques of integration", "Sequences and series",
                   "Probability basics", "Random variables", "Distributions", "Sampling and estimation",
                   "Hypothesis testing", "Regression and correlation", "Final review"],
        "questions": [
            ("MCQ", "What is the derivative of x^2?", ["x", "2x", "x^2", "2"], 1),
            ("MCQ", "The probability of an impossible event is:", ["0", "0.5", "1", "Undefined"], 0),
            ("TF", "The mean of a normal distribution equals its median.", None, "True"),
            ("MCQ", "What is the integral of 1/x dx?", ["x", "ln|x| + C", "1/x^2", "e^x"], 1),
            ("TF", "Correlation always implies causation.", None, "False"),
            ("MCQ", "Variance is the square of the:", ["Mean", "Median", "Standard deviation", "Range"], 2),
            ("Short", "What is the limit of 1/x as x goes to infinity?", None, "0"),
        ],
    },
    "language": {
        "topics": ["Course introduction", "Academic reading strategies", "Paragraph structure",
                   "Grammar: tenses review", "Vocabulary building", "Summarising and paraphrasing",
                   "Essay planning", "Argumentative writing", "Citations and plagiarism", "Presentation skills",
                   "Listening and note-taking", "Technical writing", "Report writing", "Editing and proofreading",
                   "Final review"],
        "questions": [
            ("MCQ", "Which sentence is in the past perfect tense?",
             ["She writes.", "She had written.", "She will write.", "She is writing."], 1),
            ("TF", "A thesis statement usually appears in the introduction.", None, "True"),
            ("MCQ", "Paraphrasing means:", ["Copying word for word", "Restating ideas in your own words",
                                            "Listing sources", "Translating"], 1),
            ("TF", "Citing a source is only needed for direct quotes.", None, "False"),
            ("MCQ", "Which word is a conjunction?", ["Quickly", "Because", "Beautiful", "Under"], 1),
            ("MCQ", "What is the main purpose of a topic sentence?",
             ["Ending the essay", "Stating the paragraph's main idea", "Giving a citation", "Adding a quote"], 1),
            ("Short", "What do we call using someone else's work without credit?", None, "plagiarism"),
        ],
    },
    "general": {
        "topics": ["Course introduction", "Key concepts and terms", "Historical background", "Foundations",
                   "Case study one", "Principles and values", "Society and community", "Case study two",
                   "Contemporary issues", "Leadership and teamwork", "Planning and decisions",
                   "Innovation and change", "Ethics in practice", "Project presentations", "Final review"],
        "questions": [
            ("TF", "A SWOT analysis looks at strengths, weaknesses, opportunities and threats.", None, "True"),
            ("MCQ", "Which is a SMART goal property?", ["Specific", "Simple", "Silent", "Shared"], 0),
            ("MCQ", "A business plan's executive summary appears:", ["At the end", "At the start", "In the appendix",
                                                                    "Nowhere"], 1),
            ("TF", "Teamwork has no effect on project outcomes.", None, "False"),
            ("MCQ", "Which of these is a primary source?",
             ["A textbook", "An original letter", "An encyclopedia", "A review article"], 1),
            ("MCQ", "Ethics is mainly about:", ["Profit", "Right and wrong conduct", "Marketing", "Statistics"], 1),
            ("Short", "What is the name of Saudi Arabia's national development plan launched in 2016?", None,
             "vision 2030"),
        ],
    },
}

SUBJECT_OF = {
    "CS": "programming", "CSC": "programming", "COMP": "programming", "CE": "programming", "CSE": "programming",
    "ARTI": "ai", "CIS": "systems", "CYS": "security", "NET": "security",
    "MATH": "math", "STAT": "math", "PHYS": "math",
    "ENGL": "language", "ARAB": "language",
}

ANNOUNCEMENTS = [
    (0, "Welcome to {code}", "Welcome to {title}! The syllabus, grading policy and the weekly lecture slides are under "
                             "Course Content. Please read the syllabus before our first class and bring your questions."),
    (3, "Assignment 1 is posted", "Assignment 1 is now available under Assignments. Submit a PDF or a ZIP of your work "
                                  "before the due date. Late work loses 10% per day for up to 3 days."),
    (6, "Midterm exam details", "The midterm covers weeks 1 to 6. It is closed-book, 60 minutes, and takes place in "
                                "our usual classroom. Practice questions are posted in week 6."),
    (9, "Midterm results released", "Midterm marks are now in My Grades with feedback. The class average was {avg}%. "
                                    "Office hours are Sunday and Tuesday, 10-12, if you want to go over your paper."),
    (12, "Project groups and deadline", "Form groups of 3-4 and post your group on the discussion board. The final "
                                        "project is due on {proj}. A short demo will follow."),
    (14, "Final exam schedule", "The final exam is scheduled in the exam period. It is comprehensive. Students with "
                                "25% or more absence are denied the final exam (DN) under university rules."),
]

THREADS = [
    ("Question about Assignment 1", "Do we need to include comments in every function, or only the main ones?",
     ["Only for non-obvious parts is fine, but explain your approach at the top.",
      "Thanks, that helps!", "Can we submit as a ZIP with a README?"]),
    ("Midterm study group", "Anyone want to revise together in the library study room on Monday after class?",
     ["Count me in.", "I booked Study Room B for 14:00 - 16:00.", "Great, I'll bring last year's practice questions."]),
    ("Project ideas", "Share your project ideas here so groups don't overlap.",
     ["We're doing a campus room-booking assistant.", "Our group is building a study planner.",
      "Please keep each idea to one post so it's easy to read."]),
]

FEEDBACK = {
    "high": ["Excellent work, clear and well organised.", "Very good. Strong analysis and clean presentation.",
             "Great job. Keep it up."],
    "mid": ["Good effort. Check the marking guide for the parts you missed.",
            "Solid work, but some answers need more explanation.", "Mostly correct; review the edge cases."],
    "low": ["Several parts are incomplete. Please see me in office hours.",
            "The approach is unclear. Review the lecture notes for this week.",
            "Below expectations. Start earlier next time and ask questions on the board."],
}


def make_pdf(title: str, lines: Sequence[str]) -> bytes:
    """A small, valid one-page PDF with a title and text lines (no dependencies)."""
    def esc(text: str) -> str:
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)").encode("latin-1", "replace").decode("latin-1")

    ops = ["BT", "/F2 20 Tf", "60 770 Td", f"({esc(title)}) Tj", "/F1 11 Tf", "0 -34 Td"]
    for line in lines:
        ops += [f"({esc(line)}) Tj", "0 -17 Td"]
    ops.append("ET")
    stream = "\n".join(ops).encode("latin-1", "replace")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R /F2 6 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def subject_for(code: str) -> str:
    return SUBJECT_OF.get(code.split()[0].upper(), "general")


def has_learning_content(db) -> bool:
    with db._lock:
        try:
            return db.conn.execute("SELECT COUNT(*) FROM course_content").fetchone()[0] > 0
        except Exception:
            return False


def upgrade_learning(db, today: Optional[datetime.date] = None) -> Dict[str, int]:
    """Adds learning content to a populated sample campus that doesn't have any yet."""
    from .population import has_sample_rooms, is_populated

    LearningService(db)  # creates the tables
    if not has_sample_rooms(db) or not is_populated(db) or has_learning_content(db):
        return {}
    return seed_learning(db, today=today)


def _at(day: datetime.date, hh: int, mm: int = 0) -> datetime.datetime:
    return datetime.datetime.combine(day, datetime.time(hh, mm))


def seed_learning(db, today: Optional[datetime.date] = None, seed: int = 305,
                  now: Optional[datetime.datetime] = None) -> Dict[str, int]:
    """Course pages, coursework, marks and attendance for the current term."""
    from .academics import AcademicService

    svc = LearningService(db)
    if has_learning_content(db):
        return {}
    now = now or datetime.datetime.combine(today or datetime.date.today(), datetime.datetime.now().time()).replace(
        microsecond=0)
    today = now.date()
    term = AcademicService(db).default_term(today)
    if not term:
        return {}
    start = datetime.date.fromisoformat(term["start_date"])
    end = datetime.date.fromisoformat(term["end_date"])
    rng = random.Random(seed)
    counts = {"courses": 0, "files": 0, "announcements": 0, "threads": 0, "assignments": 0, "submissions": 0,
              "quizzes": 0, "attempts": 0, "class_sessions": 0, "attendance": 0}

    def week_start(week: int) -> datetime.date:
        # Teaching weeks start on Sunday.
        return start + datetime.timedelta(days=7 * (week - 1))

    term_weeks = max(1, min(15, ((end - start).days + 1) // 7))
    current_week = max(0, min(term_weeks, (today - start).days // 7 + 1)) if today >= start else 0

    with db._lock:
        conn = db.conn
        courses = [dict(r) for r in conn.execute(
            "SELECT * FROM courses WHERE term_id = ? ORDER BY course_code, section", (term["term_id"],))]
        users = {r["full_name"]: r["user_id"] for r in conn.execute("SELECT user_id, full_name FROM users")}
        ability: Dict[int, float] = {}
        absentee: Dict[int, float] = {}

        def student_traits(uid: int) -> Tuple[float, float]:
            if uid not in ability:
                r = random.Random(seed * 7919 + uid)
                ability[uid] = max(0.35, min(0.99, r.gauss(0.78, 0.13)))
                roll = r.random()
                absentee[uid] = 0.30 if roll < 0.04 else (0.17 if roll < 0.12 else r.uniform(0.0, 0.08))
            return ability[uid], absentee[uid]

        def add_file(name: str, data: bytes, owner: Optional[int], when: datetime.datetime) -> int:
            cur = conn.execute("INSERT INTO learning_files (file_name, size_bytes, data, uploaded_by, uploaded_at) "
                               "VALUES (?, ?, ?, ?, ?)", (name, len(data), data, owner, fmt_ts(when)))
            counts["files"] += 1
            return int(cur.lastrowid)

        conn.execute("BEGIN")
        try:
            for c in courses:
                cid, code, title = c["course_id"], c["course_code"], c["title"]
                bank = BANKS[subject_for(code)]
                instructor_name = (c["instructor"] or "").split(",")[0].strip()
                teacher = users.get(instructor_name)
                students = [r[0] for r in conn.execute("SELECT user_id FROM registrations WHERE course_id = ? "
                                                       "ORDER BY user_id", (cid,))]
                if not students:
                    continue
                counts["courses"] += 1
                tag = code.replace(" ", "")
                lab = c["kind"] == "Lab"
                meetings = [dict(r) for r in conn.execute(
                    "SELECT m.weekday, m.time_slot, f.room_code FROM course_meetings m JOIN facilities f "
                    "ON f.facility_id = m.facility_id WHERE m.course_id = ? ORDER BY m.weekday", (cid,))]
                room = meetings[0]["room_code"] if meetings else "TBA"
                for s in students:
                    student_traits(s)

                # ---- syllabus and weekly lectures
                posted = _at(start - datetime.timedelta(days=2), 9)
                weights = "Assignments 15%, Labs 10%, Project 15%, Quizzes 10%, Midterm 20%, Final 30%"
                syllabus = make_pdf(f"{code} {title} - Syllabus", [
                    f"Section {c['section']}  |  {term['name']}", f"Instructor: {c['instructor'] or 'TBA'}",
                    f"Classroom: {room}", "", "Course description:",
                    f"This course covers {bank['topics'][1].lower()}, {bank['topics'][4].lower()} and more.",
                    "", f"Assessment: {weights}.", "Late policy: 10% per day, up to 3 days.",
                    "Attendance: 25% absence or more means denial from the final exam (DN).", "",
                    "Weekly plan:"] + [f"  Week {i + 1:>2}: {t}" for i, t in enumerate(bank["topics"])])
                fid = add_file(f"{tag}_Syllabus.pdf", syllabus, teacher, posted)
                conn.execute("INSERT INTO course_content (course_id, week, title, kind, body, file_id, created_by, created_at) "
                             "VALUES (?, 0, 'Course syllabus', 'File', ?, ?, ?, ?)",
                             (cid, "Objectives, weekly plan, grading and policies.", fid, teacher, fmt_ts(posted)))
                conn.execute("INSERT INTO course_content (course_id, week, title, kind, body, created_by, created_at) "
                             "VALUES (?, 0, 'Office hours and contact', 'Note', ?, ?, ?)",
                             (cid, f"Office hours: Sunday and Tuesday 10:00-12:00. Questions about the course go on "
                                   f"the discussion board so everyone benefits. Instructor: {c['instructor'] or 'TBA'}.",
                              teacher, fmt_ts(posted)))
                for week in range(1, max(current_week, 1) + 1):
                    if week > len(bank["topics"]):
                        break
                    topic = bank["topics"][week - 1]
                    when = _at(week_start(week) - datetime.timedelta(days=1), 20)
                    if when > now:
                        break
                    pdf = make_pdf(f"{code} - Week {week}: {topic}", [
                        title, f"Lecture {week}  |  {c['instructor'] or ''}", "", "Learning outcomes:",
                        f"  1. Explain the key ideas of {topic.lower()}.",
                        f"  2. Apply {topic.lower()} to small worked examples.",
                        "  3. Connect this week to the previous lectures.", "", "Reading: chapter " + str(week),
                        "Practice: try the end-of-chapter exercises before the next class."])
                    fid = add_file(f"{tag}_Week{week:02d}_Lecture.pdf", pdf, teacher, when)
                    conn.execute("INSERT INTO course_content (course_id, week, title, kind, body, file_id, created_by, "
                                 "created_at) VALUES (?, ?, ?, 'File', ?, ?, ?, ?)",
                                 (cid, week, f"Lecture {week}: {topic}", f"Slides for week {week}.", fid, teacher,
                                  fmt_ts(when)))
                    if week % 4 == 2:
                        conn.execute("INSERT INTO course_content (course_id, week, title, kind, body, url, created_by, "
                                     "created_at) VALUES (?, ?, ?, 'Link', ?, ?, ?, ?)",
                                     (cid, week, f"Recorded lecture: {topic}", "Recording of the class.",
                                      "https://iau.blackboard.com/", teacher, fmt_ts(when)))

                # ---- assignments (graded, open, project)
                plan: List[Tuple[str, str, int, float, int]] = []  # title, category, due week, points, due weekday offset
                if lab:
                    plan += [(f"Lab report {i}", "Lab", w, 10.0, 3) for i, w in enumerate((3, 5, 7, 9, 11, 13), 1)]
                plan += [("Assignment 1", "Assignment", 4, 20.0, 4), ("Assignment 2", "Assignment", 8, 20.0, 4),
                         ("Assignment 3", "Assignment", 12, 20.0, 4)]
                plan += [("Assignment 4", "Assignment", current_week + 1 if current_week else 14, 20.0, 1)]
                plan += [("Final project", "Project", min(term_weeks, max(current_week + 2, 14)), 50.0, 4)]
                for a_title, category, due_week, points, offset in plan:
                    due = _at(week_start(due_week) + datetime.timedelta(days=offset), 23, 59)
                    if a_title == "Assignment 4" and current_week:
                        due = _at(today + datetime.timedelta(days=4), 23, 59)
                    elif a_title == "Final project" and current_week:
                        due = _at(min(end, today + datetime.timedelta(days=10)), 23, 59)
                    created = due - datetime.timedelta(days=12)
                    instructions = (f"{a_title} for {code}. Answer every question in the attached brief, show your "
                                    f"working, and submit one PDF (or a ZIP with your code and a README). "
                                    f"Topic: {bank['topics'][min(due_week, len(bank['topics'])) - 1]}.")
                    brief = add_file(f"{tag}_{a_title.replace(' ', '')}_Brief.pdf", make_pdf(
                        f"{code} - {a_title}", [title, f"Due: {fmt_ts(due)[:16]}", f"Marks: {points:g}", "",
                                                "Tasks:", "  1. Read the problem statement carefully.",
                                                "  2. Solve each part and explain your reasoning.",
                                                "  3. Submit before the deadline (10% per late day)."]),
                        teacher, created)
                    cur = conn.execute(
                        "INSERT INTO assignments (course_id, title, instructions, category, points, due_at, late_days, "
                        "late_penalty, file_id, published, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, 3, 10, ?, 1, ?, ?)",
                        (cid, a_title, instructions, category, points, fmt_ts(due), brief, teacher,
                         fmt_ts(min(created, now))))
                    aid = int(cur.lastrowid)
                    counts["assignments"] += 1
                    closed = due + datetime.timedelta(days=3) < now
                    for s in students:
                        skill, _abs = student_traits(s)
                        roll = rng.random()
                        if due < now or closed:
                            if roll > 0.06 + (0.9 - skill) * 0.3:
                                late = rng.random() < 0.08
                                sent = due + (datetime.timedelta(hours=rng.randint(2, 40)) if late
                                              else -datetime.timedelta(hours=rng.randint(1, 72)))
                                graded = closed or rng.random() < 0.3
                                score = round(min(points, max(0.0, rng.gauss(skill, 0.08) * points)) * 2) / 2
                                band = "high" if score >= 0.85 * points else ("mid" if score >= 0.65 * points else "low")
                                conn.execute(
                                    "INSERT INTO submissions (assignment_id, student_id, text, submitted_at, score, feedback, "
                                    "graded_by, graded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                    (aid, s, "Submitted file attached.", fmt_ts(sent),
                                     score if graded else None, rng.choice(FEEDBACK[band]) if graded else "",
                                     teacher if graded else None,
                                     fmt_ts(min(now, due + datetime.timedelta(days=5))) if graded else None))
                                counts["submissions"] += 1
                        elif a_title == "Final project" and roll < 0.1:
                            conn.execute("INSERT INTO submissions (assignment_id, student_id, text, submitted_at) "
                                         "VALUES (?, ?, ?, ?)", (aid, s, "Early draft of our project report.",
                                                                 fmt_ts(now - datetime.timedelta(hours=rng.randint(2, 48)))))
                            counts["submissions"] += 1

                # ---- quizzes and exams
                q_plan = [("Quiz 1", "Quiz", 4, 2, 20, 5), ("Midterm exam", "Midterm", 7, 3, 60, 7),
                          ("Quiz 2", "Quiz", 10, 2, 20, 5), ("Quiz 3", "Quiz", current_week or 13, 0, 20, 5),
                          ("Final exam", "Final", term_weeks + 1, 3, 120, 7)]
                for q_title, category, week, day_off, minutes, n_questions in q_plan:
                    if q_title == "Quiz 3":
                        opens = min(now - datetime.timedelta(hours=1), _at(today - datetime.timedelta(days=1), 8))
                        closes = _at(today + datetime.timedelta(days=3), 23, 59)
                    elif category == "Final":
                        exam_day = end + datetime.timedelta(days=rng.randint(-6, -1))
                        while exam_day.weekday() in (4, 5):
                            exam_day -= datetime.timedelta(days=1)
                        opens = _at(exam_day, rng.choice((8, 11, 14)))
                        closes = opens + datetime.timedelta(minutes=minutes + 30)
                    else:
                        opens = _at(week_start(week) + datetime.timedelta(days=day_off), 10)
                        closes = opens + datetime.timedelta(hours=8 if category == "Quiz" else 2)
                    location = room if category in ("Midterm", "Final") else "Online"
                    cur = conn.execute(
                        "INSERT INTO quizzes (course_id, title, description, category, opens_at, closes_at, time_limit, "
                        "max_attempts, show_answers, published, location, created_by, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, 1, 1, 1, ?, ?, ?)",
                        (cid, q_title, f"{q_title} for {code}. {minutes} minutes, one attempt. "
                                       f"{'Closed book.' if category != 'Quiz' else 'Answer every question.'}",
                         category, fmt_ts(opens), fmt_ts(closes), minutes, location, teacher,
                         fmt_ts(min(now, opens - datetime.timedelta(days=5)))))
                    qid = int(cur.lastrowid)
                    counts["quizzes"] += 1
                    picks = rng.sample(bank["questions"], min(n_questions, len(bank["questions"])))
                    scale = 2.0 if category != "Quiz" else 1.0
                    qrows = []
                    for pos, (kind, prompt, choices, answer) in enumerate(picks, 1):
                        opts = list(choices) if kind == "MCQ" else (["True", "False"] if kind == "TF" else [])
                        ans = str(answer)
                        cur = conn.execute(
                            "INSERT INTO quiz_questions (quiz_id, position, kind, prompt, choices, answer, points) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?)", (qid, pos, kind, prompt, json.dumps(opts), ans, scale))
                        qrows.append((int(cur.lastrowid), kind, opts, ans))
                    if closes >= now:
                        if q_title == "Quiz 3":  # some students already took the open quiz
                            takers = [s for s in students if rng.random() < 0.35]
                        else:
                            continue
                    else:
                        takers = [s for s in students if rng.random() > 0.04]
                    for s in takers:
                        skill, _a = student_traits(s)
                        answers = {}
                        for qq_id, kind, opts, ans in qrows:
                            right = rng.random() < skill
                            if kind == "MCQ":
                                wrong = [str(i) for i in range(len(opts)) if str(i) != ans]
                                answers[str(qq_id)] = ans if right else rng.choice(wrong)
                            elif kind == "TF":
                                answers[str(qq_id)] = ans if right else ("False" if ans == "True" else "True")
                            else:
                                answers[str(qq_id)] = ans.title() if right else rng.choice(
                                    ["I am not sure", "", "something else"])
                        score, review, _d = svc._grade_answers(qid, answers)
                        start_t = opens + datetime.timedelta(minutes=rng.randint(0, 30))
                        if start_t > now:
                            start_t = now - datetime.timedelta(minutes=rng.randint(40, 600))
                        sent = start_t + datetime.timedelta(minutes=rng.randint(max(5, minutes // 3), minutes))
                        if sent > now:
                            sent = now - datetime.timedelta(minutes=5)
                        # The instructor has marked short answers of closed quizzes.
                        marked = review and closes < now
                        if marked:
                            short_pts = sum(scale for q in qrows if q[1] == "Short")
                            final: Optional[float] = score + (short_pts if rng.random() < skill else 0.0)
                        else:
                            final = None if review else score
                        conn.execute(
                            "INSERT INTO quiz_attempts (quiz_id, student_id, started_at, submitted_at, answers, auto_score, "
                            "manual_score, score, needs_review, feedback) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (qid, s, fmt_ts(start_t), fmt_ts(sent), json.dumps(answers), score,
                             final if marked else None, final, 1 if (review and not marked) else 0,
                             "Short answer marked by the instructor." if marked else ""))
                        counts["attempts"] += 1

                # ---- announcements
                project_due = (min(end, today + datetime.timedelta(days=10)) if current_week
                               else week_start(14)).strftime("%A %d %B")
                avg = rng.randint(68, 81)
                for week, a_title, body in ANNOUNCEMENTS:
                    when = _at(week_start(max(week, 1)) - datetime.timedelta(days=1 if week == 0 else 0),
                               rng.randint(8, 18), rng.choice((0, 15, 30, 45)))
                    if when > now:
                        continue
                    conn.execute("INSERT INTO announcements (course_id, author_id, title, body, pinned, posted_at) "
                                 "VALUES (?, ?, ?, ?, ?, ?)",
                                 (cid, teacher, a_title.format(code=code), body.format(
                                     code=code, title=title, avg=avg, proj=project_due),
                                  1 if week == 14 else 0, fmt_ts(when)))
                    counts["announcements"] += 1
                if current_week:
                    conn.execute("INSERT INTO announcements (course_id, author_id, title, body, pinned, posted_at) "
                                 "VALUES (?, ?, ?, ?, 0, ?)",
                                 (cid, teacher, "Quiz 3 is open",
                                  "Quiz 3 is open now under Quizzes & Exams and closes in three days. You have 20 "
                                  "minutes and one attempt, so make sure your connection is stable.",
                                  fmt_ts(now - datetime.timedelta(hours=20))))
                    counts["announcements"] += 1

                # ---- discussions
                for t_idx, (t_title, t_body, replies) in enumerate(THREADS):
                    week = (3, 6, 11)[t_idx]
                    created = _at(week_start(week) + datetime.timedelta(days=1), rng.randint(9, 21))
                    if created > now or len(students) < 3:
                        continue
                    author = rng.choice(students)
                    if t_idx == 2:
                        author = teacher or author
                    cur = conn.execute(
                        "INSERT INTO discussion_threads (course_id, author_id, title, body, pinned, created_at, last_activity) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)", (cid, author, t_title, t_body, 1 if t_idx == 2 else 0,
                                                         fmt_ts(created), fmt_ts(created)))
                    tid = int(cur.lastrowid)
                    counts["threads"] += 1
                    last = created
                    for r_idx, text in enumerate(replies):
                        last = last + datetime.timedelta(hours=rng.randint(1, 20))
                        if last > now:
                            break
                        who = teacher if (t_idx == 0 and r_idx == 0) or (t_idx == 2 and r_idx == 2) else rng.choice(students)
                        conn.execute("INSERT INTO discussion_posts (thread_id, author_id, body, posted_at) VALUES (?, ?, ?, ?)",
                                     (tid, who, text, fmt_ts(last)))
                    conn.execute("UPDATE discussion_threads SET last_activity = ? WHERE thread_id = ?", (fmt_ts(last), tid))

                # ---- attendance for every class held so far
                day = start
                while day < today:
                    for m in meetings:
                        if day.weekday() != m["weekday"]:
                            continue
                        hh, mm = (int(x) for x in m["time_slot"].split("-")[0].strip().split(":"))
                        opened = _at(day, hh, mm) + datetime.timedelta(minutes=5)
                        cur = conn.execute(
                            "INSERT OR IGNORE INTO attendance_sessions (course_id, class_date, time_slot, opened_at, "
                            "closes_at, secret, created_by) VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (cid, day.isoformat(), m["time_slot"], fmt_ts(opened),
                             fmt_ts(opened + datetime.timedelta(minutes=15)), secrets.token_hex(16), teacher))
                        sid = int(cur.lastrowid)
                        counts["class_sessions"] += 1
                        rows = []
                        for s in students:
                            _skill, away = student_traits(s)
                            roll = rng.random()
                            if roll < away:
                                status, method, at = ("Excused", "Manual", None) if rng.random() < 0.12 else \
                                    ("Absent", "Auto", None)
                            elif roll < away + 0.06:
                                status, method = "Late", "QR"
                                at = fmt_ts(opened + datetime.timedelta(minutes=rng.randint(11, 15)))
                            else:
                                status, method = "Present", rng.choice(("QR", "QR", "QR", "Code"))
                                at = fmt_ts(opened + datetime.timedelta(minutes=rng.randint(0, 9), seconds=rng.randint(0, 59)))
                            rows.append((sid, s, status, method, at))
                        conn.executemany("INSERT INTO attendance_records (session_id, student_id, status, method, checked_at) "
                                         "VALUES (?, ?, ?, ?, ?)", rows)
                        counts["attendance"] += len(rows)
                    day += datetime.timedelta(days=1)
            conn.execute(
                "INSERT INTO audit_logs (event_type, booking_id, facility_id, user_id, details) VALUES (?, 0, 0, 0, ?)",
                ("LEARNING_IMPORT", f"Imported course content for {counts['courses']} sections: {counts['files']} files, "
                                    f"{counts['assignments']} assignments, {counts['quizzes']} quizzes."))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    return counts
