"""Synthetic restore guard test: never reads actual account records."""
import hashlib
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from backend.src.facilities.db.user_access import UserAccess
from backend.src.facilities.db.restore_access_guard import manifest_bytes,verify_restored_access

class TestRestoreAccessGuard(unittest.TestCase):
    def test_guard_stops_old_backup_and_accepts_reconciled_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            live=root/"fictional-current.sqlite"
            restore=root/"fictional-restore.sqlite"
            manifest=root/"current-access.json"
            store=UserAccess(live)
            store.bootstrap({"fake-admin":("admin","fictional-test-password"),"fake-staff":("employee","fictional-test-password")})
            with closing(sqlite3.connect(live)) as source, closing(sqlite3.connect(restore)) as dest:
                source.backup(dest)
            self.assertTrue(UserAccess(restore).account("fake-staff"))
            self.assertTrue(store.set_active("fake-admin","fake-staff",False,0,"Fictional offboarding"))
            data=manifest_bytes(live)
            manifest.write_bytes(data)
            digest=hashlib.sha256(data).hexdigest()
            self.assertFalse(verify_restored_access(restore,manifest,digest))
            self.assertNotIn(b"fictional-test-password",data)
            self.assertNotIn(b"password_hash",data)
            self.assertTrue(UserAccess(restore).set_active("fake-admin","fake-staff",False,0,"Reconciled approved offboarding"))
            self.assertIsNone(UserAccess(restore).account("fake-staff"))
            self.assertTrue(verify_restored_access(restore,manifest,digest))
            self.assertFalse(verify_restored_access(restore,manifest,"f"*64))
            code=UserAccess(restore).invite_staff("fake-admin","fake-new","employee","Fictional invitation")
            self.assertIsNotNone(code)
            self.assertFalse(verify_restored_access(restore,manifest,digest))
            with closing(sqlite3.connect(restore)) as db, db:
                db.execute("UPDATE staff_invites SET consumed=1")
            self.assertTrue(verify_restored_access(restore,manifest,digest))

if __name__=="__main__":
    unittest.main()
