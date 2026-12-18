BEGIN;
CREATE TABLE invoices (
 id TEXT PRIMARY KEY NOT NULL,
 work_order_id TEXT NOT NULL, revision INTEGER NOT NULL, vendor_id TEXT NOT NULL,
 invoice_number TEXT NOT NULL CHECK(length(trim(invoice_number))>0), currency TEXT NOT NULL,
 total_cents INTEGER NOT NULL CHECK(typeof(total_cents)='integer' AND total_cents>=0),
 corrects_id TEXT UNIQUE,
 sealed INTEGER NOT NULL DEFAULT 0 CHECK(sealed IN (0,1)),
 approved_by TEXT REFERENCES users(id), approved_at TEXT,
 CHECK((approved_by IS NULL)=(approved_at IS NULL)),
 CHECK(corrects_id IS NULL OR corrects_id<>id),
 FOREIGN KEY(work_order_id,revision) REFERENCES work_order_revisions(work_order_id,revision),
 FOREIGN KEY(work_order_id,vendor_id) REFERENCES work_order_vendor_assignments(work_order_id,vendor_id),
 FOREIGN KEY(corrects_id,work_order_id,revision,vendor_id)
  REFERENCES invoices(id,work_order_id,revision,vendor_id),
 UNIQUE(id,work_order_id,revision,vendor_id),
 UNIQUE(id,work_order_id,revision)
);
CREATE UNIQUE INDEX invoice_number_per_vendor ON invoices(vendor_id,upper(trim(invoice_number)));
CREATE TABLE invoice_lines (
 invoice_id TEXT NOT NULL REFERENCES invoices(id), line_number INTEGER NOT NULL,
 description TEXT NOT NULL, quantity INTEGER NOT NULL CHECK(typeof(quantity)='integer' AND quantity>0),
 unit_cents INTEGER NOT NULL CHECK(typeof(unit_cents)='integer' AND unit_cents>=0),
 PRIMARY KEY(invoice_id,line_number)
);
CREATE TABLE budget_entries (
 work_order_id TEXT NOT NULL, revision INTEGER NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('commitment','release','simulated_spend')),
 amount_cents INTEGER NOT NULL CHECK(typeof(amount_cents)='integer' AND amount_cents>=0),
 invoice_id TEXT, recorded_by TEXT NOT NULL REFERENCES users(id),
 CHECK((kind='commitment')=(invoice_id IS NULL)),
 PRIMARY KEY(work_order_id,revision,kind),
 FOREIGN KEY(work_order_id,revision) REFERENCES work_order_revisions(work_order_id,revision),
 FOREIGN KEY(invoice_id,work_order_id,revision) REFERENCES invoices(id,work_order_id,revision)
);
CREATE UNIQUE INDEX one_demo_spend_per_job ON budget_entries(work_order_id) WHERE kind='simulated_spend';
CREATE TRIGGER sealed_invoice_immutable BEFORE UPDATE OF id,work_order_id,revision,vendor_id,
 invoice_number,currency,total_cents,corrects_id,sealed ON invoices WHEN OLD.sealed=1
 BEGIN SELECT RAISE(ABORT,'Preserve the original invoice; use a correction'); END;
CREATE TRIGGER invoice_approval_immutable BEFORE UPDATE OF approved_by,approved_at ON invoices
 WHEN OLD.approved_by IS NOT NULL BEGIN SELECT RAISE(ABORT,'Invoice approval is already recorded'); END;
CREATE TRIGGER invoice_insert_sealed_line BEFORE INSERT ON invoice_lines
 WHEN (SELECT sealed FROM invoices WHERE id=NEW.invoice_id)=1
 BEGIN SELECT RAISE(ABORT,'Invoice lines are sealed'); END;
CREATE TRIGGER invoice_update_line BEFORE UPDATE ON invoice_lines
 BEGIN SELECT RAISE(ABORT,'Preserve invoice lines'); END;
CREATE TRIGGER invoice_delete_line BEFORE DELETE ON invoice_lines
 BEGIN SELECT RAISE(ABORT,'Preserve invoice lines'); END;
CREATE TRIGGER budget_no_update BEFORE UPDATE ON budget_entries
 BEGIN SELECT RAISE(ABORT,'Budget history is append-only'); END;
CREATE TRIGGER budget_no_delete BEFORE DELETE ON budget_entries
 BEGIN SELECT RAISE(ABORT,'Budget history is append-only'); END;
COMMIT;
