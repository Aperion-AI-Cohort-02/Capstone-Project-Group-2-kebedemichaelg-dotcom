"""Facilities account storage. Constructing a store does not provision accounts."""
from contextlib import closing
from hashlib import pbkdf2_hmac, sha256
from secrets import compare_digest, token_bytes, token_urlsafe
from time import time
import sqlite3

_ITERATIONS = 600_000


def _hash(password, salt):
    return pbkdf2_hmac("sha256", password.encode(), salt, _ITERATIONS)


class UserAccess:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("""CREATE TABLE IF NOT EXISTS user_access (
                username TEXT PRIMARY KEY,
                role TEXT NOT NULL CHECK(role IN ('employee', 'manager', 'admin')),
                active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1)),
                password_salt BLOB NOT NULL,
                password_hash BLOB NOT NULL,
                revision INTEGER NOT NULL DEFAULT 0
            )""")

            if "revision" not in {row[1] for row in db.execute("PRAGMA table_info(user_access)")}:
                db.execute("ALTER TABLE user_access ADD COLUMN revision INTEGER NOT NULL DEFAULT 0")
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
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executemany("INSERT OR IGNORE INTO vendor_companies VALUES (?, ?)", companies.items())

    def vendor_companies(self):
        with closing(sqlite3.connect(self.path)) as db:
            return [dict(vendor_id=vendor_id, company_name=name) for vendor_id, name in
                    db.execute("SELECT vendor_id, company_name FROM vendor_companies ORDER BY company_name")]

    def pending_vendor_logins(self):
        with closing(sqlite3.connect(self.path)) as db:
            return [dict(username=user, vendor_id=vendor_id, company_name=name, status=status)
                    for user, vendor_id, name, status in db.execute("""
                        SELECT u.username, u.vendor_id, v.company_name, u.status
                        FROM vendor_login_access u JOIN vendor_companies v ON u.vendor_id = v.vendor_id
                        ORDER BY u.username""")]

    def bootstrap(self, entries):
        with closing(sqlite3.connect(self.path)) as db, db:
            existing = {row[0] for row in db.execute("SELECT username FROM user_access")}
            for name, (role, password) in entries.items():
                if name not in existing:
                    salt = token_bytes(16)
                    db.execute("INSERT OR IGNORE INTO user_access (username, role, active, password_salt, password_hash) VALUES (?, ?, 1, ?, ?)",
                               (name, role, salt, _hash(password, salt)))

    def invite_staff(self, actor, username, role, reason):
        if role not in {"employee", "manager"}:
            return None
        token = token_urlsafe(32)
        with closing(sqlite3.connect(self.path)) as db, db:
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
        token_hash = sha256(token.encode()).digest()
        with closing(sqlite3.connect(self.path)) as db:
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
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.executemany("""INSERT INTO contract_draft_duties (username, duty)
                              SELECT username, ? FROM user_access WHERE username=? AND role='manager'
                              ON CONFLICT(username) DO NOTHING""",
                           ((duty, username) for username, duty in entries.items()))

    def contract_draft_duty(self, username):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("""SELECT d.duty FROM contract_draft_duties d JOIN user_access u USING(username)
                                WHERE u.username=? AND u.active=1 AND u.role='manager'""",
                             (username,)).fetchone()
            return row[0] if row else None

    def seed_finance_reviewer(self, username):
        """Explicit fictional bootstrap only; ordinary staff cannot grant this duty."""
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""INSERT OR IGNORE INTO finance_reviewers(username)
                SELECT username FROM user_access WHERE username=? AND role='employee'""",(username,))

    def finance_review_enabled(self, username):
        with closing(sqlite3.connect(self.path)) as db:
            return bool(db.execute("""SELECT 1 FROM finance_reviewers f JOIN user_access u USING(username)
                WHERE username=? AND role='employee' AND active=1""",(username,)).fetchone())

    def account(self, username):
        with closing(sqlite3.connect(self.path)) as db:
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
        with closing(sqlite3.connect(self.path)) as db:
            return [dict(username=name, role=role, active=bool(active))
                    for name, role, active in db.execute(
                        "SELECT username, role, active FROM user_access ORDER BY username")]

    def access_revisions(self):
        with closing(sqlite3.connect(self.path)) as db:
            return dict(db.execute("SELECT username, revision FROM user_access WHERE role != 'admin'"))

    def set_active(self, actor, target, active, revision, reason):
        with closing(sqlite3.connect(self.path)) as db, db:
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
