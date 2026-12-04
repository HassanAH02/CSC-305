"""Smart University Resource Optimizer.

College of Computer Science & Information Technology (CCSIT)
Imam Abdulrahman Bin Faisal University (IAU) — CSC 305: Software Engineering
Group 5MA2 — Team 6

Team Members & Module Ownership:
1. Hassan Adnan ALHashim  — Project Manager & System Architect (Core Orchestration & MVC Integration)
2. Anas Almaghshi         — Database & Concurrency Engineer (app/database.py)
3. Mishary Al-Khalb       — AI & NL2SQL Engine Developer (app/nl2sql.py)
4. Hilan Alajmi           — ML & Hardware-Matching Developer (app/matcher.py)
5. Turki Al Sugair        — Desktop UI/UX & Frontend Developer (app/gui.py)
6. Salman Al Safwan       — QA & Documentation Lead (app/selftest.py, tests/)
"""

from .database import MYSQL_DDL_REFERENCE, TIME_SLOTS, ResourceDatabase, default_db_path
from .matcher import HardwareAndMLEngine
from .nl2sql import NL2SQLEngine

__version__ = "1.0.0"

__all__ = [
    "MYSQL_DDL_REFERENCE",
    "TIME_SLOTS",
    "HardwareAndMLEngine",
    "NL2SQLEngine",
    "ResourceDatabase",
    "default_db_path",
    "__version__",
]
