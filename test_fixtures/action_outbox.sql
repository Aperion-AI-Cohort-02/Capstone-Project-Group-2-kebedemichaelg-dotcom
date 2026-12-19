BEGIN;
CREATE TABLE action_outbox (
 id INTEGER PRIMARY KEY,
 work_order_id TEXT NOT NULL, revision INTEGER NOT NULL, vendor_id TEXT NOT NULL,
 recipient_id TEXT NOT NULL, recipient_address TEXT NOT NULL,
 authorized_by TEXT NOT NULL REFERENCES users(id),
 kind TEXT NOT NULL CHECK(kind='simulated_vendor_followup'),
 status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','simulated_complete','outcome_unknown','held_stale')),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(work_order_id,revision,kind),
 FOREIGN KEY(work_order_id,revision) REFERENCES work_order_revisions(work_order_id,revision),
 FOREIGN KEY(work_order_id,vendor_id) REFERENCES work_order_vendor_assignments(work_order_id,vendor_id),
 FOREIGN KEY(recipient_id,vendor_id) REFERENCES vendor_memberships(user_id,vendor_id)
);
CREATE TRIGGER freeze_outbox_request BEFORE UPDATE OF work_order_id,revision,vendor_id,recipient_id,
 recipient_address,authorized_by,kind ON action_outbox
 BEGIN SELECT RAISE(ABORT,'Queued action details cannot be rewritten'); END;
COMMIT;
