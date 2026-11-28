"""Phase 3 M3 tests: report generation and history loading off the GUI thread."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

import ui.main_window as mw
import ui.pages.history_page as hp
from core.diagnostics_engine import analyze
from core.store import Store
from tests.test_diagnostics_engine import snapshot
from tests.test_ui_smoke import UiFakeAdb


def pump(app, seconds: float, until=None) -> bool:
    """Spin the real event loop until `until()` is true or the budget runs out."""
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.02)
    app.processEvents()
    return bool(until()) if until is not None else True


class ReportBackgroundTests(unittest.TestCase):
    """M3: the report pipeline runs in the thread pool and returns through a signal."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.appdata = mock.patch.dict(os.environ, {"APPDATA": self.tmp.name})
        self.appdata.start()
        self.store = Store(Path(self.tmp.name) / "state")
        self.win = mw.MainWindow(UiFakeAdb(), self.store)
        snap = snapshot()
        self.win.diag_result = analyze(snap)
        self.win.diag_snapshot = snap
        self.win.diag_adapter = snap.adapter
        self.win.info = snap.info
        self.win._info_serial = "S"

    def tearDown(self):
        # close() only hides the window; destroy it while the process is healthy.
        from tests.qt_lifecycle import release_window
        win, self.win = self.win, None
        release_window(win, self.app)
        # MainWindow also builds an unparented ConnectivityPage (never added to its layout).
        release_window(getattr(win, "connect_page", None), self.app)
        self.appdata.stop()
        self.tmp.cleanup()

    @property
    def reports(self) -> Path:
        return Path(self.store.dir) / "reports"

    def test_report_is_built_on_a_worker_and_delivered_on_the_gui_thread(self):
        seen, delivered = {}, []
        real_build = mw.build_report
        real_generated = self.win.report_page.set_generated

        def slow_build(*args, **kwargs):
            seen["thread"] = threading.current_thread()
            time.sleep(0.2)
            return real_build(*args, **kwargs)

        def spy_generated(paths):
            delivered.append(threading.current_thread())
            return real_generated(paths)

        with mock.patch.object(mw, "build_report", slow_build), \
                mock.patch.object(self.win.report_page, "set_generated", spy_generated):
            self.assertTrue(self.win.request_report("txt"))
            self.assertTrue(self.win._report_busy)
            self.assertEqual(list(self.reports.glob("*.txt")), [],
                             "the export must not run on the GUI thread")
            self.assertIn("background", self.win.statusBar().currentMessage().lower())
            self.assertFalse(self.win.report_page._generate_buttons[0].isEnabled())
            self.assertTrue(pump(self.app, 10, lambda: not self.win._report_busy))

        self.assertIsNotNone(seen.get("thread"))
        self.assertIsNot(seen["thread"], threading.main_thread(),
                         "the report must be assembled/written on a worker thread")
        self.assertEqual(delivered, [threading.main_thread()],
                         "the result must reach the widgets on the GUI thread")
        files = list(self.reports.glob("*.txt"))
        self.assertEqual(len(files), 1)
        self.assertIn(str(files[0]), self.win.report_page.paths.text())
        self.assertIn("1 file", self.win.report_page.badge.full_text())
        self.assertTrue(all(b.isEnabled() for b in self.win.report_page._generate_buttons))

    def test_duplicate_requests_are_refused_while_one_is_running(self):
        calls = []
        real_build = mw.build_report

        def slow_build(*args, **kwargs):
            calls.append(1)
            time.sleep(0.25)
            return real_build(*args, **kwargs)

        with mock.patch.object(mw, "build_report", slow_build):
            self.assertTrue(self.win.request_report("txt"))
            self.assertFalse(self.win.request_report("all"),
                             "a second export must be refused, not queued")
            self.assertIn("already being generated", self.win.statusBar().currentMessage())
            self.assertTrue(pump(self.app, 10, lambda: not self.win._report_busy))

        self.assertEqual(len(calls), 1, "a duplicate click must not start a second writer")
        self.assertEqual(len(list(self.reports.glob("*.txt"))), 1)
        self.assertEqual(list(self.reports.glob("*.json")), [],
                         "the refused 'all' request must not have written anything")

    def test_failure_is_reported_and_controls_recover(self):
        with mock.patch.object(mw, "build_report", side_effect=RuntimeError("boom")):
            self.win.request_report("all")
            self.assertTrue(pump(self.app, 10, lambda: not self.win._report_busy))
        self.assertIn("Could not generate the report", self.win.statusBar().currentMessage())
        self.assertIn("boom", self.win.statusBar().currentMessage())
        self.assertIn("failed", self.win.report_page.badge.full_text())
        self.assertTrue(all(b.isEnabled() for b in self.win.report_page._generate_buttons))
        self.assertTrue(self.win.busy.isHidden(), "the busy indicator must be cleared")
        self.assertEqual(list(self.reports.glob("*")), [])

    def test_a_late_result_after_close_is_ignored(self):
        self.assertTrue(self.win.request_report("txt"))
        token = self.win._report_token
        before = self.win.report_page.paths.text()
        self.win.close()
        self.win._report_done(token, {"paths": [Path("ghost.txt")], "folder": Path("."),
                                      "fallback": False, "note": ""}, None)
        self.assertEqual(self.win.report_page.paths.text(), before)
        self.assertFalse(self.win._report_busy)
        pump(self.app, 3, lambda: False)          # let the orphaned worker finish cleanly

    def test_the_event_loop_keeps_running_while_a_report_is_built(self):
        real_build = mw.build_report

        def slow_build(*args, **kwargs):
            time.sleep(0.4)
            return real_build(*args, **kwargs)

        seen = []
        with mock.patch.object(mw, "build_report", slow_build):
            self.assertTrue(self.win.request_report("txt"))
            QTimer.singleShot(0, lambda: seen.append(self.win._report_busy))
            self.assertTrue(pump(self.app, 10, lambda: bool(seen) and not self.win._report_busy))
        self.assertEqual(seen, [True], "the GUI must keep processing events during the export")

    def test_background_output_keeps_the_existing_report_contract(self):
        self.assertTrue(self.win.request_report("all"))
        self.assertTrue(pump(self.app, 20, lambda: not self.win._report_busy))
        suffixes = sorted(p.suffix for p in self.reports.glob("diagnostic_*"))
        self.assertEqual(suffixes, [".html", ".json", ".txt"])
        payload = json.loads(next(self.reports.glob("*.json")).read_text(encoding="utf-8"))
        for key in ("device", "health", "findings", "recommendations", "executive_summary",
                    "device_profile", "capability_matrix", "correlations"):
            self.assertIn(key, payload)
        self.assertIn("</html>", next(self.reports.glob("*.html")).read_text(encoding="utf-8"))
        self.assertIn("FINDINGS", next(self.reports.glob("*.txt")).read_text(encoding="utf-8"))

    def test_the_synchronous_entry_point_still_writes_reports(self):
        self.win.generate_report("txt")
        self.assertEqual(len(list(self.reports.glob("*.txt"))), 1)
        self.assertIn("Report written (1 file(s))", self.win.statusBar().currentMessage())


