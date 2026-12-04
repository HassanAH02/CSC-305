"""Blackboard Learn connector.

Talks to the Blackboard Learn REST API with a registered REST application
(application key + secret, OAuth 2 client-credentials grant):

* ``POST /learn/api/public/v1/oauth2/token``            access token
* ``GET  /learn/api/public/v1/terms``                    terms
* ``GET  /learn/api/public/v3/courses``                  courses (paged)
* ``GET  /learn/api/public/v1/courses/{id}/users``       instructors and roster size

Standard library only (``urllib``). The HTTP layer is a small injectable
*transport* so the same code runs against a real server, the built-in sample
catalogue (``sample_transport``, used when no server is configured) and tests.

Configuration: the server URL and application key come from the settings
file (``blackboard_url``, ``blackboard_app_key``) or the ``BLACKBOARD_URL`` /
``BLACKBOARD_APP_KEY`` environment variables. The secret is read from
``BLACKBOARD_APP_SECRET`` or typed in the sync dialog, and is never saved.
"""

from __future__ import annotations

import base64
import datetime
import json
import os
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from .academics import TERM_NAMES, CourseRecord, ScheduleReport, classify_course

TOKEN_PATH = "/learn/api/public/v1/oauth2/token"
TERMS_PATH = "/learn/api/public/v1/terms"
COURSES_PATH = "/learn/api/public/v3/courses"
COURSE_USERS_PATH = "/learn/api/public/v1/courses/{course_id}/users"
PAGE_LIMIT = 100
SAMPLE_URL = "sample://blackboard"

# (method, url, headers, body) -> (status, body)
Transport = Callable[[str, str, Dict[str, str], Optional[bytes]], Tuple[int, bytes]]


class BlackboardError(Exception):
    """Connection or API error; the message is safe to show to the user."""


@dataclass
class BlackboardConfig:
    base_url: str
    app_key: str = ""
    app_secret: str = ""

    @property
    def is_sample(self) -> bool:
        return self.base_url.startswith("sample://")

    @classmethod
    def sample(cls) -> "BlackboardConfig":
        return cls(SAMPLE_URL, "sample-key", "sample-secret")

    @classmethod
    def from_settings(cls, settings: Dict[str, Any], secret: Optional[str] = None) -> "BlackboardConfig":
        url = (settings.get("blackboard_url") or os.environ.get("BLACKBOARD_URL") or "").strip()
        key = (settings.get("blackboard_app_key") or os.environ.get("BLACKBOARD_APP_KEY") or "").strip()
        secret = secret if secret is not None else os.environ.get("BLACKBOARD_APP_SECRET", "")
        return cls(url, key, secret)

    def validate(self) -> None:
        if self.is_sample:
            return
        parsed = urllib.parse.urlparse(self.base_url)
        if parsed.scheme != "https" or not parsed.netloc:
            raise BlackboardError("Enter the Blackboard address as https://your-school.blackboard.com")
        if not self.app_key or not self.app_secret:
            raise BlackboardError("Enter the REST application key and secret from the Blackboard Developer Portal.")


