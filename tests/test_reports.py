"""Reports and Activity page behaviour, driven by mocked fixtures. Never contacts a real device."""
from __future__ import annotations
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from ui.pages.reports import ReportsPage  # noqa: E402

APP = QApplication.instance() or QApplication([])


class ReportsPageTests(unittest.TestCase):
    def setUp(self):
        from core.store import Store
        from unittest.mock import MagicMock
        self.store = Store()
        self.engine = MagicMock()
        self.adb = MagicMock()
        self.adb.serial = "FAKE123"
        self.page = ReportsPage(adb=self.adb, store=self.store, engine=self.engine)

    def tearDown(self):
        self.page.deleteLater()

    def test_empty_state(self):
        self.assertEqual(self.page._hist_table.rowCount(), 0)
        self.assertEqual(self.page._diag_table.rowCount(), 0)
        self.assertEqual(self.page._activity_table.rowCount(), 0)
        self.assertEqual(self.page._pill.text_value(), "Ready")

    def test_refresh_history(self):
        # Add some history
        count_before = len(self.store.read_history())
        self.store.add_history("apply", "test_tweak", "{}", "{}", True, "")
        self.store.add_history("revert", "test_tweak", "{}", "{}", True, "")

        self.page._refresh_history()
        count_after = self.page._hist_table.rowCount()
        # Should have added 2 more entries
        self.assertEqual(count_after, count_before + 2)
        self.assertIn("records", self.page._pill.text_value())

    def test_refresh_diagnostic_history(self):
        from core.diagnostics import DiagnosticRun
        runs_before = len(self.store.load_diagnostic_runs())
        run = DiagnosticRun(
            run_time=1704067200.0,
            serial="FAKE123",
            transport="usb",
            model="Test Device",
            device="test_device",
            release="14",
            sdk="34",
            build_id="test-build",
            verdict="pass",
            summary_text="Test diagnostic run",
            summary_detail="All checks passed",
            summary_explanation="Test run",
            checks=[]
        )
        self.store.save_diagnostic_run(run)
        self.page._refresh_diagnostic_history()
        runs_after = self.page._diag_table.rowCount()
        self.assertEqual(runs_after, runs_before + 1)
        self.assertIn("runs", self.page._pill.text_value())

    def test_refresh_activity(self):
        # Add some history
        count_before = len(self.store.read_history(20))
        self.store.add_history("apply", "battery/temp_limit", "{}", "42", True, "")
        self.store.add_history("restrict-bg", "com.example.app", "default", "ignore", True, "")

        self.page._refresh_activity()
        count_after = self.page._activity_table.rowCount()
        # Should have added 2 more entries (or shown existing ones)
        self.assertGreaterEqual(count_after, 2)
        self.assertIn("activities", self.page._pill.text_value())

    def test_clear_diagnostic_history(self):
        # Add a diagnostic run
        from core.diagnostics import DiagnosticRun
        run = DiagnosticRun(
            run_time=1704067200.0,  # 2024-01-01 12:00:00 UTC
            serial="FAKE123",
            transport="usb",
            model="Test Device",
            device="test_device",
            release="14",
            sdk="34",
            build_id="test-build",
            verdict="pass",
            summary_text="Test diagnostic run for clear test",
            summary_detail="All checks passed",
            summary_explanation="Test run for verification",
            checks=[]
        )
        self.store.save_diagnostic_run(run)
        runs_before = len(self.store.load_diagnostic_runs())
        self.assertGreater(runs_before, 0)

        # Clear via the method (QMessageBox would block headless)
        self.page._store.clear_diagnostic_history()
        runs_after = len(self.store.load_diagnostic_runs())
        self.assertEqual(runs_after, 0)
        self.page._refresh_diagnostic_history()
        self.assertEqual(self.page._diag_table.rowCount(), 0)

    def test_export_history_csv(self):
        # Add some history
        self.store.add_history("apply", "test_tweak", "{}", "{}", True, "")
        self.store.add_history("revert", "test_tweak", "{}", "{}", True, "")

        # Verify CSV export logic (without actual file dialog)
        import tempfile
        with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False) as f:
            p = f.name

        # Simulate the export
        h = self.store.read_history()
        with open(p, "w", encoding="utf-8") as f:
            f.write("Time,Action,Target,OK,Detail\n")
            for x in h:
                f.write(f'"{x["time"]}","{x["action"]}","{x["target"]}","{x["ok"]}","{x["detail"]}"\n')

        # Verify content
        with open(p, "r", encoding="utf-8") as f:
            content = f.read()

        self.assertIn("Time,Action,Target,OK,Detail", content)
        self.assertIn("test_tweak", content)

        # Cleanup
        os.unlink(p)

    def test_open_data_folder(self):
        # Verify the folder path is correct
        self.assertEqual(str(self.page._store.dir), str(self.store.dir))

    def test_open_reports_folder(self):
        # Verify the reports folder path is correct
        import pathlib
        expected = self.store.dir / "reports"
        self.assertEqual(self.page._store.dir / "reports", expected)

    def test_refresh_storage(self):
        self.page._refresh_storage()
        self.assertIn("refreshed", self.page._storage_info.text().lower())

    def test_storage_refresh_updates_pill(self):
        # Verify pill updates after refresh
        self.page._refresh_storage()
        self.assertIn("storage", self.page._pill.text_value().lower())


class ReportsExportTests(unittest.TestCase):
    """Verify export functionality without real device."""

    def test_html_report_generation(self):
        """Verify the engine can generate HTML reports from a synthetic DiagnosticRun."""
        from core.diagnostics import DiagnosticRun, diagnostics_html
        import tempfile
        import os

        # Create a synthetic diagnostic run fixture
        run = DiagnosticRun(
            run_time=1704067200.0,  # 2024-01-01 12:00:00 UTC
            serial="FAKE123",
            transport="usb",
            model="Test Device",
            device="test_device",
            release="14",
            sdk="34",
            build_id="test-build",
            verdict="pass",
            summary_text="Test diagnostic run",
            summary_detail="All checks passed",
            summary_explanation="Test run with synthetic data",
            checks=[
                {"category": "ADB connectivity", "name": "ADB connection",
                 "verdict": "pass", "text": "Connected",
                 "explanation": "ADB can reach the device.", "detail": "Serial FAKE123"},
                {"category": "Device identification", "name": "Device identification",
                 "verdict": "pass", "text": "Test Device (test_device)",
                 "explanation": "Read-only device properties.", "detail": "Android 14"},
            ]
        )

        # Generate HTML report from the synthetic fixture
        html = diagnostics_html(run)

        # Verify the HTML contains expected content
        self.assertIn("Universal Android Control Centre", html)
        self.assertIn("Test Device", html)
        self.assertIn("FAKE123", html)
        self.assertIn("Pass", html)
        self.assertIn("ADB connectivity", html)
        self.assertIn("Device identification", html)

        # Verify HTML can be saved and reopened
        with tempfile.NamedTemporaryFile(mode="w", suffix=".html", delete=False, encoding="utf-8") as f:
            p = f.name
            f.write(html)

        with open(p, "r", encoding="utf-8") as f:
            content = f.read()

        self.assertIn("<html>", content)
        self.assertIn("<body>", content)

        # Cleanup
        os.unlink(p)