class HistoryBackgroundTests(unittest.TestCase):
    """M3: history loading, trend series and recurring summaries run off the GUI thread."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "state")
        self.page = hp.HistoryPage(self.store)

    def tearDown(self):
        self.page.shutdown()
        self.page.deleteLater()
        self.app.processEvents()
        self.tmp.cleanup()

    def _write(self, index: int, serial: str = "S") -> None:
        at = (datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=index)).isoformat()
        folder = Path(self.store.dir) / "diagnostics" / serial
        folder.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema": 1, "serial": serial, "saved_at": at, "app_version": "test",
            "health": {"status": "GOOD", "score": 80 + index, "coverage": 80, "confidence": 70},
            "metrics": {"batt_temp": 30.0 + index, "ram_used_pct": 40},
            "result": {"timestamp": at, "findings": {}},
        }
        (folder / f"session_{index:06d}.json").write_text(json.dumps(payload), encoding="utf-8")

    def test_history_loads_off_the_gui_thread_newest_first(self):
        for i in range(3):
            self._write(i)
        self.page.set_serial("S")
        self.assertTrue(self.page._loading, "the load must be deferred, not done inline")
        self.assertEqual(self.page.table.rowCount(), 0)
        self.assertFalse(self.page.refresh_btn.isEnabled())

        self.assertTrue(pump(self.app, 10, lambda: not self.page._loading))
        self.assertEqual(len(self.page.sessions), 3)
        stamps = [s["saved_at"] for s in self.page.sessions]
        self.assertEqual(stamps, sorted(stamps, reverse=True), "newest session must be first")
        self.assertEqual(self.page.sessions[0]["health"]["score"], 82)
        self.assertEqual(self.page.table.rowCount(), 3)
        self.assertIn("3 sessions", self.page.serial_badge.full_text())
        self.assertTrue(self.page.refresh_btn.isEnabled())

    def test_empty_history_shows_the_empty_state(self):
        self.page.set_serial("S")
        self.assertTrue(pump(self.app, 10, lambda: not self.page._loading))
        self.assertEqual(self.page.sessions, [])
        self.assertTrue(self.page.empty.isVisibleTo(self.page))
        self.assertEqual(self.page.table.rowCount(), 0)

    def test_failure_is_reported_and_does_not_leave_the_page_busy(self):
        with mock.patch.object(hp.dh, "list_sessions", side_effect=OSError("disk gone")):
            self.page.set_serial("S")
            self.assertTrue(pump(self.app, 10, lambda: not self.page._loading))
        self.assertIn("Could not read the history", self.page.empty.text())
        self.assertIn("disk gone", self.page.empty.text())
        self.assertTrue(self.page.refresh_btn.isEnabled())

    def test_large_history_keeps_the_existing_limit_and_order(self):
        for i in range(120):
            self._write(i)
        self.page.set_serial("S")
        self.assertTrue(pump(self.app, 20, lambda: not self.page._loading))
        self.assertEqual(len(self.page.sessions), 50, "the 50-session limit must be unchanged")
        self.assertEqual(self.page.table.rowCount(), 50)
        newest = (datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=119)).isoformat()
        self.assertEqual(self.page.sessions[0]["saved_at"], newest)

    def test_a_result_for_a_previous_device_is_dropped(self):
        self._write(0)
        self.page.set_serial("S")
        stale_token = self.page._load_token
        payload = {"serial": "S", "sessions": [{"saved_at": "x", "health": {}, "result": {}}],
                   "trends": {}, "recurring": []}
        self.page.set_serial("T")                  # the newest request wins
        self.page._loaded(stale_token, "S", payload, None)
        self.assertEqual(self.page.sessions, [], "another device's sessions must never be shown")
        self.assertEqual(self.page.serial, "T")

    def test_shutdown_drops_a_pending_result(self):
        self._write(0)
        self.page.set_serial("S")
        token = self.page._load_token
        self.page.shutdown()
        self.page._loaded(token, "S", {"serial": "S", "trends": {}, "recurring": [],
                                       "sessions": [{"saved_at": "x"}]}, None)
        self.assertEqual(self.page.sessions, [])
        self.assertEqual(self.page.table.rowCount(), 0)

    def test_only_the_gui_thread_renders_loaded_history(self):
        self._write(0)
        self._write(1)
        threads = []
        real_fill = hp.fill_table

        def spy_fill(table, rows, colors=None):
            threads.append(threading.current_thread())
            return real_fill(table, rows, colors)

        with mock.patch.object(hp, "fill_table", spy_fill):
            self.page.set_serial("S")
            self.assertTrue(pump(self.app, 10, lambda: not self.page._loading))

        self.assertTrue(threads)
        self.assertTrue(all(t is threading.main_thread() for t in threads),
                        "widget updates must happen on the GUI thread only")
        data = self.page._load("S")                # worker payload is plain, serialisable data
        self.assertEqual(set(data), {"serial", "sessions", "trends", "recurring", "stats"})
        self.assertEqual(len(data["sessions"]), 2)
        json.dumps(data)                           # nothing Qt-specific may leak into it

    def test_reading_history_never_creates_a_device_folder(self):
        base = Path(self.store.dir)
        self.assertFalse((base / "diagnostics").exists())
        self.page.set_serial("S")
        self.assertTrue(pump(self.app, 10, lambda: not self.page._loading))
        self.assertEqual(self.page.sessions, [])
        self.assertFalse((base / "diagnostics").exists(),
                         "a background history read must not create directories")

    def test_a_late_worker_read_cannot_recreate_a_removed_data_folder(self):
        self._write(0)
        base = Path(self.store.dir)
        self.assertTrue((base / "diagnostics" / "S").exists())
        shutil.rmtree(base)                        # window closed, temp folder removed
        data = self.page._load("S")                # the late worker body still runs
        self.assertEqual(data["sessions"], [])
        self.assertFalse(base.exists(),
                         "a read that lands after teardown must not recreate the folder")

    def test_repeated_refreshes_do_not_stack_loads(self):
        self._write(0)
        self.page.set_serial("S")
        token = self.page._load_token
        self.page.reload()                         # already loading: must be ignored
        self.page.reload()
        self.assertEqual(self.page._load_token, token)
        self.assertTrue(pump(self.app, 10, lambda: not self.page._loading))
        self.assertEqual(len(self.page.sessions), 1)

    # ------------------------------------------------- comparison rendering
    def _write_findings(self, name: str, saved_at: str, findings: list) -> None:
        """A session whose findings are stored in DiagnosticFinding.to_dict() shape."""
        folder = Path(self.store.dir) / "diagnostics" / "S"
        folder.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema": 1, "serial": "S", "saved_at": saved_at, "app_version": "test",
            "health": {"status": "GOOD", "score": 80, "coverage": 80, "confidence": 70},
            "metrics": {"batt_temp": 30.0},
            "result": {"timestamp": saved_at, "findings": {"ME": findings}},
        }
        (folder / name).write_text(json.dumps(payload), encoding="utf-8")

    @staticmethod
    def _finding(condition: str, severity: str = "HIGH") -> dict:
        return {"category": "ME", "severity": severity, "status": "CONFIRMED",
                "confidence": "HIGH", "detected_condition": condition}

    def _load_and_select_newest(self) -> None:
        self.page.set_serial("S")
        self.assertTrue(pump(self.app, 10, lambda: not self.page._loading))
        self.page.table.selectRow(0)
        self.page._show_selected()                 # must not raise for dictionary rows

    def test_comparison_panel_renders_new_findings(self):
        self._write_findings("session_20260101_000000_000000.json",
                             "2026-01-01T00:00:00+00:00", [self._finding("RAM high")])
        self._write_findings("session_20260102_000000_000000.json",
                             "2026-01-02T00:00:00+00:00",
                             [self._finding("RAM high"),
                              self._finding("App Standby is disabled")])
        self._load_and_select_newest()
        text = self.page.new_findings.text()
        self.assertIn("New findings:", text)
        self.assertIn("App Standby is disabled", text)
        self.assertNotIn("RAM high", text.split("New findings:")[-1])

    def test_comparison_panel_renders_resolved_and_changed_findings(self):
        self._write_findings("session_20260101_000000_000000.json",
                             "2026-01-01T00:00:00+00:00",
                             [self._finding("Battery hot", "LOW"),
                              self._finding("Storage low", "HIGH")])
        self._write_findings("session_20260102_000000_000000.json",
                             "2026-01-02T00:00:00+00:00",
                             [self._finding("Battery hot", "HIGH"),
                              self._finding("Thermal zone hot")])
        self._load_and_select_newest()
        text = self.page.new_findings.text()
        self.assertIn("New findings: Thermal zone hot", text)
        self.assertIn("Resolved: Storage low", text)
        self.assertIn("Changed: Battery hot (LOW → HIGH)", text)

    def test_comparison_panel_tolerates_missing_finding_fields(self):
        self._write_findings("session_20260101_000000_000000.json",
                             "2026-01-01T00:00:00+00:00", [])
        self._write_findings("session_20260102_000000_000000.json",
                             "2026-01-02T00:00:00+00:00",
                             [{"category": "ME"},
                              {"category": "ME", "detected_condition": None,
                               "severity": None}])
        self._load_and_select_newest()        # must not raise
        self.assertNotIn("None", self.page.new_findings.text())

    def test_comparison_panel_renders_without_a_previous_session(self):
        self._write_findings("session_20260101_000000_000000.json",
                             "2026-01-01T00:00:00+00:00", [self._finding("RAM high")])
        self._load_and_select_newest()
        self.assertIn("oldest saved session", self.page.compare.text())
        self.assertEqual(self.page.new_findings.text(), "")


class HistoryReportingTests(unittest.TestCase):
    """M5: records that cannot be shown are reported, and stale rows never pose as current."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "state")
        self.page = hp.HistoryPage(self.store)
        self.folder = Path(self.store.dir) / "diagnostics" / "S"
        self.folder.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.page.shutdown()
        self.page.deleteLater()
        self.app.processEvents()
        self.tmp.cleanup()

    def _write(self, name: str, payload: dict) -> None:
        (self.folder / name).write_text(json.dumps(payload), encoding="utf-8")

    def _session(self, at: str, score: int = 80) -> dict:
        return {"schema": 1, "serial": "S", "saved_at": at, "app_version": "test",
                "health": {"status": "GOOD", "score": score, "coverage": 80,
                           "confidence": 70},
                "metrics": {"batt_temp": 30.0}, "result": {"timestamp": at, "findings": {}}}

    def _load(self) -> None:
        self.page.set_serial("S")
        self.assertTrue(pump(self.app, 10, lambda: not self.page._loading))

    def test_unreadable_sessions_are_reported_instead_of_silently_dropped(self):
        self._write("session_20260101_000000_000000.json",
                    self._session("2026-01-01T00:00:00+00:00"))
        (self.folder / "session_zzz_broken.json").write_text("{not json", encoding="utf-8")
        self._load()
        self.assertEqual(len(self.page.sessions), 1)
        self.assertEqual(self.page.table.rowCount(), 1)
        self.assertIn("1 stored session file(s) could not be read", self.page.notice.text())

    def test_a_history_with_no_readable_session_still_explains_why(self):
        (self.folder / "session_zzz_broken.json").write_text("{not json", encoding="utf-8")
        self._load()
        self.assertEqual(self.page.sessions, [])
        self.assertIn("1 stored session file(s) could not be read", self.page.notice.text(),
                      "the explanation must survive the empty-state reset")

    def test_a_read_failure_clears_rows_that_are_no_longer_current(self):
        for day in (1, 2):
            self._write(f"session_2026010{day}_000000_000000.json",
                        self._session(f"2026-01-0{day}T00:00:00+00:00"))
        self._load()
        self.assertEqual(self.page.table.rowCount(), 2)
        with mock.patch.object(hp.dh, "list_sessions", side_effect=OSError("disk gone")):
            self.page.reload()
            self.assertTrue(pump(self.app, 10, lambda: not self.page._loading))
        self.assertEqual(self.page.sessions, [], "stale sessions must not survive a failed read")
        self.assertEqual(self.page.table.rowCount(), 0)
        self.assertFalse(self.page.table.isVisibleTo(self.page))
        self.assertIn("Could not read the history", self.page.empty.text())

    def test_a_legacy_record_shows_its_real_saved_time_not_unknown(self):
        self._write("session_20260301_120000_000000.json",
                    {"serial": "S", "result": {"findings": {}}})
        self._load()
        self.assertEqual(self.page.table.rowCount(), 1)
        shown = self.page.table.item(0, 0).text()
        self.assertNotEqual(shown, "unknown", "a record ordered by its name stamp has a time")
        self.assertIn("2026-03-01", shown)


if __name__ == "__main__":
    unittest.main()
