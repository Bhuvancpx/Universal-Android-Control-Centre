"""Report storage tests: default folder, custom choice, persistence, validation and collisions.

The filesystem is real (temporary directories) so the paths, creation and write probes are
exercised; dialogs are mocked so nothing blocks.
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core import report_storage as rs
from core.report import build_report, write_report
from core.diagnostics_engine import analyze
from core.store import Store
from tests.test_diagnostics_engine import snapshot


_QT_APP = None


def qapp():
    """Return the one QApplication for this process, keeping a strong reference to it.

    Qt allows a single instance per process; creating a second one, or letting the only one be
    garbage collected between tests, aborts the interpreter. Reusing the cached instance keeps
    these tests isolated from whatever created it earlier.
    """
    global _QT_APP
    from PySide6.QtWidgets import QApplication
    _QT_APP = QApplication.instance() or _QT_APP or QApplication([])
    return _QT_APP


class StorageTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name) / "data"
        self.store = Store(self.base)

    def tearDown(self):
        self.tmp.cleanup()


class DefaultAndPersistenceTests(StorageTestCase):
    def test_default_folder_lives_in_the_application_data_folder(self):
        default = rs.default_dir(self.store)
        self.assertEqual(default, Path(self.store.dir) / "reports")
        self.assertTrue(default.is_dir())
        self.assertEqual(rs.configured_dir(self.store), default)
        state, message = rs.inspect(default)
        self.assertEqual(state, rs.STATE_OK, message)

    def test_custom_folder_is_used_and_survives_a_restart(self):
        chosen = Path(self.tmp.name) / "My Reports"
        chosen.mkdir()
        rs.remember(self.store, chosen)
        self.assertEqual(rs.configured_dir(self.store), chosen)
        # A fresh Store instance is what the app does on the next start.
        reopened = Store(self.base)
        self.assertEqual(rs.configured_dir(reopened), chosen)
        self.assertEqual(reopened.cfg[rs.CFG_KEY], str(chosen))

    def test_unrelated_settings_are_preserved(self):
        self.store.cfg["adb_path"] = r"C:\platform-tools\adb.exe"
        self.store.save_cfg()
        chosen = Path(self.tmp.name) / "reports2"
        rs.remember(self.store, chosen)
        reopened = Store(self.base)
        self.assertEqual(reopened.cfg["adb_path"], r"C:\platform-tools\adb.exe")
        self.assertEqual(rs.configured_dir(reopened), chosen)

    def test_reset_removes_only_our_key(self):
        self.store.cfg["adb_path"] = "adb"
        chosen = Path(self.tmp.name) / "reports3"
        chosen.mkdir()
        rs.remember(self.store, chosen)
        default = rs.forget(self.store)
        self.assertEqual(default, rs.default_dir(self.store))
        self.assertNotIn(rs.CFG_KEY, self.store.cfg)
        self.assertEqual(self.store.cfg["adb_path"], "adb")
        self.assertEqual(rs.configured_dir(Store(self.base)), default)

    def test_blank_value_falls_back_to_the_default(self):
        self.store.cfg[rs.CFG_KEY] = "   "
        self.store.save_cfg()
        self.assertEqual(rs.configured_dir(self.store), rs.default_dir(self.store))


class ValidationTests(StorageTestCase):
    def test_empty_and_quoted_paths(self):
        self.assertIsNone(rs.normalize(""))
        self.assertIsNone(rs.normalize("   "))
        # Same literal on both sides, so Windows-shaped text is covered on every platform.
        windows = r"C:\Users\me\My Reports"
        self.assertEqual(rs.normalize(f'  "{windows}"  '), Path(windows))
        self.assertEqual(rs.normalize(f"  '{windows}'  "), Path(windows))
        self.assertEqual(rs.normalize(windows + "\\"), Path(windows))
        self.assertEqual(rs.inspect("")[0], rs.STATE_INVALID)
        self.assertIsNone(rs.prepare("", create=True)[0])

    def test_windows_style_paths_are_kept_whole(self):
        raw = r"C:\Users\me\Desktop\UACC reports"
        self.assertEqual(str(rs.normalize(raw)), raw)
        self.assertEqual(rs.normalize(raw), Path(raw))
        state, message = rs.inspect(raw)
        self.assertEqual(state, rs.STATE_MISSING, message)
        self.assertIn(str(Path(raw)), message)

    def test_missing_folder_is_reported_and_only_created_on_request(self):
        target = Path(self.tmp.name) / "not-yet" / "reports"
        state, message = rs.inspect(target)
        self.assertEqual(state, rs.STATE_MISSING)
        self.assertIn("does not exist", message)
        folder, state, _ = rs.prepare(target, create=False)
        self.assertIsNone(folder)
        self.assertEqual(state, rs.STATE_MISSING)
        self.assertFalse(target.exists())
        folder, state, message = rs.prepare(target, create=True)
        self.assertEqual(state, rs.STATE_OK, message)
        self.assertEqual(folder, target)
        self.assertTrue(target.is_dir())

    def test_file_path_is_rejected(self):
        target = Path(self.tmp.name) / "report.txt"
        target.write_text("x", encoding="utf-8")
        state, message = rs.inspect(target)
        self.assertEqual(state, rs.STATE_FILE)
        self.assertIn("file", message)
        self.assertIsNone(rs.prepare(target, create=True)[0])

    def test_permission_failure_is_reported_not_raised(self):
        target = Path(self.tmp.name) / "readonly"
        target.mkdir()
        with mock.patch.object(rs, "_writable", return_value=False):
            state, message = rs.inspect(target)
            folder, state2, message2 = rs.prepare(target, create=True)
        self.assertEqual(state, rs.STATE_DENIED)
        self.assertIn("denied", message)
        self.assertIsNone(folder)
        self.assertEqual(state2, rs.STATE_DENIED)
        self.assertIn("denied", message2)

    def test_directory_creation_failures_are_reported(self):
        target = Path(self.tmp.name) / "blocked"
        with mock.patch.object(rs, "_make_folder", side_effect=PermissionError):
            folder, state, message = rs.prepare(target, create=True)
        self.assertIsNone(folder)
        self.assertEqual(state, rs.STATE_DENIED)
        self.assertIn("denied permission", message)
        with mock.patch.object(rs, "_make_folder", side_effect=OSError("disk gone")):
            folder, state, message = rs.prepare(target, create=True)
        self.assertIsNone(folder)
        self.assertEqual(state, rs.STATE_INVALID)
        self.assertIn("disk gone", message)

    def test_unavailable_drive_is_reported(self):
        with mock.patch.object(rs, "_drive_missing", return_value=True):
            state, message = rs.inspect(r"Z:\reports")
            folder, state2, _ = rs.prepare(r"Z:\reports", create=True)
        self.assertEqual(state, rs.STATE_DRIVE)
        self.assertIn("not available", message)
        self.assertIsNone(folder)
        self.assertEqual(state2, rs.STATE_DRIVE)

    def test_resolve_for_write_falls_back_loudly(self):
        primary = Path(self.tmp.name) / "gone"
        rs.remember(self.store, primary)
        with mock.patch.object(rs, "_writable", side_effect=lambda folder: Path(folder) != primary):
            folder, fallback, note = rs.resolve_for_write(self.store)
        self.assertTrue(fallback)
        self.assertEqual(folder, rs.default_dir(self.store))
        self.assertIn("default folder", note)
        self.assertIn("saved to the default folder", note)

    def test_resolve_for_write_raises_when_nothing_is_writable(self):
        rs.remember(self.store, Path(self.tmp.name) / "gone2")
        with mock.patch.object(rs, "_writable", return_value=False):
            with self.assertRaises(rs.ReportStorageError):
                rs.resolve_for_write(self.store)


class CollisionTests(StorageTestCase):
    def test_unique_path_never_reuses_a_name(self):
        folder = Path(self.tmp.name) / "out"
        folder.mkdir()
        first = rs.unique_path(folder, "diagnostic.txt")
        self.assertEqual(first.name, "diagnostic.txt")
        first.write_text("one", encoding="utf-8")
        second = rs.unique_path(folder, "diagnostic.txt")
        self.assertEqual(second.name, "diagnostic_1.txt")
        second.write_text("two", encoding="utf-8")
        third = rs.unique_path(folder, "diagnostic.txt")
        self.assertEqual(third.name, "diagnostic_2.txt")
        self.assertEqual(first.read_text(encoding="utf-8"), "one")

    def test_two_reports_in_the_same_second_do_not_overwrite_each_other(self):
        snap = snapshot()
        report = build_report(snap.info, analyze(snap), snap.live, [], snap.adapter, snap.caps)
        folder = Path(self.tmp.name) / "same-second"
        with mock.patch("core.report.stamp", return_value="20260101_120000"):
            first = write_report(folder, report, "txt")
            first.write_text("original", encoding="utf-8")
            second = write_report(folder, report, "txt")
        self.assertEqual(first.name, "diagnostic_20260101_120000_S.txt")
        self.assertEqual(second.name, "diagnostic_20260101_120000_S_1.txt")
        self.assertEqual(first.read_text(encoding="utf-8"), "original")
        self.assertTrue(second.stat().st_size > 500)


class SettingsPageTests(StorageTestCase):
    def setUp(self):
        super().setUp()
        from core.adb import Adb
        from ui.pages.settings_page import SettingsPage
        self.app = qapp()
        self.adb = Adb("fake-adb")
        self.adb.path = None          # no adb subprocess during these settings tests
        self.adb.serial = None
        self.page = SettingsPage(self.adb, self.store)

    def tearDown(self):
        # close()+deleteLater() did not destroy the page: processEvents() does not
        # deliver DeferredDelete.  Release it before the temp folder goes.
        from tests.qt_lifecycle import release_window
        page, self.page = self.page, None
        release_window(page, self.app)
        super().tearDown()

    def test_section_starts_on_the_default_folder(self):
        self.assertEqual(Path(self.page.report_path.text()), rs.default_dir(self.store))
        self.page.on_shown()
        self.assertEqual(self.page.report_badge.full_text(), "folder ready")

    def test_browse_accepts_an_existing_folder(self):
        chosen = Path(self.tmp.name) / "picked"
        chosen.mkdir()
        from PySide6.QtWidgets import QMessageBox
        with mock.patch("ui.pages.settings_page.QFileDialog.getExistingDirectory",
                        return_value=str(chosen)), \
             mock.patch("ui.pages.settings_page.QMessageBox.question",
                        return_value=QMessageBox.StandardButton.Yes):
            self.page.browse_report_dir()
        self.assertEqual(rs.configured_dir(self.store), chosen)
        self.assertEqual(Path(self.page.report_path.text()), chosen)
        self.assertEqual(self.page.report_badge.full_text(), "folder ready")
        self.assertIn("Saved", self.page.report_note.text())

    def test_browse_creates_a_missing_folder_after_confirmation(self):
        chosen = Path(self.tmp.name) / "brand" / "new"
        from PySide6.QtWidgets import QMessageBox
        with mock.patch("ui.pages.settings_page.QFileDialog.getExistingDirectory",
                        return_value=str(chosen)), \
             mock.patch("ui.pages.settings_page.QMessageBox.question",
                        return_value=QMessageBox.StandardButton.Yes):
            self.page.browse_report_dir()
        self.assertTrue(chosen.is_dir())
        self.assertEqual(rs.configured_dir(self.store), chosen)

    def test_declining_creation_keeps_the_previous_folder(self):
        before = rs.configured_dir(self.store)
        chosen = Path(self.tmp.name) / "declined"
        from PySide6.QtWidgets import QMessageBox
        with mock.patch("ui.pages.settings_page.QFileDialog.getExistingDirectory",
                        return_value=str(chosen)), \
             mock.patch("ui.pages.settings_page.QMessageBox.question",
                        return_value=QMessageBox.StandardButton.No):
            self.page.browse_report_dir()
        self.assertFalse(chosen.exists())
        self.assertEqual(rs.configured_dir(self.store), before)
        self.assertEqual(self.page.report_badge.full_text(), "check folder")

    def test_invalid_manual_path_is_rejected_without_saving(self):
        bogus = Path(self.tmp.name) / "a-file.txt"
        bogus.write_text("x", encoding="utf-8")
        self.page.report_path.setText(str(bogus))
        self.page.save_report_dir()
        self.assertNotIn(rs.CFG_KEY, self.store.cfg)
        self.assertEqual(self.page.report_badge.full_text(), "folder unavailable")
        self.assertIn("not a folder", self.page.report_note.text())

    def test_permission_denied_does_not_overwrite_the_setting(self):
        chosen = Path(self.tmp.name) / "denied"
        chosen.mkdir()
        self.page.report_path.setText(str(chosen))
        with mock.patch.object(rs, "_writable", return_value=False):
            self.page.save_report_dir()
        self.assertNotIn(rs.CFG_KEY, self.store.cfg)
        self.assertEqual(self.page.report_badge.full_text(), "folder unavailable")
        self.assertIn("denied", self.page.report_note.text())

    def test_reset_button_restores_the_default(self):
        chosen = Path(self.tmp.name) / "custom"
        chosen.mkdir()
        rs.remember(self.store, chosen)
        self.page.report_path.setText(str(chosen))
        self.page.reset_report_dir()
        self.assertEqual(Path(self.page.report_path.text()), rs.default_dir(self.store))
        self.assertNotIn(rs.CFG_KEY, self.store.cfg)
        self.assertIn("Reset", self.page.report_note.text())
        self.assertEqual(self.page.report_badge.full_text(), "folder ready")

    def test_unopenable_folder_is_reported_not_raised(self):
        chosen = Path(self.tmp.name) / "open-fail"
        chosen.mkdir()
        rs.remember(self.store, chosen)
        with mock.patch("ui.pages.settings_page.SettingsPage._open_path", return_value=False):
            self.page.open_report_folder()
        self.assertEqual(self.page.report_badge.full_text(), "folder unavailable")

    def test_changing_the_folder_emits_a_notification(self):
        received = []
        self.page.report_dir_changed.connect(received.append)
        chosen = Path(self.tmp.name) / "notify"
        chosen.mkdir()
        self.page.report_path.setText(str(chosen))
        self.page.save_report_dir()
        self.assertEqual(received, [str(chosen)])


class GenerationDestinationTests(unittest.TestCase):
    """Reports, including the end-to-end UI path, land in the configured folder."""

    def setUp(self):
        self.app = qapp()
        self.tmp = tempfile.TemporaryDirectory()
        self.appdata = mock.patch.dict(os.environ, {"APPDATA": self.tmp.name})
        self.appdata.start()
        from tests.test_ui_smoke import UiFakeAdb
        from ui.main_window import MainWindow
        self.adb = UiFakeAdb()
        self.store = Store(Path(self.tmp.name) / "state")
        self.win = MainWindow(self.adb, self.store)

    def tearDown(self):
        # deleteLater() only queues destruction for an event loop, and
        # processEvents() does not deliver DeferredDelete, so the window used to
        # survive the whole run; destroy it here instead.
        from tests.qt_lifecycle import release_window
        win, self.win = self.win, None
        release_window(win, self.app)
        # MainWindow also builds an unparented ConnectivityPage (never added to its layout).
        release_window(getattr(win, "connect_page", None), self.app)
        self.appdata.stop()
        self.tmp.cleanup()

    def _prepare_result(self):
        snap = snapshot()
        self.win.diag_result = analyze(snap)
        self.win.diag_snapshot = snap
        self.win.diag_adapter = snap.adapter
        self.win.info = snap.info
        self.win._info_serial = "S"

    def test_generated_reports_use_the_configured_folder(self):
        chosen = Path(self.tmp.name) / "custom-reports"
        chosen.mkdir()
        rs.remember(self.store, chosen)
        self._prepare_result()
        self.win.generate_report("all")
        names = sorted(p.name for p in chosen.iterdir())
        self.assertEqual(len(names), 3, names)
        self.assertTrue(all(n.startswith("diagnostic_") and "_S." in n for n in names), names)
        self.assertEqual(list((rs.default_dir(self.store)).iterdir()), [])
        self.assertIn(str(chosen), self.win.statusBar().currentMessage())
        self.assertEqual(self.win.report_page.list.count(), 3)
        self.assertIn(str(chosen), self.win.report_page.destination.text())

    def test_repeated_exports_keep_both_files(self):
        chosen = Path(self.tmp.name) / "repeat"
        chosen.mkdir()
        rs.remember(self.store, chosen)
        self._prepare_result()
        self.win.generate_report("txt")
        first = next(chosen.glob("*.txt"))
        first.write_text("keep me", encoding="utf-8")
        self.win.generate_report("txt")
        files = sorted(chosen.glob("*.txt"))
        self.assertEqual(len(files), 2, files)
        self.assertIn("keep me", [f.read_text(encoding="utf-8") for f in files])

    def test_csv_export_uses_the_configured_folder_and_unique_name(self):
        chosen = Path(self.tmp.name) / "csv"
        chosen.mkdir()
        rs.remember(self.store, chosen)
        sample, _ = __import__("core.parsers", fromlist=["parse_live"]).parse_live(
            __import__("tests.test_core", fromlist=["LIVE_SAMPLE"]).LIVE_SAMPLE, None)
        self.win.rec.start("session")
        self.win.rec.add(sample)
        self.win.export_recording()
        first = next(chosen.glob("*.csv"))
        self.assertTrue(first.read_text(encoding="utf-8").strip())
        first.write_text("existing", encoding="utf-8")
        self.win.rec.start("session")
        self.win.rec.add(sample)
        self.win.export_recording()
        self.assertEqual(len(list(chosen.glob("*.csv"))), 2)
        self.assertEqual(first.read_text(encoding="utf-8"), "existing")

    def test_unavailable_folder_falls_back_and_says_so(self):
        chosen = Path(self.tmp.name) / "read-only"
        chosen.mkdir()
        rs.remember(self.store, chosen)
        self._prepare_result()
        real_writable = rs._writable
        with mock.patch.object(rs, "_writable",
                               side_effect=lambda folder: Path(folder) != chosen and real_writable(Path(folder))):
            self.win.generate_report("txt")
        self.assertEqual(list(chosen.iterdir()), [])
        self.assertEqual(len(list(rs.default_dir(self.store).glob("*.txt"))), 1)
        message = self.win.statusBar().currentMessage()
        self.assertIn("default folder", message)
        self.assertIn(str(rs.default_dir(self.store)), message)

    def test_report_page_lists_the_default_folder_when_none_is_configured(self):
        self.win.report_page.refresh_list()
        self.assertIn(str(rs.default_dir(self.store)), self.win.report_page.destination.text())


if __name__ == "__main__":
    unittest.main()
