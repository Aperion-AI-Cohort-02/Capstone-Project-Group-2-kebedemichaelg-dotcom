# One-file SQLite classroom candidate

This folder is a separate copy from the development review checkout before its later expiration and restore improvements. It is not a migration of existing facilities data. No real database, real credentials, or live provider integration is required. The default without opt-in stays split.

## Run offline verification

From the candidate root, using the existing interpreter with the Layout B requirements installed, run `python test_classroom_sqlite.py`. The test creates a disposable empty directory, chooses random throwaway credentials, seeds fictional fixtures twice, starts FastAPI's local test client, verifies unauthenticated and authenticated ticket requests, and checks physical and configured database paths plus SQLite integrity.

For a manual fictional-data rehearsal, set runtime mode to demo, set `FACILITIES_SPLIT_DATA_DIR` to a new empty local directory, and set `FACILITIES_CLASSROOM_SQLITE` to an absolute .sqlite filename directly inside that directory. Set locally generated demo-only portal credentials, then use the existing Layout B seed/start commands. Do not reuse data directories or copy a live database into the candidate. A marker prevents use of the same directory when switched back to split mode, and a SQLite application ID prevents adopting an existing unmanaged DB. WAL sidecars may appear while the app runs; they are not independent databases.

The app's historical checkpoint transitions are run before the invoice/spend write phase to avoid competing writers to the same file. That does not make the checkpoint and ledger a single atomic business transaction. The audit snapshot groups remain logically separate but share one read snapshot per physical file. Backup/restore must use SQLite's online backup or a stopped process with the WAL checkpointed; arbitrary live file copies are not a demonstrated recovery procedure.

Do not treat this as approval for production, latest-source acceptance, migration of existing data, or a performance comparison.

## Blocking approval regression

The full Layout B suite adapted to single-file mode reached `sqlite3.OperationalError: database is locked`. The existing approval path opens a separate votes connection, begins a writer transaction and saves the terminal vote, then resumes the LangGraph checkpoint before committing the vote. Its checkpointer owns a different connection and needs the same database writer slot. WAL and a longer timeout cannot solve a writer waiting for itself. This is not safely fixed by merely committing the vote early.

Reproduction: adapt the test runner to set FACILITIES_CLASSROOM_SQLITE to a fresh file inside test_layout_b.py's existing temporary data directory before split_app.configure runs. Run the suite in its own process, with model and mail integrations off/mock as provided by the test. The regular candidate smoke does not exercise approval writes, so it passes independently.

Recommended implementation sequence:

1. In a single transaction, revalidate manager identity, work order, state/revision, hold and quorum. Record the vote and for a terminal decision insert a durable approval intent in the same database. Uniquely bind it to the work order and revision. Include the validated decision, scope, actor and stable application reference. A pending intent is not an executed approval. Other conflicting decisions are rejected or returned as already pending. Keep authentication, stale revision and separation-of-duties checks at the boundary.
2. Finish that transaction before graph writes. Process an intent through a lease/retry mechanism with bounded use of the database writer. Recheck checkpoint status/revision before resuming and use the stable action reference to match state. A conflicting or stale graph state must remain blocked for manager reconciliation; do not automatically send vendor communications.
3. After graph resume, in a new transaction verify the same reference in persisted graph state before marking approved work completed. When restarting, retry pending intents only after inspecting graph state: pending at original revision means eligible to resume; persisted matching reference means mark complete without another resume; ambiguous/mismatched state remains blocked. Make any outbox action idempotent by the same logical reference and preserve independent vendor-send authorization. Log intent, resume, success, failure and recovery phases.
4. Before promotion, verify ordinary approved/rejected and 2-reviewer quorum flows, unauthorized and requester approvals, stale revision, flagged tickets, concurrent same/different decisions, worker lease expiration, crash after intent commit, crash after checkpoint and before final marking, duplicate message/outbox prevention, retry failure, audit grouping and restore/restart. Then rerun all latest source acceptance suites with split and shared storage; verify no hidden additional DB path. Review teammate/manager decision behavior before porting this design to the working review checkout.

