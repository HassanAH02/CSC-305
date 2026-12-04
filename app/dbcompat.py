"""PostgreSQL support behind the sqlite3 interface the services already use.

Every service (bookings, accounts, academics, advisor, security, AI search)
talks to ``db.conn`` with SQLite-flavoured SQL: ``?`` placeholders,
``INSERT OR IGNORE``, ``GROUP_CONCAT``, ``rowid``, ``cur.lastrowid`` and
``sqlite3.Row`` results. :class:`PgConnection` wraps a psycopg 3 connection
and offers that same interface, rewriting each statement on the fly, so the
whole application runs unchanged on a PostgreSQL server:

    db = ResourceDatabase("postgresql://user:pass@host:5432/university")

Only the SQLite constructs this code base uses are translated; the list is in
:func:`translate`. Errors are re-raised as the matching ``sqlite3`` exception
(``IntegrityError`` for a unique-key clash) so existing ``except`` clauses
keep working. psycopg is an optional dependency: ``pip install -e ".[postgres]"``.
"""

from __future__ import annotations

import decimal
import re
import sqlite3
import threading
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

URL_PREFIXES = ("postgresql://", "postgres://")


def is_postgres_url(target: Optional[str]) -> bool:
    return bool(target) and str(target).lower().startswith(URL_PREFIXES)


# -----------------------------------------------------------------------------
# Rows that behave like sqlite3.Row
# -----------------------------------------------------------------------------

class Row(tuple):
    """Tuple with name lookup, ``keys()`` and ``dict(row)`` support, like sqlite3.Row."""

    _names: Tuple[str, ...] = ()

    def __new__(cls, names: Tuple[str, ...], values: Iterable[Any]) -> "Row":
        obj = super().__new__(cls, values)
        obj._names = names
        return obj

    def keys(self) -> List[str]:
        return list(self._names)

    def __getitem__(self, key: Any) -> Any:  # type: ignore[override]
        if isinstance(key, str):
            try:
                return tuple.__getitem__(self, self._names.index(key))
            except ValueError:
                lowered = key.lower()
                for i, name in enumerate(self._names):
                    if name.lower() == lowered:
                        return tuple.__getitem__(self, i)
                raise IndexError(f"No item with that key: {key}") from None
        return tuple.__getitem__(self, key)


