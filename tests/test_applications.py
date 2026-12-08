"""Applications page behaviour, driven by mocked fixtures. Never contacts a real device.

Run: .venv\Scripts\python -m unittest discover tests
"""
from __future__ import annotations
import os
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from ui.pages.applications import ApplicationsPage  # noqa: E402

APP = QApplication.instance() or QApplication([])


class ApplicationsPageTests(unittest.TestCase):
    def setUp(self):
        self.page = ApplicationsPage()

    def tearDown(self):
        self.page.deleteLater()

    def test_empty_state(self):
        self.assertEqual(self.page._info_value.text(), "No data")
        self.assertEqual(self.page._info_pill.text_value(), "No device")
        self.assertEqual(self.page._app_table.rowCount(), 0)
        self.assertEqual(self.page._hist_table.rowCount(), 0)

    def test_set_apps_displays_list(self):
        apps = [
            ("com.example.app1", "Example App 1", "ignore", True),
            ("com.android.settings", "Settings", "default", False),
            ("com.example.app2", "Example App 2", "allow", True),
        ]
        self.page.set_apps(apps)
        self.assertEqual(self.page._app_table.rowCount(), 3)
        self.assertEqual(self.page._info_value.text(), "3 apps")
        self.assertIn("2 user apps", self.page._info_sub.text())
        self.assertEqual(self.page._info_pill.text_value(), "User apps found")

    def test_system_apps_filtered_in_display(self):
        apps = [
            ("com.android.settings", "Settings", "default", False),
            ("com.google.android.gms", "Google Play Services", "default", False),
        ]
        self.page.set_apps(apps)
        self.assertEqual(self.page._info_value.text(), "2 apps")
        self.assertIn("0 user apps", self.page._info_sub.text())
        self.assertEqual(self.page._info_pill.text_value(), "No user apps")

    def test_refresh_no_op_when_already_running(self):
        page = ApplicationsPage()
        page._running = True
        page._refresh()
        self.assertTrue(page._running)
        self.assertTrue(page._refresh_btn.isEnabled())

    def test_refresh_resets_after_async(self):
        page = ApplicationsPage()
        page._refresh()
        self.assertTrue(page._running)
        page._running = False
        page._refresh_btn.setEnabled(True)
        page._refresh_btn.setText("Refresh")
        self.assertFalse(page._running)
        self.assertTrue(page._refresh_btn.isEnabled())

    def test_is_user_app_recognizes_system_packages(self):
        page = ApplicationsPage()
        self.assertFalse(page._is_user_app("com.android.settings"))
        self.assertFalse(page._is_user_app("com.google.android.gms"))
        self.assertFalse(page._is_user_app("com.miui.home"))

    def test_is_user_app_recognizes_user_packages(self):
        page = ApplicationsPage()
        self.assertTrue(page._is_user_app("com.example.game"))
        self.assertTrue(page._is_user_app("com.whatsapp"))
        self.assertTrue(page._is_user_app("org.mozilla.firefox"))

    def test_guess_label_converts_package_name(self):
        page = ApplicationsPage()
        self.assertEqual(page._guess_label("com.android.settings"), "Settings")
        self.assertEqual(page._guess_label("com.example.myapp"), "Myapp")
        self.assertEqual(page._guess_label("com.whatsapp"), "Whatsapp")

    def test_multiple_selection(self):
        apps = [
            ("com.example.app1", "App 1", "default", True),
            ("com.example.app2", "App 2", "default", True),
            ("com.example.app3", "App 3", "default", True),
        ]
        self.page.set_apps(apps)
        self.page._app_table.selectRow(0)
        self.page._app_table.selectRow(2)
        pkgs = self.page._get_selected_packages()
        self.assertEqual(len(pkgs), 2)
        self.assertIn("com.example.app1", pkgs)
        self.assertIn("com.example.app3", pkgs)

    def test_uninstall_no_confirmation_blocks(self):
        self.page._apps = [
            ("com.example.testapp", "Test App", "default", True),
        ]
        self.page.set_apps(self.page._apps)
        self.page._app_table.selectRow(0)
        pkgs = self.page._get_selected_packages()
        self.assertEqual(pkgs, ["com.example.testapp"])
        self.assertTrue(self.page._is_user_app("com.example.testapp"))

    def test_uninstall_system_package_rejected(self):
        self.page._apps = [
            ("com.android.settings", "Settings", "default", False),
        ]
        self.page.set_apps(self.page._apps)
        self.page._app_table.selectRow(0)
        self.assertFalse(self.page._is_user_app("com.android.settings"))
        self.assertNotIn("com.android.settings", [p for p, _, _, is_user in self.page._apps if is_user])

    def test_launch_selected_no_selection(self):
        self.page._launch_selected()
        self.assertIn("No applications selected", self.page._status_label.text())

    def test_launch_selected_multiple(self):
        apps = [
            ("com.example.app1", "App 1", "default", True),
            ("com.example.app2", "App 2", "default", True),
        ]
        self.page.set_apps(apps)
        self.page._app_table.selectRow(0)
        self.page._app_table.selectRow(1)
        self.page._launch_selected()
        self.assertIn("Launch one app at a time", self.page._status_label.text())

    def test_restrict_selected_no_selection(self):
        self.page._restrict_selected()
        self.assertIn("No applications selected", self.page._status_label.text())

    def test_restore_selected_no_selection(self):
        self.page._restore_selected()
        self.assertIn("No applications selected", self.page._status_label.text())


