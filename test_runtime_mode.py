"""Startup must reject non-demo profiles before touching configured storage."""
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from backend.src.facilities.api.split_app import configure, create_app
from backend.src.facilities.db.seed import main as seed


class RuntimeModeTest(unittest.TestCase):
    def test_non_demo_profiles_stop_before_storage_or_demo_flags(self):
        with TemporaryDirectory() as tmp:
            for mode in (None, "", "production", "staging", "typo"):
                for start in (create_app, seed):
                    with self.subTest(mode=mode, start=start.__name__):
                        directory = Path(tmp) / "must-not-exist"
                        with patch.dict(os.environ, {}, clear=True):
                            os.environ["FACILITIES_SPLIT_DATA_DIR"] = str(directory)
                            if mode is not None:
                                os.environ["FACILITIES_RUNTIME_MODE"] = mode
                            with self.assertRaisesRegex(
                                RuntimeError, "Production startup is disabled|explicit"
                            ):
                                start()
                            self.assertNotIn("FACILITIES_ROLE_DEMO", os.environ)
                            self.assertFalse(directory.exists())

    def test_demo_profile_configures_explicit_storage(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ, {}, clear=True):
            directory = Path(tmp) / "demo"
            os.environ["FACILITIES_RUNTIME_MODE"] = "demo"
            self.assertEqual(configure(directory), directory.resolve())
            self.assertTrue(directory.is_dir())
            self.assertEqual(os.environ["FACILITIES_ROLE_DEMO"], "1")
            self.assertEqual(Path(os.environ["FACILITIES_CHECKPOINT_DB"]), directory.resolve() / "tickets.sqlite")


if __name__ == "__main__":
    unittest.main()
