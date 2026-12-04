"""Command-line entry point: ``python -m app`` or ``smart-university-optimizer``."""

import argparse
import os
import sys
from typing import List, Optional

from . import __version__


def has_display() -> bool:
    """True when a GUI window can be opened.

    Only Linux/BSD (X11 or Wayland) depend on DISPLAY / WAYLAND_DISPLAY.
    Windows and macOS always have a desktop session available, and the
    variables are normally unset there, so they must not be checked.
    """
    if sys.platform.startswith("win") or sys.platform == "darwin":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="smart-university-optimizer",
        description="Smart University Resource Optimizer (CSC 305, Group 5MA2 Team 6)",
    )
    parser.add_argument("--self-test", action="store_true", help="run the headless verification suite and exit")
    parser.add_argument("--db", metavar="PATH_OR_URL",
                        help="SQLite database file or postgresql:// URL (default: per-user data folder)")
    parser.add_argument("--web", action="store_true", help="serve the web version instead of opening the desktop app")
    parser.add_argument("--host", default=os.environ.get("SURO_HOST", "127.0.0.1"),
                        help="web: address to listen on (0.0.0.0 = every network interface)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("SURO_PORT", "8000")), help="web: port")
    parser.add_argument("--threads", type=int, default=8, help="web: worker threads")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args(argv)

    if args.self_test:
        from .selftest import run_automated_verification_suite

        return 0 if run_automated_verification_suite() else 1

    if args.web:
        try:
            from .web import run
        except ImportError as exc:
            print(f"The web version needs Flask: pip install -e \".[web]\" ({exc})", file=sys.stderr)
            return 2
        run(args.db, host=args.host, port=args.port, threads=args.threads)
        return 0

    if not has_display():
        print(
            "No graphical display found (DISPLAY / WAYLAND_DISPLAY are unset).\n"
            "Run from a desktop session, or use --self-test for the headless check.",
            file=sys.stderr,
        )
        return 2

    from .gui import launch_desktop_gui

    launch_desktop_gui(args.db)
    return 0


if __name__ == "__main__":
    sys.exit(main())
