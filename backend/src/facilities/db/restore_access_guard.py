"""Offline fail-closed access reconciliation check for an isolated restore.
Never writes the database or exports passwords, hashes, salts or tokens.
A trusted, current identity snapshot must be retained independently of backups.
"""
import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

def access_manifest(db_path):
    path=Path(db_path).resolve()
    if not path.is_file():
        raise ValueError("Account database is missing.")
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchone()!=("ok",):
            raise ValueError("Database integrity check failed.")
        rows=db.execute("SELECT username,role,active,revision FROM user_access ORDER BY username").fetchall()
        duties=db.execute("SELECT username,duty FROM contract_draft_duties ORDER BY username").fetchall()
        finance=db.execute("SELECT username FROM finance_reviewers ORDER BY username").fetchall()
        return {"version":1,"accounts":[list(row) for row in rows],
                "contract_duties":[list(row) for row in duties],"finance_reviewers":[list(row) for row in finance]}

def manifest_bytes(db_path):
    return (json.dumps(access_manifest(db_path),sort_keys=True,separators=(",",":"))+"\n").encode("utf-8")

def verify_restored_access(db_path,manifest_path,approved_digest):
    raw=Path(manifest_path).read_bytes()
    if len(approved_digest)!=64 or hashlib.sha256(raw).hexdigest()!=approved_digest.lower():
        return False
    if manifest_bytes(db_path)!=raw:
        return False
    # Do not revive pre-backup setup or recovery capability. Reissue only after
    # an authorized operator has reconciled the restore and invalidated codes.
    path=Path(db_path).resolve()
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as db:
        return not any(db.execute(f"SELECT 1 FROM {table} WHERE consumed=0 AND expires_at>CAST(strftime('%s','now') AS INTEGER) LIMIT 1").fetchone()
                       for table in ("staff_invites","credential_recovery"))

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="command",required=True)
    snapshot=sub.add_parser("snapshot")
    snapshot.add_argument("--database",required=True,type=Path)
    snapshot.add_argument("--output",required=True,type=Path)
    check=sub.add_parser("check")
    check.add_argument("--database",required=True,type=Path)
    check.add_argument("--manifest",required=True,type=Path)
    check.add_argument("--approved-sha256",required=True)
    args=parser.parse_args()
    try:
        if args.command=="snapshot":
            data=manifest_bytes(args.database)
            with args.output.open("xb") as f:
                f.write(data)
            print("Record with authorized reviewer:",hashlib.sha256(data).hexdigest())
            return 0
        if verify_restored_access(args.database,args.manifest,args.approved_sha256):
            print("Access metadata matches independently approved current snapshot.")
            return 0
    except (OSError,ValueError,sqlite3.Error):
        pass
    print("RESTORE BLOCKED: reconcile current identity, grants and revisions before enabling access.")
    return 2

if __name__=="__main__":
    raise SystemExit(main())
