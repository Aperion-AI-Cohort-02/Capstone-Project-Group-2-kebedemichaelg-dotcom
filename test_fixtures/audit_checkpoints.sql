-- Keep this fixture in a separate SQLite file from the event database.
CREATE TABLE audit_checkpoints (
 stream_id TEXT PRIMARY KEY NOT NULL,
 event_count INTEGER NOT NULL CHECK(typeof(event_count)='integer' AND event_count>0),
 tail_digest TEXT NOT NULL CHECK(length(tail_digest)=64 AND tail_digest NOT GLOB '*[^0-9a-f]*'),
 source TEXT NOT NULL CHECK(length(trim(source))>0),
 recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TRIGGER audit_checkpoint_no_update BEFORE UPDATE ON audit_checkpoints
 BEGIN SELECT RAISE(ABORT,'Do not replace a saved checkpoint'); END;
CREATE TRIGGER audit_checkpoint_no_delete BEFORE DELETE ON audit_checkpoints
 BEGIN SELECT RAISE(ABORT,'Do not remove a saved checkpoint'); END;
