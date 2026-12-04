"""Optional Claude-powered text-to-SQL for the AI Search page.

When an Anthropic API key is set (in the app's AI settings or the
``ANTHROPIC_API_KEY`` environment variable) and the ``anthropic`` package is
installed, questions are sent to Claude together with the database schema.
Claude answers with one SQLite SELECT statement, which still goes through
``ResourceDatabase.execute_readonly_sql`` (the read-only guard) before it runs.

Nothing here is required: without a key the built-in engine in ``nl2sql.py``
answers every question offline.
"""

import json
import os
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

MODEL = "claude-opus-5-5"

SYSTEM_PROMPT = """You turn questions about a university's room booking and course system into SQL.

The database is SQLite. Write exactly one read-only SELECT statement. Do not use WITH; use subqueries instead.
Never write INSERT, UPDATE, DELETE, DROP, ALTER, PRAGMA, ATTACH or more than one statement.
Never select password_hash, failed_attempts, locked_until, totp_secret or recovery_codes, and never read the
login_sessions, security_events, security_alerts, security_settings or password_history tables, nor the
student-record tables sis_grades, sis_charges, sis_payments, sis_fee_profiles, sis_requests or sis_notifications.
Add LIMIT 500 unless the query aggregates to a few rows.
Use readable column aliases (snake_case). Prefer the current term unless the question says otherwise.
Instructor names are stored as text in courses.instructor and match users.full_name for faculty.
course_meetings.weekday is 0 = Monday ... 6 = Sunday; classes run Sunday to Thursday.
Student usernames look like sYYPYnnn: YY entry year, P program digit (1 CS, 2 AI, 3 CIS, 4 CYS),
Y the year of study at import (1-4). "Math" means department Mathematics or codes MATH/STAT.
"Who" questions about a subject mean the instructors teaching it and the students registered in it.

Reply with only a JSON object, no prose and no code fence:
{"sql": "<the SELECT statement>", "explanation": "<one short sentence saying what the result shows>"}
If the question cannot be answered from this database, reply
{"sql": "", "explanation": "<why, in one sentence>"}"""


class ClaudeSQL:
    """Translates questions to SQL with Claude. ``available()`` is False without a key or SDK."""

    def __init__(self, db, api_key: Optional[str] = None, model: str = MODEL,
                 client_factory: Optional[Callable[[str], Any]] = None):
        self.db = db
        self._api_key = api_key
        self.model = model
        self._client_factory = client_factory
        self._client = None
        self._schema: Optional[str] = None

    # ---------------------------------------------------------- settings
    @property
    def api_key(self) -> str:
        return (self._api_key or os.environ.get("ANTHROPIC_API_KEY") or "").strip()

    def set_api_key(self, key: Optional[str]) -> None:
        self._api_key = (key or "").strip() or None
        self._client = None

    @staticmethod
    def sdk_installed() -> bool:
        try:
            import anthropic  # noqa: F401
        except ImportError:
            return False
        return True

    def available(self) -> bool:
        return bool(self.api_key) and (self._client_factory is not None or self.sdk_installed())

    def status(self) -> str:
        if not self.api_key:
            return "Built-in engine (offline)"
        if not self.available():
            return "Built-in engine: install the 'anthropic' package to use Claude"
        return f"Claude ({self.model})"

    # ------------------------------------------------------------ schema
    def schema(self) -> str:
        if self._schema is None:
            if getattr(self.db, "is_postgres", False):
                with self.db._lock:
                    cols = self.db.conn.execute(
                        "SELECT table_name, column_name, data_type FROM information_schema.columns "
                        "WHERE table_schema = current_schema() ORDER BY table_name, ordinal_position").fetchall()
                tables: Dict[str, List[str]] = {}
                for t, c, kind in cols:
                    tables.setdefault(t, []).append(f"    {c} {kind.upper()}")
                self._schema = "\n\n".join(f"CREATE TABLE {t} (\n" + ",\n".join(c) + "\n)" for t, c in tables.items())
                return self._schema
            with self.db._lock:
                rows = self.db.conn.execute(
                    "SELECT sql FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
                ).fetchall()
            self._schema = "\n\n".join(r[0] for r in rows if r[0])
        return self._schema

    def _client_for(self) -> Any:
        if self._client is None:
            if self._client_factory is not None:
                self._client = self._client_factory(self.api_key)
            else:
                import anthropic

                self._client = anthropic.Anthropic(api_key=self.api_key, timeout=45.0, max_retries=1)
        return self._client

    # --------------------------------------------------------- translate
    def translate(self, question: str, context: Dict[str, Any]) -> Tuple[str, str]:
        """Returns (sql, explanation). Raises ValueError when Claude cannot answer."""
        term = context.get("term") or {}
        facts = [f"Today is {context.get('today')}."]
        if term:
            facts.append(f"The current term is term_id {term.get('term_id')} ({term.get('name')}, "
                         f"{term.get('start_date')} to {term.get('end_date')}).")
        user = context.get("user")
        if user:
            facts.append(f"The person asking is user_id {user.get('user_id')} ({user.get('full_name')}, "
                         f"{user.get('role')}); 'my' and 'I' refer to them.")
        prompt = (f"Database schema:\n{self.schema()}\n\n{' '.join(facts)}\n\nQuestion: {question}")
        client = self._client_for()
        response = client.messages.create(
            model=self.model,
            max_tokens=4000,
            system=SYSTEM_PROMPT,
            output_config={"effort": "low"},
            messages=[{"role": "user", "content": prompt}],
        )
        if getattr(response, "stop_reason", "") == "refusal":
            raise ValueError("Claude declined this question.")
        text = "".join(getattr(b, "text", "") for b in response.content if getattr(b, "type", "") == "text")
        sql, explanation = parse_reply(text)
        if not sql:
            raise ValueError(explanation or "Claude could not answer this from the database.")
        check_sql(sql)
        return sql, explanation or "Answer written by Claude."


def parse_reply(text: str) -> Tuple[str, str]:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("Claude's reply was not understood.")
    data = json.loads(m.group(0))
    return str(data.get("sql") or "").strip().rstrip(";").strip(), str(data.get("explanation") or "").strip()


_FORBIDDEN = re.compile(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|REPLACE|ATTACH|DETACH|PRAGMA|VACUUM|CREATE)\b", re.I)


_SENSITIVE = re.compile(
    r"password_hash|failed_attempts|locked_until|totp_secret|recovery_codes|\btoken\b|"
    r"login_sessions|security_events|security_alerts|security_settings|password_history|"
    r"sis_grades|sis_charges|sis_payments|sis_fee_profiles|sis_requests|sis_notifications", re.I)
# Columns removed from any row Claude's SQL returns (e.g. from SELECT * FROM users).
SENSITIVE_COLUMNS = frozenset({"password_hash", "failed_attempts", "locked_until", "totp_secret", "recovery_codes"})


def scrub_rows(rows):
    """Drop credential columns from result rows."""
    return [{k: v for k, v in r.items() if k not in SENSITIVE_COLUMNS} for r in rows]


def check_sql(sql: str) -> None:
    """Extra guard on Claude's SQL, on top of the database's read-only check."""
    if ";" in sql:
        raise PermissionError("Only one statement is allowed.")
    if not re.match(r"^\s*SELECT\b", sql, re.I):
        raise PermissionError("Only SELECT queries are allowed.")
    if _FORBIDDEN.search(sql):
        raise PermissionError("Blocked a statement that could change the database.")
    if _SENSITIVE.search(sql):
        raise PermissionError("Passwords, sign-in security data, grades, fees and student requests are never shown "
                              "in search results.")
