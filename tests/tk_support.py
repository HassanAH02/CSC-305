"""One Tk interpreter shared by every GUI test module.

Creating several Tk() interpreters in one process intermittently fails on
Windows CI runners ("Can't find a usable tk.tcl / init.tcl"), so tests create
a Toplevel on this shared root instead.
"""
try:
    import tkinter as tk
except ImportError:  # pragma: no cover - no tkinter module
    tk = None  # type: ignore[assignment]

_ROOT = None


def shared_root():
    """The shared, withdrawn Tk root, or None when Tkinter or a display is unavailable."""
    global _ROOT
    if _ROOT is None and tk is not None:
        try:
            _ROOT = tk.Tk()
            _ROOT.withdraw()
        except Exception:
            return None
    return _ROOT


def new_window():
    """A withdrawn Toplevel on the shared root (destroy it in tearDown)."""
    win = tk.Toplevel(shared_root())
    win.withdraw()
    return win
