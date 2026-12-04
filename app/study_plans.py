"""Official CCSIT study plans (data only).

Year 1 is shared by every program of the college. Each program then lists its
courses for Years 2 to 4, two semesters a year, as published by IAU CCSIT.
Course titles are given in English.

Each course is ``(code, title, credits, contact_hours, prerequisites)``.
``contact_hours`` is ``None`` where the plan leaves it blank. Elective slots
use codes such as ``EL1-CS``: the student fills them with a course from the
department's elective list.

A program may also list ``electives`` that fill its elective slots.

To add a program, add an entry to ``PROGRAM_PLANS`` with its name and its
Year 2 to 4 semesters; Year 1 is added automatically.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

PlanCourse = Tuple[str, str, int, Optional[float], Sequence[str]]
# {(year, semester): [courses]}
Semesters = Dict[Tuple[int, int], List[PlanCourse]]

COLLEGE = "College of Computer Science and Information Technology (CCSIT)"

COMMON_YEAR_1: Semesters = {
    (1, 1): [
        ("COMP 108", "Programming Fundamentals", 3, 4, ()),
        ("ARAB 182", "Arabic Language Skills", 2, 2, ()),
        ("MATH 104", "General Mathematics", 4, 5, ()),
        ("ENGL 101", "General English I", 4, 16, ()),
        ("CIS 105", "Fundamentals of Information Systems", 3, 3, ()),
    ],
    (1, 2): [
        ("ENGL 102", "General English II", 3, 10, ("ENGL 101",)),
        ("ISLM 181", "Islamic Creed and Family", 2, 2, ()),
        ("MATH 109", "Calculus", 4, 5, ("MATH 104",)),
        ("ARTI 106", "Artificial Intelligence: Principles and Techniques", 3, 4, ()),
        ("CYS 107", "Fundamentals of Cybersecurity", 3, 3, ()),
    ],
}

PROGRAM_PLANS: Dict[str, Dict[str, object]] = {
    "CS": {
        "name": "BSc in Computer Science",
        "semesters": {
            (2, 1): [
                ("STAT 238", "Introduction to Statistics and Probability Theory", 3, 4, ("MATH 109",)),
                ("CSC 231", "Object Oriented Programming 1", 3, 4, ("COMP 108",)),
                ("ENGL 234", "Technical Reports", 1, 2, ()),
                ("CYS 233", "Fundamentals of Communications and Networking", 3, 4, ("CIS 105",)),
                ("PHYS 205", "Physics", 3, 4, ()),
                ("HIST 281", "History and Civilization of Kingdom of Saudi Arabia", 2, 2, ()),
            ],
            (2, 2): [
                ("CIS 235", "Database Concepts and Design", 3, 4, ("CIS 105",)),
                ("CSC 236", "Object Oriented Programming 2", 3, 4, ("CSC 231",)),
                ("MATH 232", "Discrete Mathematics", 3, 4, ("STAT 238",)),
                ("CSE 210", "Digital Logic Design", 3, 4, ()),
                ("CSC 237", "Data Structure", 3, 4, ("CSC 231",)),
                ("ISLM 282", "Islamic Ethics and Values", 2, 2, ()),
            ],
            (3, 1): [
                ("CSC 331", "Operating Systems", 3, 4, ("CIS 105",)),
                ("MATH 304", "Linear Algebra", 3, 3, ("MATH 232",)),
                ("CSC 305", "Software Engineering", 3, 3, ("CSC 236", "CIS 235")),
                ("CSE 302", "Computer Organization and Architecture", 3, 3, ("CSE 210",)),
                ("MATH 306", "Logic and Methods of Proof", 3, None, ("MATH 232",)),
                ("BUS 381", "Entrepreneurship", 2, 2, ()),
            ],
            (3, 2): [
                ("ARTI 308", "Machine Learning", 3, 4, ("ARTI 106",)),
                ("CIS 307", "Human-Computer Interaction", 3, 4, ("CIS 105",)),
                ("CYS 313", "Computer Data Security and Privacy", 3, 3, ("CYS 233",)),
                ("CSC 301", "Algorithm Analysis and Design", 3, 3, ("MATH 232", "CSC 237")),
                ("BIOL 307", "Biology", 3, 3, ()),
                ("CIS 311", "Web-Based Systems", 3, 4, ("CSC 236",)),
                ("CS 444", "Cooperative Training", 3, 20, ("CIS 423", "CS 322", "CS 411")),
            ],
            (4, 1): [
                ("CSC 401", "Graduation Project Proposal", 2, None, ("CSC 305",)),
                ("CSC 404", "Theory of Formal Languages and Automata", 3, None, ("MATH 306",)),
                ("CSC 402", "Mobile Application Programming", 3, 4, ("CSC 236",)),
                ("CSC 403", "Selected Topics in Computer Science", 3, None, ()),
                ("EL1-CS", "CS Elective 1", 3, None, ()),
            ],
            (4, 2): [
                ("CSC 405", "Graduation Project Implementation", 3, None, ("CSC 401",)),
                ("ARTI 406", "Parallel and Distributed Computing", 4, 3, ("CSE 302",)),
                ("EL2-CS", "CS Elective 2", 3, None, ()),
                ("EL3-CS", "CS Elective 3", 3, None, ()),
            ],
        },
    },
    "AI": {
        "name": "BSc in Artificial Intelligence",
        "semesters": {
            (2, 1): [
                ("STAT 238", "Introduction to Statistics and Probability Theory", 3, 4, ("MATH 109",)),
                ("CSC 231", "Object Oriented Programming 1", 3, 4, ("COMP 108",)),
                ("ENGL 234", "Technical Reports", 1, 2, ()),
                ("CYS 233", "Fundamentals of Communications and Networking", 3, 4, ("CIS 105",)),
                ("PHYS 205", "Physics", 3, 4, ()),
                ("HIST 281", "History and Civilization of Kingdom of Saudi Arabia", 2, 2, ()),
            ],
            (2, 2): [
                ("CIS 235", "Database Concepts and Design", 3, 4, ("CIS 105",)),
                ("CSC 236", "Object Oriented Programming 2", 3, 4, ("CSC 231",)),
                ("MATH 232", "Discrete Mathematics", 3, 4, ("STAT 238",)),
                ("CSE 210", "Digital Logic Design", 3, 4, ()),
                ("CSC 237", "Data Structure", 3, 4, ("CSC 231",)),
                ("ISLM 282", "Islamic Ethics and Values", 2, 2, ()),
            ],
            (3, 1): [
                ("CSC 331", "Operating Systems", 3, 4, ("CIS 105",)),
                ("CSE 302", "Computer Organization and Architecture", 3, 3, ("CSE 210",)),
                ("ARTI 303", "Programming for Artificial Intelligence", 3, 3, ("CSC 231",)),
                ("BUS 381", "Entrepreneurship", 2, 2, ()),
                ("MATH 304", "Linear Algebra", 3, 3, ("MATH 232",)),
                ("CSC 305", "Software Engineering", 3, 3, ("CSC 236", "CIS 235")),
            ],
            (3, 2): [
                ("ARTI 310", "Robotics and Intelligent Systems", 3, 4, ("ARTI 303",)),
                ("ARTI 309", "Mathematical Foundation for Artificial Intelligence", 3, 3, ("MATH 209",)),
                ("CSC 301", "Algorithm Analysis and Design", 3, 3, ("CSC 231",)),
                ("ARTI 308", "Machine Learning", 3, 4, ("ARTI 406", "ARTI 303")),
                ("CYS 313", "Computer Data Security and Privacy", 3, 3, ("CYS 233",)),
            ],
            (3, 3): [
                ("ARTI 333", "Practical (Co-op) Training", 3, 18, ("ARTI 303", "ARTI 308")),
            ],
            (4, 1): [
                ("ARTI 401", "Graduation Project Proposal", 2, 4, ("CSC 305", "ARTI 303", "ARTI 308")),
                ("ARTI 406D", "Deep Learning", 3, 4, ("ARTI 308",)),
                ("ARTI 407", "Image Processing", 3, 4, ("ARTI 308",)),
                ("ARTI 404", "Natural Language Processing", 3, 4, ("ARTI 308",)),
                ("EL1-AI", "AI Elective 1", 3, 3, ()),
            ],
            (4, 2): [
                ("ARTI 407P", "Graduation Project Implementation", 3, 6, ("ARTI 401",)),
                ("ARTI 405", "Data Science and Analytics", 3, 3, ("ARTI 303", "ARTI 308")),
                ("ARTI 406", "Parallel and Distributed Computing", 4, 3, ("CSE 302",)),
                ("EL2-AI", "AI Elective 2", 3, None, ()),
            ],
        },
    },
    "CIS": {
        "name": "BSc in Computer Information Systems",
        "semesters": {
            (2, 1): [
                ("CSC 231", "Object Oriented Programming 1", 3, 4, ("COMP 108",)),
                ("ENGL 234", "Technical Reports", 1, 2, ()),
                ("CYS 233", "Fundamentals of Communications and Networking", 3, 4, ("CIS 105",)),
                ("STAT 238", "Introduction to Statistics and Probability Theory", 3, 4, ("MATH 109",)),
                ("HIST 281", "History and Civilization of Kingdom of Saudi Arabia", 2, 2, ()),
                ("MGMT 209", "Principles of Management", 3, 3, ()),
            ],
            (2, 2): [
                ("CIS 235", "Database Concepts and Design", 3, 4, ("CIS 105",)),
                ("CSC 236", "Object Oriented Programming 2", 3, 4, ("CSC 231",)),
                ("CSC 237", "Data Structure", 3, 4, ("CSC 231",)),
                ("MATH 232", "Discrete Mathematics", 3, 4, ("STAT 238",)),
                ("ISLM 282", "Islamic Ethics and Values", 2, 2, ()),
                ("MGMT 210", "Fundamentals of Business", 3, 3, ("MGMT 209",)),
            ],
            (3, 1): [
                ("CSC 331", "Operating Systems", 3, 4, ("CIS 105",)),
                ("CIS 302", "System Analysis and Design", 3, 4, ("CIS 105",)),
                ("BUS 381", "Entrepreneurship", 2, 2, ()),
                ("CIS 304", "Information Technology Infrastructure Management", 3, 4, ("CYS 233",)),
                ("CIS 308", "Information Technology Project Management", 3, 3, ("CIS 105",)),
                ("CIS 306", "Data and Information Management", 3, 4, ("CIS 235",)),
            ],
            (3, 2): [
                ("MGMT 305", "Organizational Behavior", 3, 3, ("MGMT 210",)),
                ("CIS 307", "Human Computer Interaction", 3, 4, ("CIS 105",)),
                ("CIS 309", "Professional Responsibility", 2, 2, ()),
                ("CIS 311", "Web-Based Systems", 3, 4, ("CSC 236",)),
                ("CYS 313", "Computer Data Security and Privacy", 3, 3, ("CYS 233",)),
                ("CIS 303", "Object Oriented Analysis and Design", 3, 4, ("CIS 302",)),
            ],
            (3, 3): [
                ("CIS 333", "Practical (Co-op) Training", 3, 24, ("CIS 308", "CIS 302", "CIS 306", "CIS 311")),
            ],
            (4, 1): [
                ("CIS 401", "Graduation Project Proposal", 2, 2, ("CIS 308", "CIS 302")),
                ("MGMT 404", "Business Strategy", 3, 3, ("MGMT 305",)),
                ("CIS 512", "Software Quality Assurance", 3, 6, ("CIS 221",)),
                ("CIS 426", "Enterprise Architecture", 3, 4.5, ("CIS 326",)),
                ("EL1-CIS", "CIS Elective 1", 3, None, ()),
            ],
            (4, 2): [
                ("CIS 402", "Graduation Project Implementation", 3, 6, ("CIS 401",)),
                ("MGMT 406", "Organizational Performance Management", 3, 3, ("MGMT 404",)),
                ("CIS 407", "Information Systems Management", 3, 3, ("CIS 308",)),
                ("EL2-CIS", "CIS Elective 2", 3, None, ()),
                ("EL3-CIS", "CIS Elective 3", 3, None, ()),
            ],
        },
    },
    "CYS": {
        "name": "BSc in Cybersecurity",
        "semesters": {
            (2, 1): [
                ("STAT 238", "Introduction to Statistics and Probability Theory", 3, 4, ("MATH 109",)),
                ("CSC 231", "Object Oriented Programming 1", 3, 4, ("COMP 108",)),
                ("ENGL 234", "Technical Reports", 1, 2, ()),
                ("CYS 233", "Fundamentals of Communications and Networking", 3, 4, ("CIS 105",)),
                ("CYS 209", "Information Security Management", 3, None, ()),
                ("HIST 281", "History and Civilization of Kingdom of Saudi Arabia", 2, 2, ()),
            ],
            (2, 2): [
                ("CIS 235", "Database Concepts and Design", 3, 4, ("CIS 105",)),
                ("CSC 236", "Object Oriented Programming 2", 3, 4, ("CSC 231",)),
                ("MATH 232", "Discrete Mathematics", 3, 4, ("STAT 238",)),
                ("CSE 210", "Digital Logic Design", 3, None, ()),
                ("CSC 237", "Data Structure", 3, 4, ("CSC 231",)),
                ("ISLM 282", "Islamic Ethics and Values", 2, 2, ()),
            ],
            (3, 1): [
                ("CSC 331", "Operating Systems", 3, 4, ("CIS 105",)),
                ("CYS 301", "Mathematical Foundations of Information Security", 3, None, ("MATH 232",)),
                ("CIS 304", "Information Technology Infrastructure Management", 3, 4, ("CYS 233",)),
                ("CYS 305", "Programming for Cybersecurity", 3, None, ()),
                ("CYS 302", "Digital Forensics Techniques and Tools", 3, None, ()),
                ("BUS 381", "Entrepreneurship", 2, 2, ()),
            ],
            (3, 2): [
                ("CYS 307", "Applied Cryptography", 3, None, ("CYS 301",)),
                ("ARTI 308", "Machine Learning", 3, 4, ("ARTI 406", "ARTI 303")),
                ("CYS 311", "Operating System Security", 3, None, ("CSC 331",)),
                ("CSC 301", "Algorithm Analysis and Design", 3, 3, ("CSC 231",)),
                ("CYS 309", "Secure Software Design and Engineering", 3, None, ("CYS 305",)),
            ],
            (3, 3): [
                ("CYS 444", "Practical (Co-op) Training", 3, 18, ("CYS 302", "CYS 311", "CYS 309")),
            ],
            (4, 1): [
                ("CYS 401", "Graduation Project Proposal", 2, None, ("CYS 302", "CYS 309", "CYS 311")),
                ("CYS 403", "Advanced Digital Forensics", 3, None, ("CYS 302",)),
                ("CYS 404", "Ethical Hacking", 3, 4, ()),
                ("CYS 406", "Network Security", 3, None, ("CYS 307",)),
                ("EL1-CYS", "CYS Elective 1", 3, 3, ()),
            ],
            (4, 2): [
                ("CYS 402", "Graduation Project Implementation", 3, None, ("CYS 401",)),
                ("CYS 407", "Human-Centered Cybersecurity", 3, None, ()),
                ("CYS 408", "Information System Audit", 3, None, ()),
                ("CYS 405", "Mobile and Wireless Security", 3, None, ()),
                ("EL2-CYS", "CYS Elective 2", 3, None, ()),
            ],
        },
        "electives": [
            ("CYS 451", "Digital Forensics for Legal Professional", 3, 3, ()),
            ("CYS 452", "Selected Topics in Cyber Security & Digital Forensic", 3, 3, ()),
            ("CYS 453", "Biometric Security", 3, 3, ()),
            ("CYS 454", "Distributed System Security", 3, 3, ()),
            ("CYS 455", "Multimedia Security", 3, 3, ()),
            ("CYS 456", "Quantum Computation and Quantum Security", 3, 3, ()),
            ("CYS 457", "Big Data Analytics and Machine Learning", 3, 3, ()),
            ("CYS 458", "Web Technology and Security", 3, 4, ()),
            ("CIS 457", "Data Mining and Data Warehousing", 3, 4, ()),
            ("CYS 459", "Introduction to Reverse Engineering", 3, 4, ()),
            ("CSC 402", "Mobile Application Programming", 3, 4, ("CSC 236",)),
        ],
    },
}

# Codes that the published plans give to two different courses. Until the
# college confirms the right code, the second course gets a letter suffix.
CODE_NOTES: Dict[str, str] = {
    "ARTI 406D": "The published AI plan lists Deep Learning as ARTI 406, the same code as Parallel and Distributed Computing.",
    "ARTI 407P": "The published AI plan lists Graduation Project Implementation as ARTI 407, the same code as Image Processing.",
}

# Prerequisites in the published plans that can't be enforced: the course is
# not in the program, or it comes later in the plan than the course needing it.
IGNORED_PREREQS: Dict[Tuple[str, str, str], str] = {
    ("CS", "CS 444", "CIS 423"): "not in the CS plan",
    ("CS", "CS 444", "CS 322"): "not in the CS plan",
    ("CS", "CS 444", "CS 411"): "not in the CS plan",
    ("AI", "ARTI 309", "MATH 209"): "not in the AI plan",
    ("AI", "ARTI 308", "ARTI 406"): "ARTI 406 comes after ARTI 308 in the plan",
    ("CIS", "CIS 512", "CIS 221"): "not in the CIS plan",
    ("CYS", "ARTI 308", "ARTI 406"): "not in the Cybersecurity plan",
    ("CYS", "ARTI 308", "ARTI 303"): "not in the Cybersecurity plan",
    ("CIS", "CIS 426", "CIS 326"): "not in the CIS plan",
}


def full_plan(program: str) -> Semesters:
    """Year 1 (shared) plus the program's own semesters."""
    plan: Semesters = {k: list(v) for k, v in COMMON_YEAR_1.items()}
    plan.update({k: list(v) for k, v in PROGRAM_PLANS[program]["semesters"].items()})  # type: ignore[union-attr]
    return dict(sorted(plan.items()))


