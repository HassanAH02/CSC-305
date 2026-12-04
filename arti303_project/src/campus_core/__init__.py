"""Core of the CSC 305 Smart University Resource Optimizer (booking database,
NL2SQL engine, hardware matcher). Copied unchanged from the CSC 305 project so
the ARTI 303 app can reuse its booking data without the Tkinter GUI."""

from .smart_university import (  # noqa: F401
    TIME_SLOTS,
    HardwareAndMLEngine,
    NL2SQLEngine,
    ResourceDatabase,
)
