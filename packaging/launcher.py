"""Entry point used by the PyInstaller desktop builds.

Uses the `app` package (app/__main__.py) when it exists. Otherwise it falls back
to the single-file prototype shipped in files.zip, working around two issues:
the prototype picks GUI vs. self-test by looking at $DISPLAY and stores its
SQLite file in the current directory. Neither works inside a macOS .app bundle
(no $DISPLAY, and the working directory is "/"), so for it this launcher:

* moves into a per-user data folder before the database is opened, and
* opens the GUI directly unless --self-test is passed.
"""

import os
import sys

APP_NAME = "Smart University Resource Optimizer"


def user_data_dir() -> str:
    if sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    elif sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    path = os.path.join(base, APP_NAME)
    os.makedirs(path, exist_ok=True)
    return path


def main() -> int:
    os.chdir(user_data_dir())

    # Restructured project: the `app` package has its own entry point that
    # handles --self-test and stores the database per user.
    try:
        from app.__main__ import main as app_main
    except ImportError:
        app_main = None
    if app_main is not None:
        return app_main() or 0

    # Legacy single-file prototype (from files.zip).
    import Smart_University_Resource_Optimizer as app

    if "--self-test" in sys.argv:
        return 0 if app.run_automated_verification_suite() else 1
    app.launch_desktop_gui()
    return 0


if __name__ == "__main__":
    sys.exit(main())
