BEGIN;
ALTER TABLE vendor_memberships ADD COLUMN verified_email TEXT COLLATE NOCASE;
CREATE UNIQUE INDEX verified_vendor_email ON vendor_memberships(verified_email);
ALTER TABLE work_order_vendor_assignments ADD COLUMN inbound_thread_id TEXT;
CREATE UNIQUE INDEX assigned_inbound_thread ON work_order_vendor_assignments(inbound_thread_id);
UPDATE vendor_memberships SET verified_email='service-a@example.invalid' WHERE user_id='vendor-a-contact';
UPDATE vendor_memberships SET verified_email='service-b@example.invalid' WHERE user_id='vendor-b-contact';
UPDATE work_order_vendor_assignments SET inbound_thread_id='demo-thread-204' WHERE work_order_id='WO-TEST-204';
CREATE TABLE inbound_messages (
 mailbox_id TEXT NOT NULL, provider_message_id TEXT NOT NULL, thread_id TEXT NOT NULL,
 envelope_digest TEXT NOT NULL CHECK(length(envelope_digest)=64),
 status TEXT NOT NULL CHECK(status IN ('matched_for_review','hold_sender','hold_thread','hold_attachment')),
 work_order_id TEXT, vendor_id TEXT, sender_user_id TEXT, has_attachment INTEGER NOT NULL CHECK(has_attachment IN (0,1)),
 received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(mailbox_id,provider_message_id),
 FOREIGN KEY(work_order_id,vendor_id) REFERENCES work_order_vendor_assignments(work_order_id,vendor_id),
 FOREIGN KEY(sender_user_id,vendor_id) REFERENCES vendor_memberships(user_id,vendor_id),
 CHECK((work_order_id IS NOT NULL)=(vendor_id IS NOT NULL)),
 CHECK((vendor_id IS NOT NULL)=(sender_user_id IS NOT NULL)),
 CHECK((status IN ('matched_for_review','hold_attachment'))=(work_order_id IS NOT NULL))
);
COMMIT;
