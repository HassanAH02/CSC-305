"""AI search: plain-English questions about rooms, courses, people and bookings (NL2SQL)."""

from __future__ import annotations

from typing import Any

from flask import Blueprint, request

from ...nl2sql import SUGGESTIONS, NotUnderstoodError
from ..core import NavItem, current_user, login_required, register_nav, render, services, t

bp = Blueprint("search", __name__)


@bp.get("/search")
@login_required
def index() -> Any:
    svc = services()
    question = request.args.get("q", "").strip()
    result = None
    error = None
    if question:
        svc.nl2sql.set_user(current_user())
        try:
            sql, explanation, rows = svc.nl2sql.query(question)
        except NotUnderstoodError as exc:
            error = str(exc)
        except PermissionError as exc:
            error = str(exc)
        except Exception as exc:  # noqa: BLE001 - show any engine problem to the user
            error = t("The search failed: {error}", error=str(exc)[:300])
        else:
            columns = list(rows[0].keys()) if rows else []
            result = {"sql": sql, "explanation": explanation, "rows": rows[:500], "columns": columns,
                      "total": len(rows)}
    return render("search/index.html", title=t("AI search"), question=question, result=result, error=error,
                  suggestions=SUGGESTIONS, engine=svc.nl2sql.llm.status() if hasattr(svc.nl2sql.llm, "status") else "")


def register(app: Any) -> None:
    app.register_blueprint(bp)
    register_nav(NavItem("search", "search.index", "AI search", "sparkle", "Main", order=2, mobile=True))
