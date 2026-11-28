"""Installer configuration tests: the Windows scripts must not repeat the broken 6.6.0 pin,
must use the project-relative .venv Python, and must never install packages globally."""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8", errors="replace")


class RequirementsTests(unittest.TestCase):
    def test_requirements_are_not_pinned_to_an_exact_pyside_version(self):
        text = read("requirements.txt")
        lines = [l.strip() for l in text.splitlines() if l.strip() and not l.strip().startswith("#")]
        self.assertTrue(any(l.lower().startswith("pyside6") for l in lines))
        self.assertIsNone(re.search(r"pyside6\s*==", text, re.I),
                          "an exact PySide6 pin breaks installs on newer Python versions")
        self.assertIsNone(re.search(r"pyside6\s*==\s*6\.6", text, re.I))

    def test_requirements_only_contain_the_gui_dependency(self):
        pkgs = [l.split(">=")[0].split("==")[0].strip().lower()
                for l in read("requirements.txt").splitlines()
                if l.strip() and not l.strip().startswith("#")]
        self.assertEqual(pkgs, ["pyside6"])


class BatchScriptTests(unittest.TestCase):
    def setUp(self):
        self.install = read("install.bat")
        self.run = read("run.bat")
        self.combo = read("install_and_run.bat")

    def test_install_uses_project_relative_paths(self):
        self.assertIn("%~dp0", self.install)
        self.assertIn("cd /d \"%~dp0\"", self.install)

    def test_install_uses_the_venv_python_and_never_the_system_one_for_packages(self):
        self.assertIn(".venv\\Scripts\\python.exe", self.install)
        self.assertNotIn("%SYS_PY% -m pip", self.install)
        self.assertNotIn("-m python -m pip", self.install)
        self.assertIn("\"%VENV_PY%\" -m pip", self.install)

    def test_install_checks_the_python_version(self):
        self.assertIn("sys.version_info >= (3,10)", self.install)
        self.assertIn("py -3", self.install)

    def test_install_reuses_an_existing_environment(self):
        self.assertIn('if exist "%VENV_PY%"', self.install)
        self.assertIn("Reusing", self.install)
        self.assertIn("-m venv", self.install)

    def test_install_verifies_pyside_and_the_application_imports(self):
        self.assertIn("import PySide6", self.install)
        self.assertIn("import core.adb", self.install)
        self.assertIn("ui.main_window", self.install)

    def test_install_has_progress_and_error_handling(self):
        self.assertRegex(self.install, r"\[1/\d\]")
        self.assertIn(":fail", self.install)
        self.assertIn("NO_PAUSE", self.install)
        self.assertIn("--disable-pip-version-check", self.install)

    def test_run_uses_the_venv_and_starts_main(self):
        self.assertIn('"%VENV_PY%" "%PROJECT%main.py"', self.run)
        self.assertIn(".venv\\Scripts\\python.exe", self.run)
        self.assertIn("install.bat", self.run)
        self.assertIn("cd /d \"%~dp0\"", self.run)

    def test_install_and_run_installs_then_launches(self):
        self.assertIn('install.bat" --no-pause', self.combo)
        self.assertIn('run.bat', self.combo)
        self.assertIn("pause", self.combo)

    def test_scripts_are_windows_crlf(self):
        raw = (ROOT / "install.bat").read_bytes()
        self.assertIn(b"\r\n", raw, "batch files should use CRLF line endings on Windows")


class PythonCompatibilityTests(unittest.TestCase):
    def test_running_python_meets_the_documented_minimum(self):
        self.assertGreaterEqual(sys.version_info[:2], (3, 10))

    def test_core_modules_import_on_this_interpreter(self):
        import core.adb          # noqa: F401
        import core.apps         # noqa: F401
        import core.diagnostics  # noqa: F401
        import core.diagnostics_engine  # noqa: F401
        import core.report       # noqa: F401
        import core.engine       # noqa: F401
        import core.parsers      # noqa: F401

    def test_no_batch_file_installs_globally(self):
        for name in ("install.bat", "install_and_run.bat", "run.bat"):
            text = read(name)
            for line in text.splitlines():
                if "-m pip install" in line:
                    self.assertIn("VENV_PY", line, f"global install risk in {name}: {line.strip()}")


if __name__ == "__main__":
    unittest.main()
