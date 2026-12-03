"""Natural language to SQL engine (Owner: Mishary Al-Khalb).

Translates conversational English into safe, schema-aware, parameterized
SQL SELECT queries.
"""

import datetime
import re
from typing import Any, Dict, List, Tuple

from .database import ResourceDatabase

class NL2SQLEngine:
    """Conversational Natural Language to SQL (NL2SQL) translator with safety guardrails."""

    def __init__(self, db: ResourceDatabase):
        self.db = db

    def translate(self, natural_query: str) -> Tuple[str, str]:
        """
        Translates a plain-text natural language question into a SQL SELECT query
        for display, with the parameter values filled in.
        Returns (sql_query, explanation).
        """
        sql, params, explanation = self.translate_parameterized(natural_query)
        return render_sql(sql, params), explanation

    def translate_parameterized(self, natural_query: str) -> Tuple[str, List[Any], str]:
        """
        Translates a natural language question into a parameterized SELECT query.
        Returns (sql_with_placeholders, params, explanation). User-derived values
        only ever travel in ``params``, never inside the SQL text.
        """
        q = natural_query.strip()
        q_low = q.lower()

        # 1. Block destructive intent immediately
        if re.search(r"\b(drop|delete|truncate|update|alter|destroy|wipe)\b", q_low):
            raise PermissionError("Blocked destructive command in natural language prompt. Only read-only queries are allowed.")

        # 2. Check if user is asking for current bookings / reservations / schedule
        if any(w in q_low for w in ["booking", "bookings", "reserved", "reservation", "schedule", "who booked"]):
            return (
                """SELECT b.booking_id, f.room_code, f.facility_name, u.full_name AS booked_by,
                          b.booking_date, b.time_slot, b.purpose, b.status
                   FROM bookings b
                   JOIN facilities f ON b.facility_id = f.facility_id
                   JOIN users u ON b.user_id = u.user_id
                   WHERE b.status = 'Confirmed'
                   ORDER BY b.booking_date, b.time_slot""",
                [],
                "Translated to JOIN query across bookings, facilities, and users for active reservations.",
            )

        # 3. Check if user is asking for audit logs / history
        if any(w in q_low for w in ["audit", "log", "logs", "trigger", "history"]):
            return (
                """SELECT log_id, event_type, booking_id, facility_id, user_id, details, logged_at
                   FROM audit_logs
                   ORDER BY log_id DESC LIMIT 25""",
                [],
                "Translated to audit_logs inspection query.",
            )

        # 4. Build dynamic WHERE clauses for facility & hardware search
        conditions: List[str] = []
        params: List[Any] = []
        notes: List[str] = []

        # VRAM extraction (e.g., "24gb", "at least 16 gb vram", "high vram", "gpu")
        vram_match = re.search(r"(\d+)\s*gb\s*(?:vram|gpu)?", q_low)
        if vram_match and ("ram" not in q_low or "vram" in q_low or int(vram_match.group(1)) in (6, 8, 12, 16, 24)):
            vram_val = int(vram_match.group(1))
            conditions.append("f.gpu_vram_gb >= ?")
            params.append(vram_val)
            notes.append(f"GPU VRAM >= {vram_val} GB")
        elif "high vram" in q_low or "high-vram" in q_low or "deep learning" in q_low or "rtx 4090" in q_low:
            conditions.append("f.gpu_vram_gb >= 16")
            notes.append("High-VRAM GPU (>= 16 GB)")

        # Display panel filter (IPS, OLED, TN)
        if "ips" in q_low:
            conditions.append("UPPER(f.display_panel) = 'IPS'")
            notes.append("Display Panel = IPS")
        elif "oled" in q_low:
            conditions.append("UPPER(f.display_panel) = 'OLED'")
            notes.append("Display Panel = OLED")

        # Facility type filter
        if "study room" in q_low or "study pod" in q_low or "quiet" in q_low:
            conditions.append("f.facility_type = 'Study Room'")
            notes.append("Type = Study Room")
        elif "ai" in q_low and "lab" in q_low:
            conditions.append("f.facility_type = 'AI Research Lab'")
            notes.append("Type = AI Research Lab")
        elif "workshop" in q_low or "robotics" in q_low or "hardware" in q_low and "lab" not in q_low:
            conditions.append("f.facility_type = 'Hardware Workshop'")
            notes.append("Type = Hardware Workshop")
        elif "computer lab" in q_low:
            conditions.append("f.facility_type = 'Computer Lab'")
            notes.append("Type = Computer Lab")

        # Capacity filter (e.g., "for 30 students", "capacity 25", "at least 20 seats")
        cap_match = re.search(r"(?:for|capacity|at least|seats|students)\s*(\d+)(?!\d)(?!\s*gb)", q_low)
        if not cap_match:
            cap_match = re.search(r"(\d+)\s*(?:students|seats|people)", q_low)
        if cap_match:
            cap_val = int(cap_match.group(1))
            conditions.append("f.capacity >= ?")
            params.append(cap_val)
            notes.append(f"Capacity >= {cap_val}")

        # Software keyword filter
        for sw in ["pytorch", "tensorflow", "langchain", "mysql", "pyqt", "blender", "ros2", "matlab", "plantuml"]:
            if sw in q_low:
                conditions.append("LOWER(f.installed_software) LIKE ?")
                params.append(f"%{sw}%")
                notes.append(f"Software includes '{sw}'")

        # Availability check for a specific time slot (e.g. "08:00", "10:00", "available")
        slot_filter = None
        open_slots = self.db.get_time_slots()
        for slot in open_slots:
            start_hr = slot.split(" - ")[0]
            if start_hr in q_low or start_hr.replace(":00", "") + "am" in q_low.replace(" ", ""):
                slot_filter = slot
                break

        if "available" in q_low or "free" in q_low or slot_filter:
            today = datetime.date.today().isoformat()
            default_slot = "10:00 - 12:00" if "10:00 - 12:00" in open_slots else (open_slots or ["10:00 - 12:00"])[0]
            target_slot = slot_filter or default_slot
            conditions.append(
                """f.facility_id NOT IN (
                    SELECT b.facility_id FROM bookings b
                    WHERE b.booking_date = ? AND b.time_slot = ? AND b.status = 'Confirmed'
                )"""
            )
            params.extend([today, target_slot])
            notes.append(f"Available on {today} ({target_slot})")

        # Rooms closed by an administrator never show up in search results.
        where_sql = "WHERE " + " AND ".join(["f.is_active = 1"] + conditions)
        sql = f"""SELECT f.room_code, f.facility_name, f.facility_type, f.building,
                         f.capacity, f.gpu_model, f.gpu_vram_gb, f.display_panel, f.ram_gb, f.installed_software
                  FROM facilities f
                  {where_sql}
                  ORDER BY f.gpu_vram_gb DESC, f.capacity DESC"""

        explanation = (
            "Applied filters: " + ", ".join(notes)
            if notes
            else "Retrieved all university facilities ordered by GPU VRAM and seating capacity."
        )
        return sql, params, explanation

    def query(self, natural_query: str) -> Tuple[str, str, List[Dict[str, Any]]]:
        """Translates and runs a question. Returns (display_sql, explanation, rows)."""
        sql, params, explanation = self.translate_parameterized(natural_query)
        rows = self.db.execute_readonly_sql(sql, params)
        return render_sql(sql, params), explanation, rows


def render_sql(sql: str, params: List[Any]) -> str:
    """Fills ``?`` placeholders with quoted literals, for showing the query to a user only.

    The rendered text is never executed; execution always uses the parameters.
    """
    parts = sql.split("?")
    if len(parts) - 1 != len(params):
        raise ValueError("Placeholder count does not match parameter count.")
    out = [parts[0]]
    for value, tail in zip(params, parts[1:]):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            out.append(str(value))
        else:
            out.append("'" + str(value).replace("'", "''") + "'")
        out.append(tail)
    return "".join(out)
