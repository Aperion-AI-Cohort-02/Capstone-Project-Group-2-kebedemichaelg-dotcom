BEGIN;
CREATE TABLE quotes (
 id TEXT PRIMARY KEY NOT NULL, work_order_id TEXT NOT NULL, vendor_id TEXT NOT NULL,
 amount_cents INTEGER CHECK(amount_cents IS NULL OR (typeof(amount_cents)='integer' AND amount_cents>=0)),
 currency TEXT NOT NULL CHECK(currency='USD'),
 scope TEXT NOT NULL CHECK(length(trim(scope))>0),
 FOREIGN KEY(work_order_id,vendor_id) REFERENCES work_order_vendor_assignments(work_order_id,vendor_id),
 UNIQUE(id,work_order_id)
);
CREATE TABLE work_order_revisions (
 work_order_id TEXT NOT NULL REFERENCES work_orders(id),
 revision INTEGER NOT NULL CHECK(revision>0),
 quote_id TEXT NOT NULL UNIQUE,
 PRIMARY KEY(work_order_id,revision),
 FOREIGN KEY(quote_id,work_order_id) REFERENCES quotes(id,work_order_id)
);
CREATE TABLE approval_decisions (
 work_order_id TEXT NOT NULL, revision INTEGER NOT NULL,
 manager_id TEXT NOT NULL REFERENCES users(id),
 decision TEXT NOT NULL CHECK(decision IN ('approve','reject')),
 reason TEXT,
 decided_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 CHECK(decision<>'reject' OR length(trim(coalesce(reason,'')))>0),
 PRIMARY KEY(work_order_id,revision,manager_id),
 FOREIGN KEY(work_order_id,revision) REFERENCES work_order_revisions(work_order_id,revision)
);
CREATE TRIGGER quotes_no_update BEFORE UPDATE ON quotes
BEGIN SELECT RAISE(ABORT,'Save a new quote instead of changing history'); END;
CREATE TRIGGER revisions_no_update BEFORE UPDATE ON work_order_revisions
BEGIN SELECT RAISE(ABORT,'Save a new work revision instead of changing history'); END;
CREATE TRIGGER decisions_no_update BEFORE UPDATE ON approval_decisions
BEGIN SELECT RAISE(ABORT,'Decisions are not overwritten'); END;
CREATE TRIGGER decisions_no_delete BEFORE DELETE ON approval_decisions
BEGIN SELECT RAISE(ABORT,'Decisions are not deleted'); END;
COMMIT;
