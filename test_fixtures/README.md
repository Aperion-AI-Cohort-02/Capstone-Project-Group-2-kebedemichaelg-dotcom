# First database fixture: Room 204

This isolated SQLite fixture is the first step toward the 52-case acceptance pack. It is not a portal database, migration, or full acceptance run. All records are fictional.

```text
Building A -> A-204 -> AHU-A-204
                 ^         ^
                 |         |
                 +---- WO-TEST-204

Building B -> B-204 (also called Room 204)
```

A **foreign key** is the rule that a link must point to a real record. This work order also has a rule that the equipment and room must match each other.

From the repository folder in PowerShell:

```powershell
& .\.venv\Scripts\python.exe -B .\test_fixtures\build_foundation.py
```

The script creates `.facilities-data/test-foundation/foundation.sqlite` only if it does not exist. On later runs it verifies the saved database without replacing it. Verification writes only to an in-memory copy.

This covers database prerequisites for cases #1 and #2, not the portal intake or routing assertions. Next: add fictional users and ticket reports. Cases #4 and #5 can then represent a repeated submission and separate employee reports about one work order.
