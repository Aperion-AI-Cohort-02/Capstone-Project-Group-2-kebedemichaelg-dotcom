-- First slice of the acceptance-test database. This is not a portal migration.
PRAGMA foreign_keys = ON;
BEGIN;

CREATE TABLE buildings (
    id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE locations (
    id TEXT PRIMARY KEY NOT NULL,
    building_id TEXT NOT NULL REFERENCES buildings(id),
    room_number TEXT NOT NULL,
    UNIQUE (building_id, room_number)
);

CREATE TABLE assets (
    id TEXT PRIMARY KEY NOT NULL,
    location_id TEXT NOT NULL REFERENCES locations(id),
    label TEXT NOT NULL,
    UNIQUE (id, location_id)
);

CREATE TABLE work_orders (
    id TEXT PRIMARY KEY NOT NULL,
    location_id TEXT NOT NULL REFERENCES locations(id),
    asset_id TEXT,
    description TEXT NOT NULL CHECK (length(trim(description)) > 0),
    -- The equipment must be in the exact room on the order, not just any Room 204.
    FOREIGN KEY (asset_id, location_id) REFERENCES assets(id, location_id)
);

INSERT INTO buildings VALUES ('A', 'Building A'), ('B', 'Building B');
INSERT INTO locations VALUES ('A-204', 'A', '204'), ('B-204', 'B', '204');
INSERT INTO assets VALUES ('AHU-A-204', 'A-204', 'Air handler A-204');
INSERT INTO work_orders VALUES ('WO-TEST-204', 'A-204', 'AHU-A-204', 'Room 204 is too warm.');

COMMIT;
