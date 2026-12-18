# Database fixture suite

From the Group 2 project folder in Windows PowerShell:

```powershell
& .\.venv\Scripts\python.exe -B .\test_fixtures\run_database_checks.py
```

Add `--verbose` to show the individual checks. The script stops at the first failed step. Missing test databases can be built by the fixture scripts; existing databases are read or tested on in-memory copies. The live portal is not started or modified.

## Reading the results

- **Fixture scripts passed** counts the scripts, not the 52 acceptance cases.
- **Planned tables present** counts distinct planned table names across separate SQLite files. It is not a claim that those tables live together in one application database or that the feature using each table is complete.
- **Audit checkpoint** is in a separate SQLite file, initialized from the existing demo checkpoint. The local files are not independently access-controlled. Before relying on this outside a test, protect the checkpoint independently from the event log.
- The Room 204 demo tests the fictional **$1,350** original versus the **$1,200** quote and linked correction. It does not make a payment.

Next: fill the missing test schema pieces and connect validated operations to the existing portal gradually, with checks at the API and user interface. The formal 52-case run and sign-off remain separate.
