BEGIN;
CREATE TABLE visits (
 id TEXT PRIMARY KEY NOT NULL,
 work_order_id TEXT NOT NULL, revision INTEGER NOT NULL, vendor_id TEXT NOT NULL,
 scheduled_for TEXT NOT NULL, scheduled_by TEXT NOT NULL REFERENCES users(id),
 FOREIGN KEY(work_order_id,revision) REFERENCES work_order_revisions(work_order_id,revision),
 FOREIGN KEY(work_order_id,vendor_id) REFERENCES work_order_vendor_assignments(work_order_id,vendor_id),
 UNIQUE(id,vendor_id), UNIQUE(work_order_id,revision,scheduled_for)
);
CREATE TABLE service_reports (
 id TEXT PRIMARY KEY NOT NULL,
 visit_id TEXT NOT NULL UNIQUE, vendor_id TEXT NOT NULL, submitted_by TEXT NOT NULL,
 completed_at TEXT NOT NULL, work_summary TEXT NOT NULL CHECK(length(trim(work_summary))>0),
 verified_by TEXT REFERENCES users(id), verified_at TEXT,
 CHECK((verified_by IS NULL)=(verified_at IS NULL)),
 CHECK(verified_by IS NULL OR verified_by<>submitted_by),
 FOREIGN KEY(visit_id,vendor_id) REFERENCES visits(id,vendor_id),
 FOREIGN KEY(submitted_by,vendor_id) REFERENCES vendor_memberships(user_id,vendor_id)
);
CREATE TRIGGER service_report_lock_evidence
 BEFORE UPDATE OF visit_id,vendor_id,submitted_by,completed_at,work_summary ON service_reports
 BEGIN SELECT RAISE(ABORT,'Report evidence cannot be overwritten'); END;
CREATE TRIGGER service_report_lock_verification
 BEFORE UPDATE OF verified_by,verified_at ON service_reports WHEN OLD.verified_at IS NOT NULL
 BEGIN SELECT RAISE(ABORT,'Verification cannot be overwritten'); END;
COMMIT;
