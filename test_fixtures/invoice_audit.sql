BEGIN;
CREATE TABLE audit_events (
 seq INTEGER PRIMARY KEY, event_type TEXT NOT NULL,
 actor_id TEXT NOT NULL REFERENCES users(id), work_order_id TEXT NOT NULL REFERENCES work_orders(id),
 record_id TEXT NOT NULL, amount_cents INTEGER NOT NULL, occurred_at TEXT NOT NULL,
 previous_digest TEXT NOT NULL CHECK(length(previous_digest)=64),
 digest TEXT NOT NULL CHECK(length(digest)=64)
);
CREATE TRIGGER audit_no_update BEFORE UPDATE ON audit_events
 BEGIN SELECT RAISE(ABORT,'Audit history is append-only'); END;
CREATE TRIGGER audit_no_delete BEFORE DELETE ON audit_events
 BEGIN SELECT RAISE(ABORT,'Audit history is append-only'); END;

CREATE TRIGGER audit_sealed_invoice AFTER UPDATE OF sealed ON invoices WHEN OLD.sealed=0 AND NEW.sealed=1
BEGIN
  INSERT INTO audit_events
  SELECT n, CASE WHEN NEW.corrects_id IS NULL THEN 'invoice_imported' ELSE 'invoice_correction_saved' END, fixture_actor(), NEW.work_order_id, NEW.id, NEW.total_cents, stamp, prev,
         fixture_digest(n,CASE WHEN NEW.corrects_id IS NULL THEN 'invoice_imported' ELSE 'invoice_correction_saved' END,fixture_actor(),NEW.work_order_id,NEW.id,NEW.total_cents,stamp,prev)
  FROM (SELECT coalesce((SELECT seq FROM audit_events ORDER BY seq DESC LIMIT 1),0)+1 AS n,
               coalesce((SELECT digest FROM audit_events ORDER BY seq DESC LIMIT 1),
                        replace(hex(zeroblob(32)),'00','00')) AS prev,
               CURRENT_TIMESTAMP AS stamp);
END;

CREATE TRIGGER audit_invoice_approval AFTER UPDATE OF approved_by ON invoices WHEN OLD.approved_by IS NULL AND NEW.approved_by IS NOT NULL
BEGIN
  INSERT INTO audit_events
  SELECT n, 'invoice_approved', NEW.approved_by, NEW.work_order_id, NEW.id, NEW.total_cents, stamp, prev,
         fixture_digest(n,'invoice_approved',NEW.approved_by,NEW.work_order_id,NEW.id,NEW.total_cents,stamp,prev)
  FROM (SELECT coalesce((SELECT seq FROM audit_events ORDER BY seq DESC LIMIT 1),0)+1 AS n,
               coalesce((SELECT digest FROM audit_events ORDER BY seq DESC LIMIT 1),
                        replace(hex(zeroblob(32)),'00','00')) AS prev,
               CURRENT_TIMESTAMP AS stamp);
END;

CREATE TRIGGER audit_budget_actions AFTER INSERT ON budget_entries WHEN NEW.kind IN ('release','simulated_spend')
BEGIN
  INSERT INTO audit_events
  SELECT n, NEW.kind, NEW.recorded_by, NEW.work_order_id, NEW.invoice_id, NEW.amount_cents, stamp, prev,
         fixture_digest(n,NEW.kind,NEW.recorded_by,NEW.work_order_id,NEW.invoice_id,NEW.amount_cents,stamp,prev)
  FROM (SELECT coalesce((SELECT seq FROM audit_events ORDER BY seq DESC LIMIT 1),0)+1 AS n,
               coalesce((SELECT digest FROM audit_events ORDER BY seq DESC LIMIT 1),
                        replace(hex(zeroblob(32)),'00','00')) AS prev,
               CURRENT_TIMESTAMP AS stamp);
END;
COMMIT;
