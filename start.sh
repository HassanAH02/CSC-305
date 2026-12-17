#!/usr/bin/env sh
# Opens the full Smart University app with the full sample database.
#   ./start.sh          desktop app
#   ./start.sh --web    web version on http://127.0.0.1:8000 (needs: pip install -e ".[web]")
# Your changes are saved in database/my_university.db; delete it to start again from the full database.
cd "$(dirname "$0")" || exit 1
if [ ! -f database/my_university.db ]; then
    cp database/smart_university.db database/my_university.db || exit 1
fi
PY=python3
command -v python3 >/dev/null 2>&1 || PY=python
exec "$PY" -m app --db database/my_university.db "$@"