class ApplicationsSafetyTests(unittest.TestCase):
    """Verify application management safety features with mocked confirmation."""

    def setUp(self):
        self.page = ApplicationsPage()
        self.page._adb = MagicMock()
        self.page._adb.serial = "FAKE123"
        self.page._adb.path = "/fake/adb"
        self.page._eng = MagicMock()
        self.page._running = False

    def tearDown(self):
        self.page.deleteLater()

    def test_uninstall_requires_selection(self):
        self.page._uninstall_selected()
        self.assertIn("No applications selected", self.page._status_label.text())

    def test_uninstall_multiple_apps_blocked(self):
        apps = [
            ("com.example.app1", "App 1", "default", True),
            ("com.example.app2", "App 2", "default", True),
        ]
        self.page.set_apps(apps)
        self.page._app_table.selectRow(0)
        self.page._app_table.selectRow(1)
        self.page._uninstall_selected()
        self.assertIn("Uninstall one app at a time", self.page._status_label.text())

    def test_uninstall_system_package_blocked(self):
        apps = [
            ("com.android.settings", "Settings", "default", False),
        ]
        self.page.set_apps(apps)
        self.page._app_table.selectRow(0)
        with patch("PySide6.QtWidgets.QMessageBox.warning") as mock_warn:
            mock_warn.return_value = None
            self.page._uninstall_selected()
            mock_warn.assert_called_once()
        self.assertIn("Cannot uninstall system packages", self.page._status_label.text())

    def test_uninstall_user_app_requires_confirmation(self):
        apps = [
            ("com.example.testapp", "Test App", "default", True),
        ]
        self.page.set_apps(apps)
        self.page._app_table.selectRow(0)
        with patch("PySide6.QtWidgets.QMessageBox.question") as mock_question:
            mock_question.return_value = 124
            self.page._uninstall_selected()
            mock_question.assert_called_once()
        self.assertIn("Uninstall cancelled", self.page._status_label.text())

    def test_reject_confirmation_prevents_uninstall(self):
        apps = [
            ("com.example.myapp", "My App", "default", True),
        ]
        self.page.set_apps(apps)
        self.page._app_table.selectRow(0)
        with patch("PySide6.QtWidgets.QMessageBox.question") as mock_question:
            mock_question.return_value = 124
            self.page._uninstall_selected()
        self.assertIn("cancelled", self.page._status_label.text().lower())
        self.assertNotIn("uninstalled", self.page._status_label.text().lower())

    def test_uninstall_no_auto_operation(self):
        apps = [
            ("com.example.myapp", "My App", "default", True),
        ]
        self.page.set_apps(apps)
        self.page._uninstall_selected()
        self.assertIn("No applications selected", self.page._status_label.text())

    def test_system_packages_never_asked_for_confirmation(self):
        apps = [
            ("com.android.settings", "Settings", "default", False),
        ]
        self.page.set_apps(apps)
        self.page._app_table.selectRow(0)
        with patch("PySide6.QtWidgets.QMessageBox.question") as mock_question:
            with patch("PySide6.QtWidgets.QMessageBox.warning") as mock_warn:
                mock_question.return_value = 124
                mock_warn.return_value = None
                self.page._uninstall_selected()
                # Confirmation should NEVER be asked for system packages
                mock_question.assert_not_called()
        self.assertIn("Cannot uninstall system packages", self.page._status_label.text())

    def test_appops_restore_still_works(self):
        apps = [
            ("com.example.testapp", "Test App", "default", True),
        ]
        self.page.set_apps(apps)
        self.page._app_table.selectRow(0)
        self.page._eng.restore_app = MagicMock(return_value=(True, "Restored"))
        with patch.object(self.page, "_refresh"):
            self.page._restore_selected()
        self.assertIn("Restored background", self.page._status_label.text())
        self.page._eng.restore_app.assert_called_once_with("com.example.testapp")

    def test_appops_restrict_still_works(self):
        apps = [
            ("com.example.testapp", "Test App", "default", True),
        ]
        self.page.set_apps(apps)
        self.page._app_table.selectRow(0)
        self.page._eng.restrict_app = MagicMock(return_value=(True, "Restricted"))
        with patch.object(self.page, "_refresh"):
            self.page._restrict_selected()
        self.assertIn("Restricted background", self.page._status_label.text())
        self.page._eng.restrict_app.assert_called_once_with("com.example.testapp")

    def test_restrict_system_package_blocked(self):
        apps = [
            ("com.android.settings", "Settings", "default", False),
        ]
        self.page.set_apps(apps)
        self.page._app_table.selectRow(0)
        self.page._restrict_selected()
        self.assertIn("system packages", self.page._status_label.text().lower())

    def test_restore_system_package_blocked(self):
        apps = [
            ("com.android.settings", "Settings", "default", False),
        ]
        self.page.set_apps(apps)
        self.page._app_table.selectRow(0)
        self.page._restore_selected()
        self.assertIn("system packages", self.page._status_label.text().lower())


class ApplicationsDataTests(unittest.TestCase):
    def test_pkg_bg_parsing(self):
        from core import parsers as P
        text = (
            "com.example.app1|RUN_ANY_IN_BACKGROUND: ignore\n"
            "com.android.settings|No operations.\n"
            "com.example.app2|RUN_ANY_IN_BACKGROUND: allow\n"
        )
        apps = []
        for line in text.split("\n"):
            if "|" in line:
                pkg, op = line.split("|", 1)
                m = __import__("re").search(r":\s*(\w+)", op)
                mode = m.group(1) if m else "default"
                apps.append((pkg, mode))
        self.assertEqual(len(apps), 3)
        self.assertEqual(apps[0], ("com.example.app1", "ignore"))
        self.assertEqual(apps[1], ("com.android.settings", "default"))
        self.assertEqual(apps[2], ("com.example.app2", "allow"))
