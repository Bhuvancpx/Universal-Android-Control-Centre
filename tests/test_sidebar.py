"""Sidebar regressions: exactly one Settings row, active styling, shortcuts.

Driven offscreen; never contacts a real device.
Run: .venv\\Scripts\\python -m unittest discover tests
"""
from __future__ import annotations
import os
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from ui.components.sidebar import NavItem, Sidebar  # noqa: E402
from ui.main_window import NAV_GROUPS  # noqa: E402

APP = QApplication.instance() or QApplication([])


class SidebarSettingsRowTests(unittest.TestCase):
    def setUp(self):
        self.side = Sidebar(NAV_GROUPS)

    def tearDown(self):
        self.side.deleteLater()

    def test_exactly_one_settings_row(self):
        settings_rows = [i for i in self.side.order if i.key == "settings"]
        self.assertEqual(len(settings_rows), 1)
        self.assertIs(self.side.items["settings"], settings_rows[0])
        self.assertIsInstance(settings_rows[0], NavItem)

    def test_settings_row_lives_in_the_management_group(self):
        keys = [i.key for i in self.side.order]
        self.assertLess(keys.index("applications"), keys.index("settings"))
        self.assertLess(keys.index("settings"), keys.index("reports"))
        # It is part of the scrolling nav area, not a pinned footer row.
        parent = self.side.items["settings"].parentWidget()
        inner = self.side._nav_area.widget()
        self.assertIn(self.side.items["settings"], inner.findChildren(NavItem))
        self.assertIsNotNone(parent)

    def test_clicking_settings_emits_navigate(self):
        seen = []
        self.side.navigate.connect(seen.append)
        self.side.items["settings"].handle()
        self.assertEqual(seen, ["settings"])

    def test_active_styling_follows_the_single_row(self):
        self.side.set_active("settings")
        self.assertTrue(self.side.items["settings"].active)
        self.assertEqual([i.key for i in self.side.order if i.active], ["settings"])
        self.side.set_active("dashboard")
        self.assertFalse(self.side.items["settings"].active)
        self.assertTrue(self.side.items["dashboard"].active)

    def test_every_enabled_row_is_keyboard_navigable(self):
        self.side.show()
        APP.processEvents()
        item = self.side.items["dashboard"]
        self.side.focus_step(item, 1)
        APP.processEvents()
        focused = APP.focusWidget()
        self.assertIsInstance(focused, NavItem)
        self.assertTrue(focused.enabled)
        # Stepping past the last enabled row is a no-op, not an error.
        self.side.focus_step(self.side.order[-1], 1)

    def test_enter_activates_the_row(self):
        seen = []
        self.side.navigate.connect(seen.append)
        item = self.side.items["settings"]
        event = QKeyEvent(QKeyEvent.KeyPress, Qt.Key_Return, Qt.NoModifier)
        item.keyPressEvent(event)
        self.assertEqual(seen, ["settings"])


class SettingsShortcutTests(unittest.TestCase):
    def setUp(self):
        from core.store import Store
        from ui.main_window import MainWindow

        self.store = Store()
        self.adb = MagicMock()
        self.adb.serial = "TEST123"
        self.adb.transport = "usb"
        self.adb.sh.return_value = MagicMock(out="", ok=False, rc=1)
        self.win = MainWindow(self.adb, self.store)

    def tearDown(self):
        self.win.mon.stop()
        self.win.deleteLater()

    def test_header_settings_button_opens_the_menu(self):
        with patch.object(self.win, "open_settings_menu") as menu:
            self.win.header.settings_btn.click()
        menu.assert_called_once()

    def test_dashboard_settings_shortcut_opens_the_menu(self):
        with patch.object(self.win, "open_settings_menu") as menu:
            self.win.dash.settings_requested.emit()
        menu.assert_called_once()

    def test_menu_settings_entry_navigates_to_the_page(self):
        class _FakeMenu:
            def __init__(self, *a, **k):
                self.actions = []

            def addAction(self, text):
                action = object()
                self.actions.append((text, action))
                return action

            def exec(self, *a, **k):
                for text, action in self.actions:
                    if text.startswith("Settings"):
                        return action
                return None

        with patch("ui.main_window.QMenu", _FakeMenu):
            self.win.open_settings_menu()

        self.assertEqual(self.win.current_key, "settings")
        self.assertEqual(self.win.stack.currentIndex(), self.win.page_index["settings"])

    def test_settings_remains_registered_exactly_once(self):
        indices = [i for k, i in self.win.page_index.items() if k == "settings"]
        self.assertEqual(len(indices), 1)
        pages = [self.win.stack.widget(i).widget()
                 for i in range(self.win.stack.count())]
        self.assertEqual(pages.count(self.win.settings_page), 1)


if __name__ == "__main__":
    unittest.main()