def is_elective_slot(code: str) -> bool:
    return code.upper().startswith("EL") and "-" in code


def cohort_keys(code: str, section: str = "", multi_section: bool = False) -> List[Tuple[str, int, int, str]]:
    """Groups of students who take ``code`` together in the same semester.

    Students of one program semester take all its courses at the same time, so
    the timetable must not put two of those courses at the same hour. A course
    with several sections is split by section: section 01 of every course forms
    one block, section 02 another, and so on.
    """
    keys = []
    for program in PROGRAM_PLANS:
        for (year, sem), courses in full_plan(program).items():
            if any(c[0] == code for c in courses):
                prog = "ALL" if year == 1 else program
                keys.append((prog, year, sem, section if multi_section else ""))
    return sorted(set(keys))


def sample_offerings() -> Dict[int, List[Tuple[str, str, int, int]]]:
    """Sections for the offline Blackboard catalogue: every plan course in its semester.

    Year 1 is taken by every program, so it gets more sections. Graduation
    projects run as small groups. Elective slots have no sections.
    """
    seen = set()
    out: Dict[int, List[Tuple[str, str, int, int]]] = {1: [], 2: []}
    for code in PROGRAM_PLANS:
        for (year, sem), courses in full_plan(code).items():
            for c_code, title, _cr, _contact, _pre in courses:
                if c_code in seen or is_elective_slot(c_code):
                    continue
                seen.add(c_code)
                if sem not in (1, 2):
                    continue  # summer courses are not in the two-term calendar
                if "Graduation Project" in title:
                    sections, students = 2, 8
                elif year == 1:
                    sections, students = 2, 40
                else:
                    sections, students = 1, 34 if year == 2 else 28
                out[sem].append((c_code, title, sections, students))
        for i, (c_code, title, _cr, _contact, _pre) in enumerate(PROGRAM_PLANS[code].get("electives", [])):  # type: ignore[union-attr]
            if c_code not in seen and i < 4:  # the sample offers a few electives each term
                seen.add(c_code)
                out[1 + i % 2].append((c_code, title, 1, 20))
    return out
