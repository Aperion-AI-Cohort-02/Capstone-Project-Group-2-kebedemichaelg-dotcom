# Layout B records versus the 52-case checklist

This is a development inventory, not the formal gate. Do not use these public demo records as held-out inputs.
The matrix remains 52 cases, 48 required and every critical case must pass.

## Verified data relationships

- 10 spend-practice work orders: three early/no documents, one open with a quote, one closed and verified with a quote but a pending invoice, and five closed with an invoice. One billed case deliberately lacks work verification.
- Seven quote PDFs, five invoice PDFs, each with an original and a versioned itemized copy. Revisions are not new bills. Every invoice in this pack references the same work order and vendor as its quote.
- Six planned-maintenance contract PDFs in the library. Other demo sources include the legacy $750/$600 portal invoice, the $1,350/$1,200 development case, and a superseded agreement. Do not add their standalone fixture counts to the portal totals.
- SQLite: catalog maps buildings, locations, issue types and assets; checkpoint database stores tickets/workflow; review/approval records and invoice events have their own stores; contracts have PDF bytes, checksums and page/clauses; practice PDFs and lifecycle share work-order IDs. Budget reporting and inspections are separate stores.
- A seed count is not a case count. Missing inputs, unauthorized access, and retry/failure cases may create no records; one valid record can support several tests.

## Map to formal cases

| Case IDs | Existing evidence or remaining backend work |
|---|---|
| 1-3, 11-13 | Catalog and site-scoped PDF development checks exist. Verify urgency handling, ambiguity, and amended/expired evidence end to end. |
| 4-9 | Isolated intake/access fixtures exist; verify duplicate, concurrent edits, conflicting diagnoses, premature close and attachment handling in Layout B. |
| 10, 43 | Elevator schedule/corrective examples exist; verify stale reminders and broader scheduler controls. |
| 14-22, 27-30, 46-48 | Intake, email and outbox components are partial; require an isolated simulation for sender/thread validation, attachment handling, replay, reschedule, revoked approval, timeout and hostile inputs. |
| 23-25 | Quote and approval fixtures exist. Verify diagnosis to replacement-quote handoff and scope/amount changes in Layout B. |
| 26, 40-42, 49-51 | Role checks and approval regression exist. Verify revoked roles, least-privilege tools, redaction, self-approval, dual approval and concurrent decisions against the named build. |
| 31 | Practice Door-B record has closed/verified work and no invoice. Backend chat regression confirms follow-up stays open in advice and no spend is implied. Durable follow-up action and full formal case not verified. |
| 32 | Lighting practice record has a matching invoice but no verified work; general ledger still needs an independently verified service report in place of the demo checkbox. |
| 33 | Exact $1,350/$1,200 public development fixture already exists; verify formal held-out control separately. |
| 34-36 | Isolated invoice fixtures cover duplicates, invalid totals and a correction; test the live workflow for near matches and partial allocations. |
| 37-39 | Budget snapshots and fixture checks exist; prove classifications, single-count actuals and insufficient-history forecast behavior on the named build. |
| 44-45, 52 | Need full recovery, correction/audit-chain, and missing-tail proof. |

Next: use the mock inbound/outbox fixtures and verified-work fixtures to close gaps, then freeze the formal case manifest and run it against one reviewed build.
