BEGIN;
CREATE TABLE users (id TEXT PRIMARY KEY NOT NULL, active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)));
CREATE TABLE roles (id TEXT PRIMARY KEY NOT NULL);
CREATE TABLE user_roles (
 user_id TEXT NOT NULL REFERENCES users(id), role_id TEXT NOT NULL REFERENCES roles(id),
 granted_by TEXT REFERENCES users(id), PRIMARY KEY(user_id,role_id)
);
CREATE TABLE manager_buildings (
 user_id TEXT NOT NULL REFERENCES users(id), building_id TEXT NOT NULL REFERENCES buildings(id),
 PRIMARY KEY(user_id,building_id)
);
CREATE TABLE ticket_reports (
 id INTEGER PRIMARY KEY, requester_id TEXT NOT NULL REFERENCES users(id),
 work_order_id TEXT NOT NULL REFERENCES work_orders(id), submission_key TEXT NOT NULL,
 description TEXT NOT NULL CHECK(length(trim(description))>0),
 UNIQUE(requester_id,submission_key)
);
CREATE TABLE vendors (id TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL);
CREATE TABLE vendor_memberships (
 user_id TEXT PRIMARY KEY NOT NULL REFERENCES users(id), vendor_id TEXT NOT NULL REFERENCES vendors(id),
 UNIQUE(user_id,vendor_id)
);
CREATE TABLE vendor_invitations (
 id TEXT PRIMARY KEY NOT NULL, user_id TEXT NOT NULL UNIQUE, vendor_id TEXT NOT NULL,
 invited_by TEXT NOT NULL REFERENCES users(id), status TEXT NOT NULL CHECK(status IN ('pending','accepted','revoked')),
 FOREIGN KEY(user_id,vendor_id) REFERENCES vendor_memberships(user_id,vendor_id)
);
CREATE TABLE work_order_vendor_assignments (
 work_order_id TEXT NOT NULL REFERENCES work_orders(id), vendor_id TEXT NOT NULL REFERENCES vendors(id),
 assigned_by TEXT NOT NULL REFERENCES users(id), shared_scope TEXT NOT NULL CHECK(length(trim(shared_scope))>0),
 PRIMARY KEY(work_order_id,vendor_id)
);
CREATE TABLE access_events (
 id INTEGER PRIMARY KEY, actor_id TEXT NOT NULL REFERENCES users(id),
 event_type TEXT NOT NULL, subject_id TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
INSERT INTO users(id,active) VALUES
 ('demo-admin',1),('employee-a',1),('employee-b',1),('manager-a',1),('former-manager',0),
 ('vendor-a-contact',1),('vendor-b-contact',1),('vendor-a-pending',1);
INSERT INTO roles VALUES ('admin'),('manager'),('employee'),('vendor_guest');
INSERT INTO user_roles VALUES
 ('demo-admin','admin',NULL),('employee-a','employee','demo-admin'),('employee-b','employee','demo-admin'),
 ('manager-a','manager','demo-admin'),('former-manager','manager','demo-admin'),
 ('vendor-a-contact','vendor_guest','demo-admin'),('vendor-b-contact','vendor_guest','demo-admin'),
 ('vendor-a-pending','vendor_guest','demo-admin');
INSERT INTO manager_buildings VALUES ('manager-a','A'),('former-manager','A');
INSERT INTO vendors VALUES ('V-A','Fictional Service A'),('V-B','Fictional Service B');
INSERT INTO vendor_memberships VALUES ('vendor-a-contact','V-A'),('vendor-b-contact','V-B'),('vendor-a-pending','V-A');
INSERT INTO vendor_invitations VALUES
 ('INVITE-A','vendor-a-contact','V-A','demo-admin','accepted'),
 ('INVITE-B','vendor-b-contact','V-B','demo-admin','accepted'),
 ('INVITE-P','vendor-a-pending','V-A','demo-admin','pending');
INSERT INTO work_order_vendor_assignments VALUES ('WO-TEST-204','V-A','manager-a','Check the air handler in Building A, Room 204.');
INSERT INTO access_events(actor_id,event_type,subject_id) VALUES
 ('demo-admin','vendor_invite_accepted','INVITE-A'),('demo-admin','vendor_invite_accepted','INVITE-B'),
 ('demo-admin','vendor_invite_created','INVITE-P'),('manager-a','vendor_assignment_created','WO-TEST-204');
COMMIT;
