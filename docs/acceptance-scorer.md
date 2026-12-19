# Formal acceptance scorer

Run from the repo root: .\.venv\Scripts\python.exe -B .\acceptance_gate.py

A catalog-only run prints 52 status rows and exits 2 (not signed off). It does not run the application or count prior smoke evidence. The snapshot digest identifies the exact local application bytes; no commit is needed. The scorer reads but does not generate the private proposal fixtures or score those separate proposal targets.

For formal evidence, supply --manifest approved.json --approved-manifest-sha256 HASH --evidence results.json. The approved manifest has a cases array, one row per ID 1-52, with split DEV or HELD_OUT; boolean critical, model_driven and ai_judgment flags; and fixture (relative path) and fixture_sha256. Store this catalog separately from unseen test input. Fixture bytes are hash-checked and must be below the manifest directory. The approved hash must be recorded by a reviewer before evaluation, not derived from an edited manifest afterward.

The results file contains build_sha256, manifest_sha256, and a cases array with id and runs for each case. Each run records run_id, outcome (PASS, FAIL, BLOCKED), artifact reference, actual observation, test_clock, model_id, prompt_version, fixture_sha256, and optional quota_error. Use none for model/prompt fields for non-model runs. Model cases need three distinct runs. Any quota error is BLOCKED; all required outcomes must be present, with at least 48 passes overall, all critical cases passing every run, and >=90% of held-out AI-judgment cases passing. This scorer validates evidence structure and thresholds; a reviewer still needs to verify the assertions and trace artifacts. No smoke test is automatically credited.
