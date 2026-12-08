import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.adb import locate_adb


class AdbLocationTests(unittest.TestCase):
    def test_finds_adb_in_android_sdk_root(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            adb_path = Path(temp_dir) / "platform-tools" / "adb.exe"
            adb_path.parent.mkdir()
            adb_path.touch()

            with patch.dict(
                os.environ,
                {
                    "ADB_PATH": "",
                    "ANDROID_HOME": "",
                    "ANDROID_SDK_ROOT": temp_dir,
                },
            ), patch("core.adb.shutil.which", return_value=None):
                self.assertEqual(locate_adb(), str(adb_path))


if __name__ == "__main__":
    unittest.main()
