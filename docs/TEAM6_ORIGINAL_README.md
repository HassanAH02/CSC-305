# Smart University Resource Optimizer — Group 5MA2, Team 6 (CSC 305)

## Files
| File | Purpose |
|---|---|
| `Smart_University_Resource_Optimizer.py` | Full prototype (database, NL2SQL, matcher/forecaster, Tkinter GUI, self-test) |
| `schema_mysql.sql` | MySQL 8 production DDL (extracted from the prototype) |
| `tests/test_optimizer.py` | 29 automated tests (WBS 5.1) |
| `diagrams/*.puml` | PlantUML sources: ER, use-case, class, 2 sequence diagrams |

## Run
```
python3 Smart_University_Resource_Optimizer.py              # desktop GUI (needs Tkinter)
python3 Smart_University_Resource_Optimizer.py --self-test  # headless 5-suite check
python3 -m unittest discover -s tests -v                    # full test suite
```
Requires Python 3.9+ only; no third-party packages.
