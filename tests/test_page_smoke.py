"""Smoke tests: every registered route renders, connected and disconnected.

These do not prove native visual quality; they prove each page constructs,
paints without raising, and survives navigation. Mocked ADB only.
Run: .venv\\Scripts\\python -m unittest discover tests
"""
from __future__ import annotations
import os
import unittest
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

ROUTES = [
    "dashboard", "device", "diagnostics", "battery", "storage", "memory",
    "network", "applications", "tools", "settings", "reports", "hardware_dash",
    "opt", "perf", "audio", "safety", "caps",
]


class PageSmokeTests(unittest.TestCase):
    connected = True

    def setUp(self):
        from core.store import Store
        from ui.main_window import MainWindow

        self.store = Store()
        self.adb = MagicMock()
        self.adb.serial = "TEST123" if self.connected else None
        self.adb.transport = "usb"
        # Realistic empty command result: a MagicMock .out would reach setText().
        self.adb.sh.return_value = MagicMock(out="", ok=False, rc=1)
        self.win = MainWindow(self.adb, self.store)
        self.win.resize(1246, 778)
        self.win.show()

    def tearDown(self):
        self.win.mon.stop()
        self.win.close()
        self.win.deleteLater()

    def test_every_route_paints(self):
        for route in ROUTES:
            with self.subTest(route=route):
                self.win.on_nav(route)
                APP.processEvents()
                page = self.win.stack.currentWidget()
                self.assertIsNotNone(page)
                pixmap = page.grab()
                self.assertFalse(pixmap.isNull(), route)
                self.assertGreater(pixmap.width(), 100, route)

    def test_page_titles_follow_navigation(self):
        from ui.main_window import PAGE_TITLES
        for route in ROUTES:
            self.win.on_nav(route)
            self.assertEqual(self.win.header.title.text(), PAGE_TITLES[route][0])
            self.assertEqual(self.win.current_key, route)


class DisconnectedPageSmokeTests(PageSmokeTests):
    connected = False


class MemoryProcessTableTests(unittest.TestCase):
    def setUp(self):
        from core.store import Store
        from ui.main_window import MainWindow

        self.adb = MagicMock()
        self.adb.serial = "TEST123"
        self.adb.transport = "usb"
        self.adb.sh.return_value = MagicMock(out="", ok=False, rc=1)
        self.win = MainWindow(self.adb, Store())

    def tearDown(self):
        self.win.mon.stop()
        self.win.deleteLater()

    def test_memory_page_shows_top_processes_card(self):
        self.win.on_nav("memory")
        page = self.win.memory_page
        self.assertEqual(page._proc_table.columnCount(), 3)
        page.set_processes([(412.4, "com.example.app", 4242),
                            (98.1, "system_server", 1337)])
        self.assertEqual(page._proc_table.rowCount(), 2)
        self.assertEqual(page._proc_table.item(0, 0).text(), "412")
        self.assertEqual(page._proc_table.item(0, 1).text(), "com.example.app")

    def test_memory_page_caps_the_process_list(self):
        page = self.win.memory_page
        page.set_processes([(1.0, f"proc{i}", i) for i in range(60)])
        self.assertEqual(page._proc_table.rowCount(), 25)

    def test_empty_process_input_is_handled(self):
        page = self.win.memory_page
        page.set_processes([(1.0, "proc", 1)])
        page.set_processes([])
        self.assertEqual(page._proc_table.rowCount(), 0)


if __name__ == "__main__":
    unittest.main()