def urllib_transport(timeout: float = 20.0) -> Transport:
    context = ssl.create_default_context()

    def send(method: str, url: str, headers: Dict[str, str], body: Optional[bytes]) -> Tuple[int, bytes]:
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=context) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read() or b""
        except (urllib.error.URLError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise BlackboardError(f"Could not reach Blackboard: {reason}")

    return send


def _api_message(status: int, body: bytes) -> str:
    try:
        data = json.loads(body.decode("utf-8") or "{}")
        detail = data.get("message") or data.get("error_description") or data.get("error") or ""
    except (ValueError, AttributeError):
        detail = ""
    hints = {
        400: "Blackboard rejected the request",
        401: "Blackboard did not accept the application key or secret",
        403: "This REST application is not allowed to read courses on this server (ask the Blackboard admin to "
             "register the application key and give its integration user course and term read rights)",
        404: "Blackboard API not found at this address",
        429: "Blackboard rate limit reached, try again in a few minutes",
    }
    text = hints.get(status, f"Blackboard returned HTTP {status}")
    return f"{text}." + (f" ({detail})" if detail else "")


class BlackboardClient:
    """Minimal read-only Blackboard Learn REST client."""

    def __init__(self, config: BlackboardConfig, transport: Optional[Transport] = None):
        config.validate()
        self.config = config
        self.transport = transport or urllib_transport()
        self._token: Optional[str] = None
        self._token_expires = 0.0
        self.requests = 0

    # ---------------------------------------------------------------- http
    def _url(self, path: str, params: Optional[Dict[str, Any]] = None) -> str:
        url = self.config.base_url.rstrip("/") + path
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        return url

    def token(self) -> str:
        if self._token and time.time() < self._token_expires - 30:
            return self._token
        creds = base64.b64encode(f"{self.config.app_key}:{self.config.app_secret}".encode()).decode()
        status, body = self._send("POST", self._url(TOKEN_PATH), {
            "Authorization": f"Basic {creds}",
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        }, b"grant_type=client_credentials")
        if status != 200:
            raise BlackboardError(_api_message(status, body))
        data = self._json(body)
        if not data.get("access_token"):
            raise BlackboardError("Blackboard did not return an access token.")
        self._token = data["access_token"]
        self._token_expires = time.time() + float(data.get("expires_in", 3600))
        return self._token

    def _send(self, method: str, url: str, headers: Dict[str, str], body: Optional[bytes]) -> Tuple[int, bytes]:
        self.requests += 1
        return self.transport(method, url, headers, body)

    @staticmethod
    def _json(body: bytes) -> Dict[str, Any]:
        try:
            return json.loads(body.decode("utf-8") or "{}")
        except ValueError:
            raise BlackboardError("Blackboard sent a response that is not JSON. Check the server address.")

    def get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        url = path if path.startswith(("http://", "https://", "sample://")) else self._url(path, params)
        for attempt in range(2):
            status, body = self._send("GET", url, {"Authorization": f"Bearer {self.token()}",
                                                   "Accept": "application/json"}, None)
            if status == 401 and attempt == 0:        # token expired: fetch a new one once
                self._token = None
                continue
            if status != 200:
                raise BlackboardError(_api_message(status, body))
            return self._json(body)
        raise BlackboardError(_api_message(401, b""))

    def paged(self, path: str, params: Optional[Dict[str, Any]] = None, max_pages: int = 200) -> Iterator[Dict[str, Any]]:
        params = dict(params or {})
        params.setdefault("limit", PAGE_LIMIT)
        data = self.get(path, params)
        for _ in range(max_pages):
            yield from data.get("results", [])
            nxt = (data.get("paging") or {}).get("nextPage")
            if not nxt:
                return
            # nextPage is a server-relative path including the query string
            data = self.get(self.config.base_url.rstrip("/") + nxt if nxt.startswith("/") else nxt)

    # ---------------------------------------------------------------- data
    def terms(self) -> List[Dict[str, Any]]:
        return list(self.paged(TERMS_PATH, {"fields": "id,externalId,name,availability"}))

    def courses(self) -> List[Dict[str, Any]]:
        return list(self.paged(COURSES_PATH, {
            "fields": "id,courseId,externalId,name,termId,organization,availability,enrollment"}))

    def instructors(self, course_pk: str) -> List[str]:
        names = []
        path = COURSE_USERS_PATH.format(course_id=urllib.parse.quote(course_pk, safe="_:"))
        for m in self.paged(path, {"role": "Instructor", "expand": "user", "fields": "user.name"}):
            name = (m.get("user") or {}).get("name") or {}
            full = " ".join(p for p in (name.get("title"), name.get("given"), name.get("family")) if p)
            if full:
                names.append(full)
        return names

    def student_count(self, course_pk: str) -> int:
        path = COURSE_USERS_PATH.format(course_id=urllib.parse.quote(course_pk, safe="_:"))
        return sum(1 for _ in self.paged(path, {"role": "Student", "fields": "id"}))


# ---------------------------------------------------------------------------
# Mapping Blackboard data to terms and course sections
# ---------------------------------------------------------------------------

_CODE_RE = re.compile(r"^\s*([A-Za-z]{2,5})[\s_.-]?(\d{3}[A-Za-z]?)(?:[\s_.-]+([0-9]{1,3}[A-Za-z0-9]{0,3}))?")


def parse_course_code(course_id: str, name: str = "") -> Tuple[str, str]:
    """('CS 101', '01') from Blackboard ids like 'CS101-01-2026-1' or 'CSC305_5MA2'."""
    for text in (course_id or "", name or ""):
        m = _CODE_RE.match(text)
        if m:
            section = m.group(3) or "01"
            if re.fullmatch(r"20\d\d", section):          # 'CS101-2026' has no section
                section = "01"
            return f"{m.group(1).upper()} {m.group(2).upper()}", section.upper()
    return (course_id or name or "COURSE").strip()[:20], "01"


def clean_title(name: str, code: str) -> str:
    title = name or code
    compact = code.replace(" ", "")
    title = re.sub(rf"^\s*({re.escape(code)}|{re.escape(compact)})[\s:._-]*(\d{{1,3}}\b)?[\s:._-]*", "", title,
                   flags=re.IGNORECASE)
    title = re.sub(r"\s*\((section|sec\.?)\s*[^)]*\)\s*$", "", title, flags=re.IGNORECASE)
    return title.strip() or code


def _term_range(bb_term: Dict[str, Any]) -> Optional[Tuple[datetime.date, datetime.date]]:
    duration = ((bb_term.get("availability") or {}).get("duration") or {})
    try:
        start = datetime.date.fromisoformat(str(duration.get("start", ""))[:10])
        end = datetime.date.fromisoformat(str(duration.get("end", ""))[:10])
    except ValueError:
        return None
    return start, end


def _term_number_from_name(name: str) -> Optional[int]:
    n = name.lower()
    if any(w in n for w in ("first", "fall", "autumn", "term 1", "semester 1", "sem 1")):
        return 1
    if any(w in n for w in ("second", "spring", "term 2", "semester 2", "sem 2")):
        return 2
    return None


def link_terms(bb_terms: List[Dict[str, Any]], terms: List[Dict[str, Any]]) -> Dict[str, int]:
    """{blackboard term id: our term_id}, by date overlap, then by name."""
    links: Dict[str, int] = {}
    for bt in bb_terms:
        rng = _term_range(bt)
        best, best_days = None, 0
        if rng:
            for t in terms:
                s = max(rng[0], datetime.date.fromisoformat(t["start_date"]))
                e = min(rng[1], datetime.date.fromisoformat(t["end_date"]))
                days = (e - s).days
                if days > best_days:
                    best, best_days = t, days
        if best is None:
            number = _term_number_from_name(str(bt.get("name", "")))
            year = (terms[0]["academic_year"] if terms else "")
            name = str(bt.get("name", ""))
            if number and (not rng) and (year[:4] in name or year.replace("/", "-") in name or not re.search(r"20\d\d", name)):
                best = next((t for t in terms if t["term_number"] == number), None)
        if best is not None:
            links[str(bt.get("id"))] = best["term_id"]
    return links


@dataclass
class SyncReport:
    terms_found: int = 0
    courses_found: int = 0
    skipped: int = 0
    added: int = 0
    updated: int = 0
    term_links: Dict[int, str] = field(default_factory=dict)            # our term_id -> bb term id
    courses_by_term: Dict[int, List[CourseRecord]] = field(default_factory=dict)
    schedules: List[ScheduleReport] = field(default_factory=list)

    def summary(self) -> str:
        imported = sum(len(v) for v in self.courses_by_term.values())
        text = (f"Blackboard: {imported} course sections in {len(self.courses_by_term)} term(s) "
                f"({self.added} new, {self.updated} updated)")
        if self.skipped:
            text += f", {self.skipped} skipped (organizations, unavailable or other terms)"
        return text + "."


def import_catalog(client: BlackboardClient, terms: List[Dict[str, Any]], rosters: bool = True) -> SyncReport:
    """Read terms and courses from Blackboard and turn them into course sections per term."""
    report = SyncReport()
    bb_terms = client.terms()
    report.terms_found = len(bb_terms)
    links = link_terms(bb_terms, terms)
    for bb_id, term_id in links.items():
        report.term_links.setdefault(term_id, bb_id)
    for course in client.courses():
        report.courses_found += 1
        term_id = links.get(str(course.get("termId") or ""))
        available = str((course.get("availability") or {}).get("available", "Yes"))
        if course.get("organization") or term_id is None or available in ("No", "Disabled"):
            report.skipped += 1
            continue
        code, section = parse_course_code(str(course.get("courseId", "")), str(course.get("name", "")))
        title = clean_title(str(course.get("name", "")), code)
        kind, needs = classify_course(title)
        instructor, enrolled = "", 0
        if rosters and course.get("id"):
            names = client.instructors(str(course["id"]))
            instructor = ", ".join(names[:2])
            enrolled = client.student_count(str(course["id"]))
        report.courses_by_term.setdefault(term_id, []).append(CourseRecord(
            course_code=code, section=section, title=title, instructor=instructor, enrolled=enrolled,
            kind=kind, needs=needs, bb_course_id=str(course.get("id") or "") or None))
    return report


# ---------------------------------------------------------------------------
# Built-in sample catalogue (offline mode)
# ---------------------------------------------------------------------------

_INSTRUCTORS = [
    ("Dr.", "Faisal", "Alharbi"), ("Dr.", "Noura", "Alqahtani"), ("Dr.", "Khalid", "Alotaibi"),
    ("Dr.", "Reem", "Alshammari"), ("Dr.", "Omar", "Aldossary"), ("Dr.", "Sara", "Alzahrani"),
    ("Dr.", "Yousef", "Almutairi"), ("Dr.", "Lama", "Alghamdi"), ("Eng.", "Ahmed", "Alanazi"),
    ("Eng.", "Huda", "Alsubaie"), ("Dr.", "Majed", "Alshehri"), ("Dr.", "Amal", "Albuainain"),
]

# (code, title, sections, students per section) for each term
SAMPLE_CATALOG: Dict[int, List[Tuple[str, str, int, int]]] = {
    1: [
        ("CS 101", "Introduction to Programming", 3, 38),
        ("CS 101L", "Introduction to Programming Lab", 3, 24),
        ("CS 210", "Data Structures", 2, 34),
        ("CS 210L", "Data Structures Lab", 2, 25),
        ("CS 311", "Database Systems", 1, 36),
        ("CS 311L", "Database Systems Lab", 2, 30),
        ("CSC 305", "Software Engineering", 2, 40),
        ("CS 330", "Operating Systems", 1, 30),
        ("ARTI 303", "Programming for AI", 1, 28),
        ("ARTI 303L", "Programming for AI Lab", 1, 26),
        ("ARTI 410", "Deep Learning", 1, 22),
        ("CIS 220", "Systems Analysis and Design", 1, 32),
        ("CIS 340", "Web Development Lab", 2, 24),
        ("CE 201", "Digital Logic Design", 1, 30),
        ("CE 201L", "Digital Logic Design Lab", 1, 18),
        ("CE 350", "Embedded Systems", 1, 20),
        ("NET 230", "Computer Networks", 1, 30),
        ("NET 230L", "Computer Networks Lab", 1, 20),
        ("CYS 301", "Information Security", 1, 32),
        ("MATH 241", "Discrete Mathematics", 2, 40),
        ("MATH 100", "Pre-Calculus Mathematics", 2, 40),
        ("MATH 101", "Calculus I", 1, 38),
        ("MATH 210", "Linear Algebra", 1, 32),
        ("ENGL 101", "English Language I", 2, 40),
        ("PHYS 101", "General Physics I", 1, 38),
        ("ISLM 101", "Islamic Culture I", 1, 40),
        ("CS 499", "Senior Project Seminar", 2, 8),
        ("CIS 495", "Capstone Tutorial", 1, 9),
    ],
    2: [
        ("CS 102", "Object-Oriented Programming", 3, 36),
        ("CS 102L", "Object-Oriented Programming Lab", 3, 24),
        ("CS 220", "Algorithms", 2, 34),
        ("CS 320", "Software Testing and Quality", 1, 30),
        ("CS 320L", "Software Testing Lab", 2, 26),
        ("CSC 306", "Software Project Management", 1, 38),
        ("CS 340", "Human-Computer Interaction and Graphics", 1, 24),
        ("ARTI 304", "Machine Learning", 1, 28),
        ("ARTI 304L", "Machine Learning Lab", 2, 26),
        ("ARTI 420", "Natural Language Processing", 1, 22),
        ("ARTI 430", "Computer Vision", 1, 22),
        ("CIS 330", "Data Science and Analytics", 2, 30),
        ("CIS 350", "Enterprise Systems", 1, 32),
        ("CE 310", "Computer Architecture", 1, 30),
        ("CE 420", "IoT and Robotics Lab", 1, 18),
        ("NET 340", "Wireless Networks", 1, 26),
        ("CYS 320", "Ethical Hacking Lab", 1, 24),
        ("MATH 250", "Probability and Statistics", 2, 40),
        ("MATH 101", "Calculus I", 2, 36),
        ("MATH 102", "Calculus II", 1, 34),
        ("ENGL 101", "English Language I", 1, 30),
        ("ENGL 102", "English Language II", 2, 38),
        ("PHYS 102", "General Physics II", 1, 34),
        ("COMM 101", "Communication Skills", 1, 40),
        ("CS 499", "Senior Project Seminar", 2, 8),
        ("ARTI 495", "AI Research Seminar", 1, 9),
    ],
}


def _sample_data(year: int) -> Dict[str, Any]:
    from .academics import default_terms

    terms, courses, users = [], [], {}
    pk = 2000
    for spec in default_terms(year):
        n = spec["term_number"]
        tid = f"_{100 + n}_1"
        terms.append({"id": tid, "externalId": spec["code"], "name": f"{TERM_NAMES[n]} {spec['academic_year']}",
                      "availability": {"duration": {"type": "DateRange",
                                                    "start": spec["start_date"] + "T00:00:00.000Z",
                                                    "end": spec["end_date"] + "T23:59:59.000Z"}}})
        for i, (code, title, sections, students) in enumerate(SAMPLE_CATALOG[n]):
            for s in range(1, sections + 1):
                pk += 1
                cid = f"_{pk}_1"
                compact = code.replace(" ", "")
                courses.append({"id": cid, "courseId": f"{compact}-{s:02d}-{spec['code']}",
                                "externalId": f"{compact}-{s:02d}-{spec['code']}", "name": f"{code} - {title}",
                                "termId": tid, "organization": False, "availability": {"available": "Yes"}})
                t, g, f = _INSTRUCTORS[(i * 5 + s * 3 + n) % len(_INSTRUCTORS)]
                users[cid] = {"instructor": {"title": t, "given": g, "family": f},
                              "students": max(4, students - (s - 1) * 4)}
    # Entries the importer must skip: an organization and an unavailable course.
    courses.append({"id": "_9001_1", "courseId": "ORG-CCSIT-CLUB", "name": "CCSIT Students Club",
                    "termId": "_101_1", "organization": True, "availability": {"available": "Yes"}})
    courses.append({"id": "_9002_1", "courseId": "CS999-01-ARCHIVE", "name": "CS 999 - Archived Course",
                    "termId": "_101_1", "organization": False, "availability": {"available": "No"}})
    return {"terms": terms, "courses": courses, "users": users}


def sample_transport(year: Optional[int] = None, page_size: int = 25) -> Transport:
    """An offline Blackboard Learn server with a CCSIT course catalogue for both terms.

    It answers the same endpoints as a real server (with paging), so the
    connector runs the same code with or without a live Blackboard.
    """
    from .academics import academic_year_start

    data = _sample_data(year if year is not None else academic_year_start(datetime.date.today()))
    token = "sample-token"

    def page(results: List[Dict[str, Any]], path: str, query: Dict[str, List[str]]) -> Dict[str, Any]:
        offset = int((query.get("offset") or ["0"])[0])
        limit = min(int((query.get("limit") or [str(page_size)])[0]), page_size)
        body: Dict[str, Any] = {"results": results[offset:offset + limit]}
        if offset + limit < len(results):
            q = {k: v[0] for k, v in query.items()}
            q.update(offset=offset + limit, limit=limit)
            body["paging"] = {"nextPage": f"{path}?{urllib.parse.urlencode(q)}"}
        return body

    def send(method: str, url: str, headers: Dict[str, str], body: Optional[bytes]) -> Tuple[int, bytes]:
        parsed = urllib.parse.urlparse(url)
        path, query = parsed.path, urllib.parse.parse_qs(parsed.query)
        if parsed.netloc and not path.startswith("/"):
            path = "/" + path
        if method == "POST" and path == TOKEN_PATH:
            ok = headers.get("Authorization", "").startswith("Basic ") and body == b"grant_type=client_credentials"
            if not ok:
                return 400, b'{"error": "invalid_request"}'
            return 200, json.dumps({"access_token": token, "token_type": "bearer", "expires_in": 3599}).encode()
        if headers.get("Authorization") != f"Bearer {token}":
            return 401, b'{"status": 401, "message": "Unauthorized"}'
        if path == TERMS_PATH:
            return 200, json.dumps(page(data["terms"], path, query)).encode()
        if path == COURSES_PATH:
            return 200, json.dumps(page(data["courses"], path, query)).encode()
        m = re.fullmatch(r"/learn/api/public/v1/courses/([^/]+)/users", path)
        if m:
            info = data["users"].get(urllib.parse.unquote(m.group(1)))
            if info is None:
                return 404, b'{"status": 404, "message": "Course not found"}'
            role = (query.get("role") or [""])[0]
            if role == "Instructor":
                rows = [{"userId": "_1_1", "courseRoleId": "Instructor", "user": {"name": info["instructor"]}}]
            else:
                rows = [{"id": f"_{i}_1"} for i in range(info["students"])]
            return 200, json.dumps(page(rows, path, query)).encode()
        return 404, b'{"status": 404, "message": "Not found"}'

    return send
