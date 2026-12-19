BEGIN;
CREATE TABLE issue_types (
 id TEXT PRIMARY KEY NOT NULL, label TEXT NOT NULL UNIQUE,
 requires_asset INTEGER NOT NULL CHECK(requires_asset IN (0,1)),
 route TEXT NOT NULL CHECK(route IN ('standard_review','urgent_human_review')),
 active INTEGER NOT NULL CHECK(active IN (0,1))
);
INSERT INTO issue_types VALUES
 ('hvac','Heating and cooling',1,'standard_review',1),
 ('elevator','Elevator',1,'standard_review',1),
 ('plumbing','Plumbing',0,'standard_review',1),
 ('safety','Immediate safety concern',0,'urgent_human_review',1),
 ('legacy','Retired category',0,'standard_review',0);
ALTER TABLE assets ADD COLUMN issue_type_id TEXT REFERENCES issue_types(id);
UPDATE assets SET issue_type_id='hvac' WHERE id='AHU-A-204';
UPDATE assets SET issue_type_id='elevator' WHERE id='EL-A-01';
ALTER TABLE work_orders ADD COLUMN issue_type_id TEXT REFERENCES issue_types(id);
ALTER TABLE work_orders ADD COLUMN intake_route TEXT
 CHECK(intake_route IN ('standard_review','urgent_human_review'));
UPDATE work_orders SET issue_type_id='hvac',intake_route='standard_review' WHERE id='WO-TEST-204';
COMMIT;
