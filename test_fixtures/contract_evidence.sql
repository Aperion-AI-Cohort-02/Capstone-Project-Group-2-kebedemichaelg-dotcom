BEGIN;
CREATE TABLE documents(
 id TEXT PRIMARY KEY NOT NULL, source_path TEXT NOT NULL,
 sha256 TEXT NOT NULL CHECK(length(sha256)=64), UNIQUE(source_path,sha256)
);
CREATE TABLE contracts(
 id TEXT PRIMARY KEY NOT NULL, vendor_id TEXT NOT NULL REFERENCES vendors(id), title TEXT NOT NULL
);
CREATE TABLE contract_versions(
 id TEXT PRIMARY KEY NOT NULL, contract_id TEXT NOT NULL REFERENCES contracts(id),
 revision INTEGER NOT NULL CHECK(revision>0), document_id TEXT NOT NULL REFERENCES documents(id),
 valid_from TEXT NOT NULL, valid_until TEXT NOT NULL CHECK(valid_until>valid_from),
 UNIQUE(contract_id,revision)
);
CREATE TABLE contract_clauses(
 version_id TEXT NOT NULL REFERENCES contract_versions(id), code TEXT NOT NULL,
 page INTEGER NOT NULL CHECK(page>0), excerpt TEXT NOT NULL CHECK(length(trim(excerpt))>0),
 PRIMARY KEY(version_id,code)
);
CREATE TABLE contract_coverage(
 version_id TEXT NOT NULL REFERENCES contract_versions(id), asset_id TEXT NOT NULL REFERENCES assets(id),
 PRIMARY KEY(version_id,asset_id)
);
CREATE TABLE specialist_findings(
 id INTEGER PRIMARY KEY, work_order_id TEXT NOT NULL REFERENCES work_orders(id),
 specialist TEXT NOT NULL CHECK(specialist IN ('contract','maintenance','invoice')),
 outcome TEXT NOT NULL CHECK(outcome IN ('supported','review_needed','advisory')),
 summary TEXT NOT NULL,
 clause_version_id TEXT, clause_code TEXT, prior_finding_id INTEGER,
 CHECK((clause_version_id IS NULL)=(clause_code IS NULL)),
 FOREIGN KEY(clause_version_id,clause_code) REFERENCES contract_clauses(version_id,code),
 FOREIGN KEY(prior_finding_id,work_order_id) REFERENCES specialist_findings(id,work_order_id),
 UNIQUE(id,work_order_id)
);
COMMIT;
