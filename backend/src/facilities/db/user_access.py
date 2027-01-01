"""Facilities account storage. Constructing a store does not provision accounts."""
from contextlib import closing
from hashlib import pbkdf2_hmac, sha256
from secrets import compare_digest, token_bytes, token_urlsafe
from time import time
import re
import sqlite3
from backend.src.facilities.db.classroom_sqlite import connect_sqlite

_ITERATIONS = 600_000
_MIN_NEW_PASSWORD = 15

def valid_new_password(password):
    # Existing accounts retain their original hashes; policy applies to new credentials.
    return isinstance(password, str) and _MIN_NEW_PASSWORD <= len(password) <= 512 and bool(password.strip())



def _hash(password, salt):
    return pbkdf2_hmac("sha256", password.encode(), salt, _ITERATIONS)


class UserAccess:
    def __init__(self, path):
        self.path = path
        with closing(connect_sqlite(path)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("""CREATE TABLE IF NOT EXISTS user_access (
                username TEXT PRIMARY KEY,
                role TEXT NOT NULL CHECK(role IN ('employee', 'manager', 'admin', 'hr')),
                active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1)),
                password_salt BLOB NOT NULL,
                password_hash BLOB NOT NULL,
                revision INTEGER NOT NULL DEFAULT 0
            )""")

            if "revision" not in {row[1] for row in db.execute("PRAGMA table_info(user_access)")}:
                db.execute("ALTER TABLE user_access ADD COLUMN revision INTEGER NOT NULL DEFAULT 0")
            # Upgrade the old role constraint without losing accounts or references.
            schema = db.execute("SELECT sql FROM sqlite_master WHERE name='user_access'").fetchone()[0]
            if "'hr'" not in schema:
                db.commit()
                db.execute("PRAGMA foreign_keys=OFF")
                db.execute("BEGIN IMMEDIATE")
                db.execute("""CREATE TABLE user_access_new (
                    username TEXT PRIMARY KEY,
                    role TEXT NOT NULL CHECK(role IN ('employee','manager','admin','hr')),
                    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
                    password_salt BLOB NOT NULL, password_hash BLOB NOT NULL,
                    revision INTEGER NOT NULL DEFAULT 0)""")
                db.execute("INSERT INTO user_access_new SELECT username,role,active,password_salt,password_hash,revision FROM user_access")
                db.execute("DROP TABLE user_access")
                db.execute("ALTER TABLE user_access_new RENAME TO user_access")
                if db.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Cannot migrate user access: foreign-key integrity check failed.")
                db.commit()
                db.execute("PRAGMA foreign_keys=ON")
            db.execute("""CREATE TABLE IF NOT EXISTS staff_access_requests (
                id INTEGER PRIMARY KEY, username TEXT NOT NULL,
                action TEXT NOT NULL CHECK(action IN ('onboard','change_role','offboard','restore')),
                requested_role TEXT CHECK(requested_role IN ('employee','manager')),
                expected_revision INTEGER, requester TEXT NOT NULL, reason TEXT NOT NULL,
                state TEXT NOT NULL DEFAULT 'pending_hr'
                    CHECK(state IN ('pending_hr','pending_admin','rejected','completed')),
                hr_actor TEXT, hr_reason TEXT, admin_actor TEXT, admin_reason TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS staff_open_request
                ON staff_access_requests(username) WHERE state IN ('pending_hr','pending_admin')""")
            db.execute("""CREATE TABLE IF NOT EXISTS login_failures (
                username TEXT PRIMARY KEY, count INTEGER NOT NULL, expires_at INTEGER NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS contract_draft_duties (
                username TEXT PRIMARY KEY REFERENCES user_access(username),
                duty TEXT NOT NULL CHECK(duty IN ('recommend','approve'))
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS finance_reviewers (
                username TEXT PRIMARY KEY REFERENCES user_access(username)
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS user_access_audit (
                id INTEGER PRIMARY KEY,
                changed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                actor TEXT NOT NULL,
                username TEXT NOT NULL,
                active INTEGER NOT NULL CHECK(active IN (0, 1)),
                reason TEXT NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS staff_invites (
                username TEXT PRIMARY KEY,
                role TEXT NOT NULL CHECK(role IN ('employee', 'manager')),
                token_hash BLOB NOT NULL UNIQUE,
                expires_at INTEGER NOT NULL,
                consumed INTEGER NOT NULL DEFAULT 0 CHECK(consumed IN (0, 1))
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS staff_invite_audit (
                id INTEGER PRIMARY KEY,
                changed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                actor TEXT NOT NULL,
                username TEXT NOT NULL,
                role TEXT NOT NULL,
                action TEXT NOT NULL CHECK(action IN ('issued', 'activated')),
                reason TEXT NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS credential_recovery (
                username TEXT PRIMARY KEY REFERENCES user_access(username),
                token_hash BLOB NOT NULL UNIQUE,
                expires_at INTEGER NOT NULL,
                target_revision INTEGER NOT NULL,
                consumed INTEGER NOT NULL DEFAULT 0 CHECK(consumed IN (0,1))
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS credential_audit (
                id INTEGER PRIMARY KEY,
                changed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                actor TEXT NOT NULL,
                username TEXT NOT NULL,
                action TEXT NOT NULL,
                reason TEXT NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS vendor_companies (
                vendor_id TEXT PRIMARY KEY,
                company_name TEXT NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS vendor_login_access (
                username TEXT PRIMARY KEY,
                vendor_id TEXT NOT NULL REFERENCES vendor_companies(vendor_id),
                status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'revoked'))
            )""")

    def add_vendor_companies(self, companies):
        with closing(connect_sqlite(self.path)) as db, db:
            db.executemany("INSERT OR IGNORE INTO vendor_companies VALUES (?, ?)", companies.items())

    def vendor_companies(self):
        with closing(connect_sqlite(self.path)) as db:
            return [dict(vendor_id=vendor_id, company_name=name) for vendor_id, name in
                    db.execute("SELECT vendor_id, company_name FROM vendor_companies ORDER BY company_name")]

    def pending_vendor_logins(self):
        with closing(connect_sqlite(self.path)) as db:
            return [dict(username=user, vendor_id=vendor_id, company_name=name, status=status)
                    for user, vendor_id, name, status in db.execute("""
                        SELECT u.username, u.vendor_id, v.company_name, u.status
                        FROM vendor_login_access u JOIN vendor_companies v ON u.vendor_id = v.vendor_id
                        ORDER BY u.username""")]

    def bootstrap(self, entries):
        with closing(connect_sqlite(self.path)) as db, db:
            existing = {row[0] for row in db.execute("SELECT username FROM user_access")}
            for name, (role, password) in entries.items():
                if name not in existing:
                    salt = token_bytes(16)
                    db.execute("INSERT OR IGNORE INTO user_access (username, role, active, password_salt, password_hash) VALUES (?, ?, 1, ?, ?)",
                               (name, role, salt, _hash(password, salt)))

    def create_initial_admin(self, username, password):
        """Offline operator only: atomic, one-time initialization, never overwrite staff."""
        if not re.fullmatch(r"[a-z][a-z0-9._-]{2,49}", username) or not valid_new_password(password):
            return False
        salt = token_bytes(16)
        hashed = _hash(password, salt)
        with closing(connect_sqlite(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM user_access WHERE role='admin' OR username=?", (username,)).fetchone():
                return False
            db.execute("INSERT INTO user_access (username,role,active,password_salt,password_hash) VALUES (?,'admin',1,?,?)",
                       (username, salt, hashed))
            db.execute("INSERT INTO credential_audit (actor,username,action,reason) VALUES ('local-operator',?,'initial_admin_created','Offline first-admin initialization')",
                       (username,))
        return True

    def create_initial_hr(self, username, password):
        """One-time offline bootstrap after the initial administrator exists."""
        if not re.fullmatch(r"[a-z][a-z0-9._-]{2,49}",username) or not valid_new_password(password):
            return False
        salt=token_bytes(16)
        hashed=_hash(password,salt)
        with closing(connect_sqlite(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM user_access WHERE role='admin' AND active=1").fetchone():
                return False
            if db.execute("SELECT 1 FROM user_access WHERE role='hr' OR username=?",(username,)).fetchone():
                return False
            db.execute("INSERT INTO user_access(username,role,active,password_salt,password_hash) VALUES (?,'hr',1,?,?)",
                       (username,salt,hashed))
            db.execute("INSERT INTO credential_audit(actor,username,action,reason) VALUES ('local-operator',?,'initial_hr_created','Offline HR reviewer initialization')",(username,))
            return True

    def issue_recovery(self, actor, username, revision, reason):
        """Admin issues a single-use code after independently verifying staff identity."""
        if not reason.strip():
            return None
        token = token_urlsafe(32)
        with closing(connect_sqlite(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM user_access WHERE username=? AND role='admin' AND active=1",(actor,)).fetchone():
                return None
            target = db.execute("SELECT revision FROM user_access WHERE username=? AND role IN ('employee','manager','hr') AND active=1",(username,)).fetchone()
            if target is None or target[0] != revision:
                return None
            db.execute("""INSERT INTO credential_recovery(username,token_hash,expires_at,target_revision,consumed)
                VALUES (?,?,?,?,0) ON CONFLICT(username) DO UPDATE SET
                token_hash=excluded.token_hash,expires_at=excluded.expires_at,target_revision=excluded.target_revision,consumed=0""",
                (username,sha256(token.encode()).digest(),int(time())+900,revision))
            db.execute("INSERT INTO credential_audit(actor,username,action,reason) VALUES (?,?,'recovery_issued',?)",
                       (actor,username,reason))
        return token

    def redeem_recovery(self, token, password):
        if not valid_new_password(password):
            return False
        token_hash = sha256(token.encode()).digest()
        with closing(connect_sqlite(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT r.username,r.target_revision FROM credential_recovery r
                JOIN user_access u USING(username)
                WHERE r.token_hash=? AND r.consumed=0 AND r.expires_at>? AND u.active=1
                AND u.role IN ('employee','manager','hr') AND u.revision=r.target_revision""",
                (token_hash,int(time()))).fetchone()
            if row is None:
                return False
            username,revision = row
            salt = token_bytes(16)
            db.execute("UPDATE credential_recovery SET consumed=1 WHERE token_hash=?",(token_hash,))
            db.execute("DELETE FROM login_failures WHERE username=?",(username,))
            db.execute("UPDATE user_access SET password_hash=?,password_salt=?,revision=revision+1 WHERE username=? AND revision=?",
                       (_hash(password,salt),salt,username,revision))
            db.execute("INSERT INTO credential_audit(actor,username,action,reason) VALUES (?,?,'recovery_redeemed','Staff redeemed one-time recovery code')",
                       (username,username))
        return True

    def audit_history(self):
        with closing(connect_sqlite(self.path)) as db:
            db.row_factory=sqlite3.Row
            return [dict(row) for row in db.execute("""
                SELECT changed_at,actor,username,'access_' || CASE active WHEN 1 THEN 'restored' ELSE 'revoked' END AS action,reason FROM user_access_audit
                UNION ALL SELECT changed_at,actor,username,'invite_' || action,reason FROM staff_invite_audit
                UNION ALL SELECT changed_at,actor,username,action,reason FROM credential_audit
                ORDER BY changed_at DESC LIMIT 200""")]

    def invite_staff(self, actor, username, role, reason):
        if role not in {"employee", "manager"}:
            return None
        token = token_urlsafe(32)
        with closing(connect_sqlite(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            authorized = db.execute(
                "SELECT 1 FROM user_access WHERE username=? AND role='admin' AND active=1", (actor,)
            ).fetchone()
            if not authorized or db.execute("SELECT 1 FROM user_access WHERE username=?", (username,)).fetchone():
                return None
            db.execute("""INSERT INTO staff_invites (username, role, token_hash, expires_at, consumed)
                          VALUES (?, ?, ?, ?, 0)
                          ON CONFLICT(username) DO UPDATE SET role=excluded.role,
                          token_hash=excluded.token_hash, expires_at=excluded.expires_at, consumed=0""",
                       (username, role, sha256(token.encode()).digest(), int(time()) + 3600))
            db.execute("""INSERT INTO staff_invite_audit (actor, username, role, action, reason)
                          VALUES (?, ?, ?, 'issued', ?)""", (actor, username, role, reason))
        return token

    def activate_staff(self, token, password):
        if not valid_new_password(password):
            return False
        token_hash = sha256(token.encode()).digest()
        with closing(connect_sqlite(self.path)) as db:
            invite = db.execute("""SELECT username, role FROM staff_invites
                                  WHERE token_hash=? AND consumed=0 AND expires_at>?""",
                                (token_hash, int(time()))).fetchone()
            if invite is None:
                return False
            username, role = invite
            salt = token_bytes(16)
            password_hash = _hash(password, salt)
            with db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT 1 FROM user_access WHERE username=?", (username,)).fetchone():
                    return False
                if db.execute("""UPDATE staff_invites SET consumed=1
                                WHERE token_hash=? AND consumed=0 AND expires_at>?""",
                              (token_hash, int(time()))).rowcount != 1:
                    return False
                db.execute("""INSERT INTO user_access
                              (username, role, active, password_salt, password_hash)
                              VALUES (?, ?, 1, ?, ?)""", (username, role, salt, password_hash))
                db.execute("""INSERT INTO staff_invite_audit (actor, username, role, action, reason)
                              VALUES (?, ?, ?, 'activated', 'One-time setup code redeemed')""",
                           (username, username, role))
        return True

    def seed_contract_draft_duties(self, entries):
        """Provision only explicit initial grants; never override an existing duty."""
        with closing(connect_sqlite(self.path)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.executemany("""INSERT INTO contract_draft_duties (username, duty)
                              SELECT username, ? FROM user_access WHERE username=? AND role='manager'
                              ON CONFLICT(username) DO NOTHING""",
                           ((duty, username) for username, duty in entries.items()))

    def contract_draft_duty(self, username):
        with closing(connect_sqlite(self.path)) as db:
            row = db.execute("""SELECT d.duty FROM contract_draft_duties d JOIN user_access u USING(username)
                                WHERE u.username=? AND u.active=1 AND u.role='manager'""",
                             (username,)).fetchone()
            return row[0] if row else None

    def seed_finance_reviewer(self, username):
        """Explicit fictional bootstrap only; ordinary staff cannot grant this duty."""
        with closing(connect_sqlite(self.path)) as db, db:
            db.execute("""INSERT OR IGNORE INTO finance_reviewers(username)
                SELECT username FROM user_access WHERE username=? AND role='employee'""",(username,))

    def finance_review_enabled(self, username):
        with closing(connect_sqlite(self.path)) as db:
            return bool(db.execute("""SELECT 1 FROM finance_reviewers f JOIN user_access u USING(username)
                WHERE username=? AND role='employee' AND active=1""",(username,)).fetchone())

    def account(self, username):
        with closing(connect_sqlite(self.path)) as db:
            return db.execute(
                "SELECT role, password_salt, password_hash, revision FROM user_access WHERE username = ? AND active = 1",
                (username,),
            ).fetchone()

    @staticmethod
    def authenticate(password, account):
        salt = account[1] if account else bytes(16)
        candidate = _hash(password, salt)
        return bool(compare_digest(candidate, account[2] if account else bytes(32)) and account)

    def list_access(self):
        with closing(connect_sqlite(self.path)) as db:
            return [dict(username=name, role=role, active=bool(active))
                    for name, role, active in db.execute(
                        "SELECT username, role, active FROM user_access ORDER BY username")]

    def access_revisions(self):
        with closing(connect_sqlite(self.path)) as db:
            return dict(db.execute("SELECT username, revision FROM user_access WHERE role != 'admin'"))

    def set_active(self, actor, target, active, revision, reason):
        with closing(connect_sqlite(self.path)) as db, db:
            changed = db.execute(
                """UPDATE user_access SET active = ?, revision = revision + 1
                   WHERE username = ? AND role IN ('employee', 'manager') AND revision = ? AND active != ?
                   AND EXISTS (SELECT 1 FROM user_access WHERE username = ? AND role = 'admin' AND active = 1)""",
                (active, target, revision, active, actor),
            ).rowcount
            if not changed:
                return False
            db.execute("INSERT INTO user_access_audit (actor, username, active, reason) VALUES (?, ?, ?, ?)",
                       (actor, target, active, reason))
            return True

    def workflow_enabled(self):
        with closing(connect_sqlite(self.path)) as db:
            return bool(db.execute("SELECT 1 FROM user_access WHERE role='hr'").fetchone())

    def login_allowed(self, username):
        with closing(connect_sqlite(self.path)) as db:
            row = db.execute("SELECT count,expires_at FROM login_failures WHERE username=?", (username,)).fetchone()
            return row is None or row[1] <= int(time()) or row[0] < 5

    def record_login(self, username, success):
        with closing(connect_sqlite(self.path)) as db, db:
            if success:
                db.execute("DELETE FROM login_failures WHERE username=?", (username,))
            else:
                now = int(time())
                db.execute("DELETE FROM login_failures WHERE expires_at<=?", (now,))
                db.execute("""INSERT INTO login_failures VALUES (?,1,?)
                    ON CONFLICT(username) DO UPDATE SET count=count+1""", (username, now+900))

    @staticmethod
    def _authorized(db, actor, role):
        return bool(db.execute("SELECT 1 FROM user_access WHERE username=? AND role=? AND active=1",
                               (actor,role)).fetchone())

    @staticmethod
    def _expire_access_requests(db):
        # An approval cannot be applied indefinitely. Close old requests atomically
        # rather than allowing a unique pending row to block a new verified request.
        rows=db.execute("""SELECT id,username FROM staff_access_requests
            WHERE state IN ('pending_hr','pending_admin') AND
                  created_at<=datetime('now','-7 days')""").fetchall()
        for request_id,username in rows:
            db.execute("UPDATE staff_access_requests SET state='rejected',updated_at=CURRENT_TIMESTAMP WHERE id=?",(request_id,))
            db.execute("INSERT INTO credential_audit(actor,username,action,reason) VALUES ('system',?,'access_request_expired',?)",
                       (username,f"Request {request_id} expired after seven days"))

    def request_access(self, actor, username, action, requested_role, reason):
        if not re.fullmatch(r"[a-z][a-z0-9._-]{2,49}", username) or not reason.strip():
            return None
        if action not in ("onboard","change_role","offboard","restore"):
            return None
        if (action in ("onboard","change_role")) != (requested_role in ("employee","manager")):
            return None
        if action in ("offboard","restore") and requested_role is not None:
            return None
        with closing(connect_sqlite(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not self._authorized(db,actor,"manager") or actor == username:
                return None
            self._expire_access_requests(db)
            existing = db.execute("SELECT role,active,revision FROM user_access WHERE username=?", (username,)).fetchone()
            if action=="onboard":
                if existing or db.execute("SELECT 1 FROM staff_invites WHERE username=? AND consumed=0 AND expires_at>?",(username,int(time()))).fetchone():
                    return None
                revision = None
            else:
                if not existing or existing[0] not in ("employee","manager"):
                    return None
                if action=="restore" and existing[1] or action!="restore" and not existing[1]:
                    return None
                if action=="change_role" and existing[0]==requested_role:
                    return None
                revision=existing[2]
            try:
                cur=db.execute("""INSERT INTO staff_access_requests
                    (username,action,requested_role,expected_revision,requester,reason)
                    VALUES(?,?,?,?,?,?)""",(username,action,requested_role,revision,actor,reason))
            except sqlite3.IntegrityError:
                return None
            db.execute("INSERT INTO credential_audit(actor,username,action,reason) VALUES (?,?,?,?)",
                       (actor,username,"access_request_submitted",reason))
            return cur.lastrowid

    def access_requests(self, actor, role):
        with closing(connect_sqlite(self.path)) as db:
            db.row_factory=sqlite3.Row
            if role not in ("manager","hr","admin") or not self._authorized(db,actor,role):
                return []
            sql="SELECT *,created_at<=datetime('now','-7 days') AS expired FROM staff_access_requests"
            rows=[]
            for row in db.execute(sql+(" WHERE requester=?" if role=="manager" else "")+
                     " ORDER BY id DESC LIMIT 200",(actor,) if role=="manager" else ()):
                item=dict(row)
                if item.pop("expired") and item["state"] in ("pending_hr","pending_admin"):
                    item["state"]="expired"
                rows.append(item)
            return rows

    def review_access(self, actor, request_id, approve, reason):
        if not reason.strip():
            return False
        with closing(connect_sqlite(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not self._authorized(db,actor,"hr"):
                return False
            self._expire_access_requests(db)
            changed=db.execute("""UPDATE staff_access_requests SET state=?,hr_actor=?,hr_reason=?,updated_at=CURRENT_TIMESTAMP
                WHERE id=? AND state='pending_hr' AND requester!=? AND username!=?""",
                ("pending_admin" if approve else "rejected",actor,reason,request_id,actor,actor)).rowcount==1
            if changed:
                username=db.execute("SELECT username FROM staff_access_requests WHERE id=?",(request_id,)).fetchone()[0]
                db.execute("INSERT INTO credential_audit(actor,username,action,reason) VALUES (?,?,?,?)",
                    (actor,username,"hr_review_recorded",reason))
            return changed

    def execute_access(self, actor, request_id, approve, reason):
        if not reason.strip():
            return None
        with closing(connect_sqlite(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not self._authorized(db,actor,"admin"):
                return None
            self._expire_access_requests(db)
            row=db.execute("""SELECT username,action,requested_role,expected_revision,requester,hr_actor
                FROM staff_access_requests WHERE id=? AND state='pending_admin'""",(request_id,)).fetchone()
            if not row:
                return None
            username,action,role,revision,requester,hr_actor=row
            if actor in (username,requester,hr_actor) or not self._authorized(db,requester,"manager") or not self._authorized(db,hr_actor,"hr"):
                return None
            result={"request_id":request_id,"state":"rejected"}
            if approve:
                if action=="onboard":
                    if db.execute("SELECT 1 FROM user_access WHERE username=?",(username,)).fetchone():
                        return None
                    if db.execute("SELECT 1 FROM staff_invites WHERE username=? AND consumed=0 AND expires_at>?",(username,int(time()))).fetchone():
                        return None
                    token=token_urlsafe(32)
                    db.execute("""INSERT INTO staff_invites VALUES (?,?,?,?,0)
                        ON CONFLICT(username) DO UPDATE SET role=excluded.role,
                        token_hash=excluded.token_hash,expires_at=excluded.expires_at,consumed=0""",
                        (username,role,sha256(token.encode()).digest(),int(time())+3600))
                    db.execute("INSERT INTO staff_invite_audit(actor,username,role,action,reason) VALUES (?,?,?,'issued',?)",
                               (actor,username,role,reason))
                    result["setup_code"]=token
                else:
                    current=db.execute("SELECT role,active,revision FROM user_access WHERE username=?",(username,)).fetchone()
                    if not current or current[0] not in ("employee","manager") or current[2]!=revision:
                        return None
                    if action=="change_role":
                        db.execute("UPDATE user_access SET role=?,revision=revision+1 WHERE username=?",(role,username))
                        # Never carry special approval/finance powers into a new role.
                        db.execute("DELETE FROM contract_draft_duties WHERE username=?",(username,))
                        db.execute("DELETE FROM finance_reviewers WHERE username=?",(username,))
                    else:
                        active=int(action=="restore")
                        db.execute("UPDATE user_access SET active=?,revision=revision+1 WHERE username=?",(active,username))
                        db.execute("INSERT INTO user_access_audit(actor,username,active,reason) VALUES (?,?,?,?)",(actor,username,active,reason))
                    db.execute("DELETE FROM credential_recovery WHERE username=?",(username,))
                result["state"]="completed"
            db.execute("""UPDATE staff_access_requests SET state=?,admin_actor=?,admin_reason=?,updated_at=CURRENT_TIMESTAMP
                WHERE id=?""",(result["state"],actor,reason,request_id))
            db.execute("INSERT INTO credential_audit(actor,username,action,reason) VALUES (?,?,?,?)",
                       (actor,username,"request_"+action+"_"+result["state"],reason))
            return result
