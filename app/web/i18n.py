"""English / Arabic interface text.

Templates and views write the English text (``_("Book a room")``); this
module returns the Arabic version when the user picked Arabic. Text that is
not in the table stays in English, so a missing entry never breaks a page.
Values may contain ``{name}`` placeholders filled from keyword arguments.
"""

from __future__ import annotations

from typing import Any, Dict

from .i18n_ar import AR

LANGUAGES = {"en": "English", "ar": "العربية"}
TABLES: Dict[str, Dict[str, str]] = {"ar": AR}


def translate(text: str, lang: str = "en", **kwargs: Any) -> str:
    out = TABLES.get(lang, {}).get(text, text) if text else text
    if kwargs:
        try:
            out = out.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            out = text.format(**kwargs)
    return out


def best_language(accept_language: str) -> str:
    """Pick 'ar' or 'en' from a browser's Accept-Language header."""
    for part in (accept_language or "").split(","):
        code = part.split(";")[0].strip().lower()[:2]
        if code in LANGUAGES:
            return code
    return "en"
