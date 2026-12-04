"""Smart Campus Occupancy Intelligence (ARTI 303 final project).

Modules
-------
config        Load YAML configuration into a typed object.
logger        Project-wide logging setup.
data_pipeline Load -> Validate -> Clean -> Explore -> Transform -> Export -> Summary.
features      Feature engineering for sensor time series.
visualize     Matplotlib/seaborn figures used by the app and the report.
model         Train, compare, evaluate, save and load occupancy classifiers.
campus        Link predictions to the CSC 305 booking system (ghost bookings, energy waste).
"""

__version__ = "1.0.0"
