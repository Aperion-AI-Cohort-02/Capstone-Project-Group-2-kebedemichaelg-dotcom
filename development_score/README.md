# Fictional development scenario score

In the checkout root, with the same Python environment used for the application:

    python -B development_score/run.py

This prints one status row per planned check and separate summaries for individual named unittest methods and full assertion scripts. The JSON artifact defaults to development_score/results.json. Nonzero exit (2) means any check failed or was blocked. The JSON records the timestamp, Python version, source-file digests and exact runner digest. Percentages use all planned checks as denominator, including blocked checks. These are not formal acceptance cases or evidence of a working live model, vendor email, production authentication, or deployment.

Each check gets a fresh copied allowlist of source and explicitly fictional demo fixtures, a new temporary working directory, and a scrubbed environment; the child denies socket connections (except a literal loopback connection inside CPython standard-library socketpair for Windows asyncio self-pipes), DNS, subprocesses and SQLite paths outside its disposable workspace (except :memory:). There is no real account database, local .env, Git history, external credential, or production data in the copied sandbox. The contract script exercises the actual portal and simulates the provider; real Gemini is not called. Raw test stdout/stderr are intentionally not retained to keep credentials out of score artifacts. A full assertion script contributes just one suite result, even if dozens of assertions execute. The staff workflow script emits named checks and a reconciled summary; these are separately preserved in its JSON row, not counted as independent process checks. Vendor outbox recovery is expected to be blocked if its required fresh subprocess cannot run under the offline guard. The Python installation site-packages directories are carried explicitly into the clean environment so dependencies installed there remain available. Method names are unique stable development IDs. A runtime/import error, environment block, missing check, skipped check, timeout or attempted disallowed operation is BLOCKED, not PASS; an assertion failure is FAIL. A passing script means its assertions completed, not that each assertion represents an independently reported scenario.

## Separate formal acceptance

Existing acceptance_gate.py is the authoritative formal evidence validator. It does not execute tests. Before formal scoring, a reviewer must freeze and approve a manifest with precisely cases 1 through 52, DEV or HELD_OUT partition, critical/model_driven/ai_judgment flags, each fixture path and SHA256; record the manifest SHA256 independently. Then execute each named case against the same frozen build, with artifacts and actual observations, collecting results.json as specified in docs/acceptance-scorer.md. Model cases require three distinct runs; quota error is BLOCKED. Once evidence exists, the future exact command from the checkout root is:

    python -B acceptance_gate.py --manifest APPROVED_MANIFEST.json --approved-manifest-sha256 REVIEWER_RECORDED_SHA256 --evidence FORMAL_RESULTS.json

The placeholder names must be replaced with reviewer-approved paths/hash, not fabricated. The gate is at least 48/52, all critical cases passing every run, and at least 90% held-out AI judgment cases passing. A reviewer must still inspect evidence and traces. No development score row is automatically mapped to a canonical case. Without the manifest/evidence, running python -B acceptance_gate.py prints the 52 NOT_RUN rows and exits 2. This cannot honestly be called formal acceptance. A separate formal scenario execution harness still requires approved unseen fixtures and matching runnable test procedures.


For troubleshooting only, --only REGEX selects IDs and --output PATH preserves the diagnostic artifact separately. Such subset runs are not the full development score. The urgent/self-approval script is a partial-control exercise, not generalized self-approval coverage. The restore-access check establishes explicit offline reconciliation, not automatic startup enforcement.


## Supplemental offline dependency run

The original results.json is preserved unchanged. Pillow 13.0.0 was found in the existing original capstone checkout under .facilities-data/frontend-test-deps and successfully imported offline with its pinned .venv interpreter. The optional --trusted-deps argument passes this explicitly verified dependency directory to each disposable child, not an arbitrary inherited PYTHONPATH. The supplemental artifact identifies the dependency directory and hashes its Pillow init and package metadata files. Use --output to keep the previous report unchanged:

    python -B development_score/run.py --trusted-deps PATH_TO_EXISTING_CAPSTONE_FRONTEND_TEST_DEPS --output development_score/results-with-pillow.json

Run with the pinned project interpreter; no package installation or network is required. The vendor-outbox script remains blocked because it launches a fresh subprocess that would escape the Python audit hook's child guards. Do not weaken isolation to count it.
