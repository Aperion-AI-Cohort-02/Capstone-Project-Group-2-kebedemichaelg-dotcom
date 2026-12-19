BEGIN;
CREATE TABLE inspection_schedules (
 id TEXT PRIMARY KEY NOT NULL, asset_id TEXT NOT NULL REFERENCES assets(id),
 first_due TEXT NOT NULL, lead_days INTEGER NOT NULL CHECK(lead_days BETWEEN 0 AND 30),
 active INTEGER NOT NULL CHECK(active IN (0,1))
);
ALTER TABLE work_orders ADD COLUMN inspection_schedule_id TEXT REFERENCES inspection_schedules(id);
ALTER TABLE work_orders ADD COLUMN inspection_due TEXT;
ALTER TABLE work_orders ADD COLUMN job_kind TEXT CHECK(job_kind IN ('inspection','repair','reinspection'));
ALTER TABLE work_orders ADD COLUMN inspection_outcome TEXT CHECK(inspection_outcome IN ('pass','fail'));
ALTER TABLE work_orders ADD COLUMN outcome_by TEXT REFERENCES users(id);
ALTER TABLE work_orders ADD COLUMN outcome_on TEXT;
ALTER TABLE work_orders ADD COLUMN outcome_note TEXT;
CREATE UNIQUE INDEX one_scheduled_work_order_per_due ON work_orders(inspection_schedule_id,inspection_due)
  WHERE job_kind='inspection';
CREATE TABLE work_order_links (
 parent_id TEXT NOT NULL REFERENCES work_orders(id),
 child_id TEXT NOT NULL REFERENCES work_orders(id),
 link_kind TEXT NOT NULL CHECK(link_kind IN ('corrective_repair','reinspection_after_repair')),
 CHECK(parent_id<>child_id),
 PRIMARY KEY(parent_id,link_kind), UNIQUE(child_id)
);
CREATE TRIGGER saved_inspection_outcome_immutable
 BEFORE UPDATE OF inspection_outcome,outcome_by,outcome_on,outcome_note ON work_orders
 WHEN OLD.inspection_outcome IS NOT NULL
 BEGIN SELECT RAISE(ABORT,'The original inspection result must be retained'); END;
INSERT INTO assets(id,location_id,label) VALUES ('EL-A-01','A-204','Fictional training lift');
INSERT INTO inspection_schedules VALUES ('EL-A01-MONTHLY','EL-A-01','2027-01-15',7,1);
COMMIT;
