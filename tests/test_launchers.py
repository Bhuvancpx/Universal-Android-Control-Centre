"""Static checks for the Windows launcher scripts (no process is started).

They guard the one-click entry point: Python discovery, the 3.10+ version gate,
the venv path, dependency install and the main.py invocation.
"""
from __future__ import annotations
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.uacc = (ROOT / "UACC.bat").read_text(encoding="utf-8", errors="replace")
        self.run = (ROOT / "run.bat").read_text(encoding="utf-8", errors="replace")
        self.install = (ROOT / "install.bat").read_text(encoding="utf-8", errors="replace")

    def test_entry_points_exist(self):
        for name in ("UACC.bat", "run.bat", "install.bat", "main.py", "requirements.txt"):
            self.assertTrue((ROOT / name).exists(), name)

    def test_version_gate_slices_the_major_version(self):
        """%PY_VERSION:~7,5% turns 'Python 3.12.0' into '3.12.' -> 3 and 12."""
        self.assertIn("%PY_VERSION:~7,5%", self.uacc)
        self.assertNotIn("%PY_VERSION:~8,5%", self.uacc)
        self.assertIn("LSS 10", self.uacc)

    def test_venv_python_is_used(self):
        self.assertIn(r"%VENV_DIR%\Scripts\python.exe", self.uacc)
        self.assertIn(r".venv\Scripts\python.exe", self.run)
        self.assertIn(r".venv\Scripts\python.exe", self.install)

    def test_dependencies_come_from_requirements(self):
        self.assertIn("requirements.txt", self.uacc)
        self.assertIn("requirements.txt", self.install)
        self.assertIn("PySide6", (ROOT / "requirements.txt").read_text(encoding="utf-8"))

    def test_launchers_run_main_py_from_the_project_folder(self):
        self.assertRegex(self.uacc, r"python\.exe\" \"%PROJECT_DIR%main\.py\"")
        self.assertRegex(self.run, r"python\.exe\" main\.py")
        self.assertIn('cd /d "%~dp0"', self.run)
        self.assertIn('cd /d "%~dp0"', self.install)

    def test_errors_are_reported_with_a_pause(self):
        self.assertIn(":error", self.uacc)
        self.assertIn("pause", self.uacc)
        self.assertIn("pause", self.install)

    def test_no_destructive_commands_in_launchers(self):
        for name in ("UACC.bat", "run.bat", "install.bat"):
            text = (ROOT / name).read_text(encoding="utf-8", errors="replace").lower()
            for bad in ("format ", "shutdown", "rd /s /q \"c:", "del /f /s"):
                self.assertNotIn(bad, text, f"{name} contains {bad}")


if __name__ == "__main__":
    unittest.main()
