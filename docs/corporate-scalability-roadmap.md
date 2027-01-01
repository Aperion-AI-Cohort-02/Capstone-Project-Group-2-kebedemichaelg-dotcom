# Corporate scalability and control roadmap

**Decision requested:** fund an isolated, fictional-data validation phase only. The current app is a classroom demonstration, not a production release. Layout B explicitly refuses production mode. Do not bypass that control; production deployment, organization accounts, vendor email, and real data all require company IT and business-owner approval.

## Current boundary and proposed target

| Area | Current Layout B | Target, after approval |
| --- | --- | --- |
| Frontend | Streamlit browser interface served on localhost by Compose. | Stateless, independently deployable UI behind the approved company gateway; scoped sessions and rate limits. No database or model token access. |
| Backend | FastAPI owns application authorization and state; one private Uvicorn worker, fronted by the UI. | Private FastAPI service with horizontal replicas only after durable checkpoint, job, and data ownership are proven across workers. Health and readiness distinguish process health from database/dependency readiness. |
| Identity | Separate fictional employee, manager, access admin and proposed HR approval paths; local bootstrap/activation and audit. | Enterprise SSO via managed OIDC/SAML, MFA and group mapping; supported joiner/mover/leaver process with HR and access-admin duties separated. Identity lifecycle is not facilities approval. Keep emergency access and account recovery approved, audited, and separately tested. |
| Security | API validates service access and user-specific authorization; confirmation and records are server-side. | TLS and service identity, managed secrets/rotation, tenant/site and action checks, least privilege, scoped record retrieval, and approved logging retention. Bind approved writes to actor, action, recipient, and revision. Audit should preserve evidence and record a new event, not overwrite decisions. |
| AI and workflow | Saved-record answers are available offline. Gemini is optional; LangGraph orchestrates bounded steps. | Provider policy, model/cost/rate ceilings, privacy-safe evaluation set and trace redaction. Treat email, PDFs and retrieved instructions as untrusted data. The model may draft or cite, never approve, send, pay, or write directly. Keep deterministic rules and a no-model fallback. |
| Notifications | Demo intake/outbox and notices are simulated or disabled. | Use a durable transactional outbox and a restricted background worker. Separate draft, approval, enqueue, delivery, and receipt; deduplicate retries. Confirm approved recipients/domains and keep transports blocked in staging until formally cleared. |
| Databases | Backend uses SQLite domain files and a checkpoint; one write boundary per store. | Rehearse a constrained SQLite consolidation first, then migrate to managed PostgreSQL if throughput and concurrency justify it. Separate DB roles for runtime, migrations, review and worker; keep sensitive identity access separate. Document encrypted backup, point-in-time recovery and monitored restore. |
| Documents | Versioned fictional sources and evidence references. | Approved private object storage with document hashes, version IDs, retention rules and scoped signed access; re-check authorization when opening originals. |

## Sequence and decision gates

1. **Baseline:** record the exact revision and confirm cold startup with `clean-demo-quickstart.md`. Establish the present behavior with known fixtures, repeatable tests, the documented acceptance matrix, and redacted traces. Do not label started or partly covered cases as passes.
2. **Isolated SQLite rehearsal:** follow [the classroom consolidation plan](../migration_rehearsal/README.md). Rehearse from generated data only, preserving keys, source versions, invoice cents, explicit approval revisions, scoped grants and the audit trail. Test restore, cutover, rollback and retries. Do not redirect every DB path into one file: direct connections, derived sibling paths and transaction/lock behavior must be addressed first. Keep live credentials and historical checkpoint payloads outside the rehearsal.
3. **PostgreSQL staging:** extract domain repository interfaces and version migrations. Port transaction and unique/idempotency guarantees deliberately, use a pinned supported checkpoint adapter, and decide which checkpoints may safely restart. Reconcile ledger counts and totals by site/period/status; save audit evidence and restore verification. Dry-run against fictional multi-site staging before considering data migration.
4. **Company approval:** seek approvals from company IT/security, facilities, finance, privacy/data governance and HR/identity owners. Obtain an approved deployment environment, a reviewed data flow/threat model, secret ownership, recovery procedures and explicit go/no-go criteria. First pilot uses limited users and can be rolled back; enable any communications or writes as separately approved gates, never as part of the rehearsal.

## Proposed measurable gate, not results

The owner should confirm the workload and targets before treating them as service commitments.

| Check | Initial pilot target / method |
| --- | --- |
| Core response time | At 50 concurrent simulated sessions for 15 minutes, p95 < 2 seconds for deterministic reads; p95 < 8 seconds for model-assisted requests, reported separately with rate limits and provider time. |
| Reliability and isolation | < 1% unexpected 5xx at that load, 0 unauthorized disclosures or writes in scoped tests, 0 duplicate side effects in at least 1,000 repeated/restarted actions. Preserve intentionally blocked responses as distinct from errors. |
| Correctness | All critical permission, approval, ledger, evidence and retry cases pass; document results on the full acceptance matrix, plus no-model/model comparisons. Reconcile every expected ledger ID and cent before and after migration, with no lost or duplicated findings. |
| Resilience | Test container restart, worker termination, delayed/duplicated provider responses and database restore; proposed recovery objectives: RPO ≤ 15 minutes and RTO ≤ 60 minutes, measured in staging. |
| Cost and operations | Report model calls, tokens, unit cost and p95 tail latency by workflow; document alerts for backlog, dependency failures and denied approvals, with approved log retention and escalation ownership. |

Record all hardware, dataset sizes, cold/warm distinctions and version information; failures block expansion until fixed or explicitly risk-accepted by the relevant owners. This roadmap authorizes no deployment, external notification, migration, or production access.

