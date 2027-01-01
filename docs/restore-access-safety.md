# Offline restore access safeguard

An older backup may contain a previously active account that was later offboarded, or stale credential revisions or privileged grants. Never reopen a restored database to application traffic simply because its SQLite integrity check passes.

The authorized recovery operator must obtain a **current, independently retained and reviewer-approved** access metadata snapshot, taken after reflecting every known joiner/mover/leaver and credential action. The snapshot contains usernames, role/active status, revision and scoped grants only. Do not store it beside the old database or share it publicly. No credentials, password hashes, salts or tokens are exported. Protect it with access controls and retention appropriate to identity records.

Offline, using synthetic data:

1. From the trusted current account store, run `python -m backend.src.facilities.db.restore_access_guard snapshot --database <current-file> --output <protected-manifest.json>`. Record the printed SHA-256 via the separate approved recovery record. This refuses overwriting an existing manifest.
2. Restore the backup into a separate isolated directory and keep application access stopped. Run `python -m backend.src.facilities.db.restore_access_guard check --database <restored-file> --manifest <protected-manifest.json> --approved-sha256 <recorded-digest>`.
3. Nonzero exit means **do not reopen**. The operator must reconcile against the authoritative identity record, preserve the corresponding audit events, and rotate/reissue credentials when their newer revision cannot be recovered. Do not change the reviewed manifest merely to obtain a green result. An absent baseline is a blocker.
4. Invalidate all unconsumed activation/recovery codes in restored staging using approved, audited operator procedures; reissue after restart. Rerun the check, verify unaffected business/audit records and test that an offboarded user cannot log in and previously issued sessions are invalid. Obtain separate owner signoff before restarting.

This is an explicit offline check, not an automatic startup gate or a production-approved disaster recovery implementation. Enterprise deployment must enforce it in the controlled restore/start procedure and obtain the latest independent revocation state. Raw snapshots can still be unsafe if an operator bypasses the procedure.

Test: `python -B test_restore_access_guard.py` creates two synthetic snapshots and demonstrates denial before approved revocation reconciliation, acceptance after, and digest-tampering refusal.