No approval-journaling behavior was added to this candidate. Keep as an isolated prototype while this regression is open.

## Durable intent follow-up (candidate only)

The earlier no-journal blocker has an experimental implementation in this candidate: one durable revision-bound terminal vote and pending intent, a single transactional claim, graph resume outside the writer transaction, then terminal checkpoint evidence validation. Retrying as the original decision actor reconciles a matching terminal checkpoint without replay. A pending intent may be claimed normally. A running claim with no matching terminal state is blocked indefinitely for manual reconciliation; no lease timeout or automatic retry claims work that might already have started. That means automatic full crash recovery is still not complete, and UI/operator recovery controls and a dedicated append-only intent lifecycle log are not yet implemented.

Run `python test_classroom_approval_intents.py` for synthetic injected failures before claim, after a persisted matching checkpoint, and during an ambiguous running claim, plus concurrent duplicate decision and distinct-manager quorum. All assertions and Windows cleanup passed. These tests use a fake graph to isolate recovery semantics; they are not a full crash/restart simulation of a live LangGraph checkpoint.

The actual adapted audit checkpoint regression passed. Ticket lifecycle reached its final audit-event assertion before failing on the original split filename; the candidate test now reads the configured approvals path, not a hardcoded filename. Broader regressions remain required before promotion.

### Verified candidate patch inventory and promotion blockers

Backend: new db/classroom_sqlite.py. Changed agents/contract_payments.py; api/application.py, role_portal.py, split_app.py; db/audit_checkpoint.py, chat_memory.py, demo_contract_filing.py, demo_history.py, demo_spend.py, demo_staff_roster.py, demo_vendor_proposals.py, offline_invoice_ledger.py, offline_schedule.py, offline_vendor_intake.py, storage.py, ticket_lifecycle.py, ticket_notifications.py, ticket_photos.py, ticket_reliability.py, user_access.py; reporting/metrics.py and spending.py; rules/approvals.py. New tests test_classroom_sqlite.py and test_classroom_approval_intents.py. Existing candidate test_ticket_lifecycle.py now resolves the configured approval path rather than assuming manager-reviews.sqlite.

The candidate is not a latest-source integrated build. In any subsequent isolated integration, merge these changes by targeted hunks against the then-current source rather than overwriting entire files. The separate-storage path remains the default and does not enter the intent branch. The former approvals implementation is retained in approvals-before-intent.txt for review.

The amended ticket lifecycle regression passed with eight audit events and its existing stale-revision, role-boundary, re-verification, and no-mail assertions. A full Layout B regression passed the earlier lock point but stopped at a missing Pillow dependency; a rerun with the already-installed offline Pillow path was initiated. None of these tests uses real data or sends real email.

A running intent without provable matching terminal state stays blocked. The next implementation needs a visible manager/operator status, a supported reconciliation route with independent authorization, and evidence from a real LangGraph interruption/restart test. Stop the candidate worker and use a consistent SQLite backup for investigation; do not hand-edit intent status, delete checkpoint rows, or reissue the original command based on a guessed outcome. If graph state is inconclusive, the correct outcome is to hold the ticket; a replacement/re-review workflow must create a distinct audited revision and prove no duplicate side effects. This is the reason the candidate remains separate.

Final full one-file Layout B regression: PASS (exit 0), using existing offline Pillow 13.0.0. The two independent analytics test fixture databases are now under an explicitly separate subdirectory in candidate test_layout_b.py; the safety check against additional application-root SQLite files remains unchanged. Verified private transport, role isolation, specialist chat, stale decisions, held invoice, inspection, PDF library, persistence and budget worksheet. This supersedes the intermediate Pillow and standalone fixture-path blockers, not the operator recovery and latest-source integration blockers.
