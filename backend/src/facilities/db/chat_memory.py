"""One bounded employee chat snapshot, keyed only by the authenticated account."""
from contextlib import closing
import json
import sqlite3


class ChatMemory:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS employee_chat_memory (
                owner TEXT PRIMARY KEY, revision INTEGER NOT NULL, snapshot TEXT NOT NULL
            )""")

    def read(self, owner):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT revision,snapshot FROM employee_chat_memory WHERE owner=?", (owner,)).fetchone()
        return {"revision": row[0], **json.loads(row[1])} if row else {
            "revision": 0, "messages": [], "draft": None, "waiting": False,
        }

    def save(self, owner, revision, snapshot):
        with closing(sqlite3.connect(self.path)) as db, db:
            data = json.dumps(snapshot, ensure_ascii=False)
            if revision == 0:
                count = db.execute("INSERT OR IGNORE INTO employee_chat_memory VALUES (?,1,?)",
                                   (owner,data)).rowcount
            else:
                count = db.execute("""UPDATE employee_chat_memory SET revision=revision+1,snapshot=?
                                      WHERE owner=? AND revision=?""", (data,owner,revision)).rowcount
        return revision + 1 if count else None