def _plain(value: Any) -> Any:
    """Numbers come back as Python int/float, the way SQLite returns them."""
    if isinstance(value, decimal.Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


# -----------------------------------------------------------------------------
# SQL translation
# -----------------------------------------------------------------------------

_TOKEN = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|--[^\n]*|/\*.*?\*/|\?|%|[^'\"?%/-]+|.", re.S)
_STRFTIME = {"%Y": "YYYY", "%m": "MM", "%d": "DD", "%H": "HH24", "%M": "MI", "%S": "SS", "%j": "DDD", "%W": "IW"}


def _split_code(sql: str) -> List[Tuple[bool, str]]:
    """Split into (is_code, text) chunks; string literals stay as-is, comments are dropped."""
    out: List[Tuple[bool, str]] = []
    for m in _TOKEN.finditer(sql):
        tok = m.group(0)
        if tok.startswith("--") or tok.startswith("/*"):
            out.append((True, " "))
        elif tok.startswith("'"):
            out.append((False, tok))
        else:
            out.append((True, tok))
    return out


def strip_comments(sql: str) -> str:
    return "".join(t for _c, t in _split_code(sql))


def _find_call(sql: str, name: str, start: int = 0) -> Optional[Tuple[int, int, List[str]]]:
    """Locate ``name(`` ... ``)``; returns (start, end, top-level arguments)."""
    m = re.compile(r"\b" + name + r"\s*\(", re.I).search(sql, start)
    if not m:
        return None
    depth, i, args, arg_start, quote = 1, m.end(), [], m.end(), False
    while i < len(sql) and depth:
        ch = sql[i]
        if ch == "'":
            quote = not quote
        elif not quote:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    args.append(sql[arg_start:i].strip())
                    break
            elif ch == "," and depth == 1:
                args.append(sql[arg_start:i].strip())
                arg_start = i + 1
        i += 1
    return m.start(), i + 1, args


def _rewrite_calls(sql: str, name: str, fn) -> str:
    pos = 0
    while True:
        found = _find_call(sql, name, pos)
        if not found:
            return sql
        start, end, args = found
        replacement = fn(args)
        if replacement is None:
            pos = end
            continue
        sql = sql[:start] + replacement + sql[end:]
        pos = start + len(replacement)


def _group_concat(args: List[str]) -> str:
    expr = args[0]
    distinct = ""
    if expr.upper().startswith("DISTINCT "):
        distinct, expr = "DISTINCT ", expr[9:].strip()
    sep = args[1] if len(args) > 1 else "','"
    return f"STRING_AGG({distinct}CAST({expr} AS TEXT), {sep})"


def _strftime(args: List[str]) -> str:
    fmt = args[0].strip("'")
    for k, v in _STRFTIME.items():
        fmt = fmt.replace(k, v)
    value = args[1] if len(args) > 1 else "'now'"
    ts = "LOCALTIMESTAMP" if value.lower() == "'now'" else f"CAST({value} AS TIMESTAMP)"
    return f"TO_CHAR({ts}, '{fmt}')"


def _datetime(args: List[str]) -> Optional[str]:
    if not args or not args[0]:
        return None
    if args[0].lower() == "'now'":
        return "TO_CHAR(LOCALTIMESTAMP, 'YYYY-MM-DD HH24:MI:SS')"
    return f"TO_CHAR(CAST({args[0]} AS TIMESTAMP), 'YYYY-MM-DD HH24:MI:SS')"


def _date(args: List[str]) -> Optional[str]:
    if len(args) != 1 or not args[0]:
        return None
    if args[0].lower() == "'now'":
        return "TO_CHAR(CURRENT_DATE, 'YYYY-MM-DD')"
    return f"TO_CHAR(CAST({args[0]} AS DATE), 'YYYY-MM-DD')"


def _glob_regex(pattern: str) -> str:
    out = []
    for ch in pattern:
        if ch == "*":
            out.append(".*")
        elif ch == "?":
            out.append(".")
        elif ch in "[]-^":
            out.append(ch)
        else:
            out.append(re.escape(ch))
    return "".join(out)


def _minmax(func: str):
    def fn(args: List[str]) -> Optional[str]:
        if len(args) < 2:
            return None  # aggregate MIN/MAX: unchanged
        return f"{func}({', '.join(args)})"
    return fn


class Translator:
    """Rewrites SQLite statements for PostgreSQL. ``schema`` gives key columns for the rewrites."""

    def __init__(self) -> None:
        self.serial_pk: Dict[str, str] = {}          # table -> serial primary-key column
        self.primary_keys: Dict[str, List[str]] = {}  # table -> primary-key columns

    def code_only(self, sql: str, params: bool, named: bool = False) -> str:
        parts = []
        for is_code, text in _split_code(sql):
            if not is_code:
                parts.append(text.replace("%", "%%") if params else text)
                continue
            if text == "?":
                parts.append("%s")
            elif text == "%":
                parts.append("%%" if params else "%")
            else:
                text = re.sub(r"\bINTEGER PRIMARY KEY AUTOINCREMENT\b", "SERIAL PRIMARY KEY", text, flags=re.I)
                text = re.sub(r"\browid\b", "ctid", text, flags=re.I)
                text = re.sub(r"\bBLOB\b", "BYTEA", text, flags=re.I)
                text = re.sub(r"\bIFNULL\b", "COALESCE", text, flags=re.I)
                text = re.sub(r"\bLIKE\b", "ILIKE", text, flags=re.I)
                if named:
                    text = re.sub(r"(?<![:\w]):([A-Za-z_]\w*)", r"%(\1)s", text)
                text = re.sub(r"\bBEGIN\s+(IMMEDIATE|EXCLUSIVE|DEFERRED)\b", "BEGIN", text, flags=re.I)
                parts.append(text)
        return "".join(parts)

    def translate(self, sql: str, params: bool = True, named: bool = False) -> Tuple[str, Optional[str]]:
        """Return (postgres_sql, returning_column_for_lastrowid)."""
        text = strip_comments(sql).strip().rstrip(";").strip()
        upper = text.upper()
        m = re.match(r"PRAGMA\s+table_info\s*\(\s*(\w+)\s*\)", text, re.I)
        if m:
            return ("SELECT column_name AS name, data_type AS type FROM information_schema.columns "
                    f"WHERE table_schema = current_schema() AND table_name = '{m.group(1).lower()}' "
                    "ORDER BY ordinal_position"), None
        if upper.startswith("PRAGMA"):
            return "", None
        text = re.sub(r"\blast_insert_rowid\s*\(\s*\)", "lastval()", text, flags=re.I)
        text = re.sub(r"\bsqlite_master\b",
                      "(SELECT table_name AS name, table_name AS tbl_name, 'table' AS type, '' AS sql "
                      "FROM information_schema.tables WHERE table_schema = current_schema()) AS sqlite_master",
                      text)
        text = re.sub(r"\bGLOB\s+'([^']*)'", lambda m: "~ '^" + _glob_regex(m.group(1)) + "$'", text, flags=re.I)
        # functions (before placeholders, they never contain ?)
        text = _rewrite_calls(text, "GROUP_CONCAT", _group_concat)
        text = _rewrite_calls(text, "strftime", _strftime)
        text = _rewrite_calls(text, "julianday",
                              lambda a: f"(EXTRACT(EPOCH FROM CAST({a[0]} AS TIMESTAMP)) / 86400.0)")
        text = _rewrite_calls(text, "datetime", _datetime)
        text = _rewrite_calls(text, "date", _date)
        text = _rewrite_calls(text, "MAX", _minmax("GREATEST"))
        text = _rewrite_calls(text, "MIN", _minmax("LEAST"))
        text = re.sub(r"DEFAULT\s+CURRENT_TIMESTAMP",
                      "DEFAULT (TO_CHAR(CURRENT_TIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'))", text, flags=re.I)
        returning = None
        m = re.match(r"INSERT\s+OR\s+(IGNORE|REPLACE)\s+INTO\s+(\w+)\s*(\(([^)]*)\))?", text, re.I)
        if m:
            mode, table = m.group(1).upper(), m.group(2).lower()
            text = re.sub(r"^INSERT\s+OR\s+(IGNORE|REPLACE)\s+INTO", "INSERT INTO", text, flags=re.I)
            if mode == "IGNORE":
                text += " ON CONFLICT DO NOTHING"
            else:
                cols = [c.strip() for c in (m.group(4) or "").split(",") if c.strip()]
                keys = self.primary_keys.get(table) or cols[:1]
                updates = [c for c in cols if c not in keys]
                action = ("DO UPDATE SET " + ", ".join(f"{c} = EXCLUDED.{c}" for c in updates)) if updates else "DO NOTHING"
                text += f" ON CONFLICT ({', '.join(keys)}) {action}"
        m = re.match(r"INSERT\s+INTO\s+(\w+)", text, re.I)
        if m and " RETURNING " not in text.upper():
            pk = self.serial_pk.get(m.group(1).lower())
            if pk:
                text += f" RETURNING {pk}"
                returning = pk
        return self.code_only(text, params, named), returning


def split_script(script: str) -> List[str]:
    """Split a SQL script into statements, dropping SQLite-only trigger blocks."""
    text = strip_comments(script)
    text = re.sub(r"CREATE\s+TRIGGER\b.*?\bEND\s*;", "", text, flags=re.S | re.I)
    statements, current = [], []
    for is_code, chunk in _split_code(text):
        if is_code and ";" in chunk:
            pieces = chunk.split(";")
            for piece in pieces[:-1]:
                current.append(piece)
                statements.append("".join(current))
                current = []
            current.append(pieces[-1])
        else:
            current.append(chunk)
    statements.append("".join(current))
    return [s.strip() for s in statements if s.strip()]


# -----------------------------------------------------------------------------
# Connection and cursor
# -----------------------------------------------------------------------------

def _wrap_error(exc: Exception) -> Exception:
    import psycopg

    if isinstance(exc, psycopg.errors.IntegrityError):
        return sqlite3.IntegrityError(str(exc).strip())
    if isinstance(exc, (psycopg.errors.SyntaxError, psycopg.errors.UndefinedColumn,
                        psycopg.errors.UndefinedTable, psycopg.errors.UndefinedFunction)):
        return sqlite3.OperationalError(str(exc).strip())
    return sqlite3.DatabaseError(str(exc).strip())


class PgCursor:
    def __init__(self, conn: "PgConnection"):
        self.connection = conn
        self._rows: List[Row] = []
        self._pos = 0
        self.lastrowid: Optional[int] = None
        self.rowcount = -1
        self.description: Optional[List[Tuple[Any, ...]]] = None

    def execute(self, sql: str, params: Sequence[Any] = ()) -> "PgCursor":
        params = tuple(params) if not isinstance(params, dict) else params
        m = re.match(r"\s*(SAVEPOINT|RELEASE)(?:\s+SAVEPOINT)?\s+(\w+)\s*;?\s*$", sql, re.I)
        if m:
            return self._savepoint(m.group(1).upper(), m.group(2))
        if re.match(r"\s*UPDATE\s+OR\s+IGNORE\b", sql, re.I):
            return self._update_or_ignore(re.sub(r"^\s*UPDATE\s+OR\s+IGNORE\b", "UPDATE", sql, flags=re.I), params)
        pg_sql, returning = self.connection.translator.translate(sql, params=True, named=isinstance(params, dict))
        self._rows, self._pos, self.description = [], 0, None
        if not pg_sql:
            return self
        with self.connection._lock:
            try:
                cur = self.connection.raw.execute(pg_sql, params)
            except Exception as exc:  # noqa: BLE001 - re-raised as sqlite3 errors
                import psycopg

                if isinstance(exc, psycopg.Error):
                    raise _wrap_error(exc) from exc
                raise
            self.rowcount = cur.rowcount
            if cur.description:
                names = tuple(d.name for d in cur.description)
                self.description = [(n, None, None, None, None, None, None) for n in names]
                self._rows = [Row(names, (_plain(v) for v in r)) for r in cur.fetchall()]
            if returning:
                self.lastrowid = self._rows[0][0] if self._rows else None
                self._rows, self.description = [], None
        return self

    def _savepoint(self, verb: str, name: str) -> "PgCursor":
        """SQLite lets SAVEPOINT start a transaction and RELEASE of that savepoint commit it."""
        conn = self.connection
        with conn._lock:
            if verb == "SAVEPOINT":
                if not conn.in_transaction:
                    conn.raw.execute("BEGIN")
                    conn._outer_savepoints.add(name.lower())
                conn.raw.execute(f"SAVEPOINT {name}")
            else:
                conn.raw.execute(f"RELEASE SAVEPOINT {name}")
                if name.lower() in conn._outer_savepoints:
                    conn._outer_savepoints.discard(name.lower())
                    if conn.in_transaction:
                        conn.raw.execute("COMMIT")
        return self

    def _update_or_ignore(self, sql: str, params: Any) -> "PgCursor":
        """SQLite's UPDATE OR IGNORE: skip the update when it would break a UNIQUE constraint.

        PostgreSQL has no such clause, so run a plain UPDATE inside a savepoint
        (when a transaction is open) and swallow the unique violation.
        """
        conn = self.connection
        with conn._lock:
            savepoint = conn.in_transaction
            if savepoint:
                conn.raw.execute("SAVEPOINT update_or_ignore")
            try:
                self.execute(sql, params)
            except sqlite3.IntegrityError:
                if savepoint:
                    conn.raw.execute("ROLLBACK TO SAVEPOINT update_or_ignore")
                self.rowcount = 0
            if savepoint:
                conn.raw.execute("RELEASE SAVEPOINT update_or_ignore")
        return self

    def executemany(self, sql: str, seq: Iterable[Sequence[Any]]) -> "PgCursor":
        count = 0
        for params in seq:
            self.execute(sql, params)
            count += max(self.rowcount, 0)
        self.rowcount = count
        return self

    def executescript(self, script: str) -> "PgCursor":
        self.connection.executescript(script)
        return self

    def fetchone(self) -> Optional[Row]:
        if self._pos >= len(self._rows):
            return None
        row = self._rows[self._pos]
        self._pos += 1
        return row

    def fetchall(self) -> List[Row]:
        rows = self._rows[self._pos:]
        self._pos = len(self._rows)
        return rows

    def fetchmany(self, size: int = 1) -> List[Row]:
        rows = self._rows[self._pos:self._pos + size]
        self._pos += len(rows)
        return rows

    def __iter__(self) -> Iterator[Row]:
        while True:
            row = self.fetchone()
            if row is None:
                return
            yield row

    def close(self) -> None:
        self._rows = []


class PgConnection:
    """A psycopg connection that looks like an autocommit ``sqlite3.Connection``."""

    def __init__(self, url: str, schema: Optional[str] = None):
        try:
            import psycopg
        except ImportError as exc:  # pragma: no cover - depends on the install
            raise RuntimeError('PostgreSQL support needs psycopg: pip install -e ".[postgres]"') from exc
        self.url = url
        self.raw = psycopg.connect(url, autocommit=True)
        self._lock = threading.RLock()
        self.row_factory = None
        self._outer_savepoints: set = set()
        self.translator = Translator()
        self.schema = schema
        if schema:
            self.raw.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
            self.raw.execute(f'SET search_path TO "{schema}"')
        self.refresh_keys()

    is_postgres = True

    @property
    def in_transaction(self) -> bool:
        from psycopg.pq import TransactionStatus

        return self.raw.info.transaction_status != TransactionStatus.IDLE

    def refresh_keys(self) -> None:
        """Learn serial and primary-key columns (used for lastrowid and INSERT OR REPLACE)."""
        rows = self.raw.execute(
            """
            SELECT tc.table_name, kcu.column_name, c.column_default
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
              ON kcu.constraint_name = tc.constraint_name AND kcu.table_schema = tc.table_schema
            JOIN information_schema.columns c
              ON c.table_schema = tc.table_schema AND c.table_name = tc.table_name AND c.column_name = kcu.column_name
            WHERE tc.constraint_type = 'PRIMARY KEY' AND tc.table_schema = current_schema()
            ORDER BY tc.table_name, kcu.ordinal_position
            """).fetchall()
        serial: Dict[str, str] = {}
        pks: Dict[str, List[str]] = {}
        for table, column, default in rows:
            pks.setdefault(table, []).append(column)
            if default and str(default).startswith("nextval("):
                serial[table] = column
        self.translator.serial_pk, self.translator.primary_keys = serial, pks

    def cursor(self) -> PgCursor:
        return PgCursor(self)

    def execute(self, sql: str, params: Sequence[Any] = ()) -> PgCursor:
        cur = PgCursor(self).execute(sql, params)
        if re.match(r"\s*(CREATE|ALTER)\s+TABLE", sql, re.I):
            self.refresh_keys()
        return cur

    def executemany(self, sql: str, seq: Iterable[Sequence[Any]]) -> PgCursor:
        return PgCursor(self).executemany(sql, seq)

    def executescript(self, script: str) -> PgCursor:
        for statement in split_script(script):
            pg_sql, _ = self.translator.translate(statement, params=False)
            if pg_sql:
                with self._lock:
                    try:
                        self.raw.execute(pg_sql)
                    except Exception as exc:  # noqa: BLE001
                        import psycopg

                        if isinstance(exc, psycopg.Error):
                            raise _wrap_error(exc) from exc
                        raise
        self.refresh_keys()
        return PgCursor(self)

    def run_native(self, sql: str) -> None:
        """Run PostgreSQL SQL as written (no translation), e.g. trigger functions."""
        with self._lock:
            self.raw.execute(sql)

    def commit(self) -> None:
        if self.in_transaction:
            self.raw.execute("COMMIT")

    def rollback(self) -> None:
        if self.in_transaction:
            self.raw.execute("ROLLBACK")

    def close(self) -> None:
        self.raw.close()

    def drop_schema(self) -> None:
        """Remove this connection's private schema (used by the PostgreSQL test run)."""
        if self.schema:
            self.raw.execute(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE')


# PostgreSQL versions of the two audit triggers in database.py.
PG_TRIGGERS = """
CREATE OR REPLACE FUNCTION trg_booking_insert_audit_fn() RETURNS trigger AS $$
BEGIN
    INSERT INTO audit_logs (event_type, booking_id, facility_id, user_id, details)
    VALUES ('BOOKING_CREATED', NEW.booking_id, NEW.facility_id, NEW.user_id,
            'Reserved slot ' || NEW.time_slot || ' on ' || NEW.booking_date || ' (' || NEW.purpose || ')');
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION trg_booking_cancel_audit_fn() RETURNS trigger AS $$
BEGIN
    IF NEW.status = 'Cancelled' AND OLD.status = 'Confirmed' THEN
        INSERT INTO audit_logs (event_type, booking_id, facility_id, user_id, details)
        VALUES ('BOOKING_CANCELLED', NEW.booking_id, NEW.facility_id, NEW.user_id,
                'Cancelled reservation for slot ' || NEW.time_slot || ' on ' || NEW.booking_date);
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_booking_insert_audit ON bookings;
CREATE TRIGGER trg_booking_insert_audit AFTER INSERT ON bookings
    FOR EACH ROW EXECUTE FUNCTION trg_booking_insert_audit_fn();

DROP TRIGGER IF EXISTS trg_booking_cancel_audit ON bookings;
CREATE TRIGGER trg_booking_cancel_audit AFTER UPDATE OF status ON bookings
    FOR EACH ROW EXECUTE FUNCTION trg_booking_cancel_audit_fn();
"""
