"""Navigation registry regressions: one Memory page, one refresh path, no orphans.

Driven by mocked ADB and an in-memory Store; never contacts a real device.
Run: .venv\\Scripts\\python -m unittest discover tests
"""
from __future__ import annotations
import os
import unittest
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from ui.pages.memory import MemoryPage  # noqa: E402

APP = QApplication.instance() or QApplication([])

ROUTES = [
    "dashboard", "device", "diagnostics", "battery", "storage", "memory",
    "network", "applications", "tools", "settings", "reports", "hardware_dash",
    "opt", "perf", "audio", "safety", "caps",
]

# A complete monitor sample: on_sample() renders every dashboard card from it.
SAMPLE = {
    "cpu_pct": 21.0,
    "policies": [{"name": "policy0", "cpus": "0-3", "cur": 1_800_000,
                  "min": 300_000, "max": 2_000_000, "hw_max": 2_000_000,
                  "gov": "schedutil", "avail": "schedutil"}],
    "cores": [("cpu0", 1_800_000, 80.0)],
    "disk": (100_000_000, 50_000_000, 50_000_000),
    "batt_temp": 31.2,
    "batt_level": 87,
    "batt_status": "Charging",
    "powered": ["USB"],
    "batt_mv": 4012,
    "cur_ma": 450,
    "zones": [("cpu-thermal", 38.5)],
    "zone_max": 41.0,
    "ram_avail_mb": 957,
    "thermal_status": 1,
    "ram_total": 2_848_452,
    "ram_avail": 980_000,
    "ram_used_pct": 65.6,
    "psi_some10": 0.5,
    "psi_full10": 0.2,
    "zram_size": 1_427_452,
    "zram_used": 427_452,
    "swap_total": 1_427_452,
    "swap_free": 1_000_000,
    "cached_kb": 700_000,
}


class _WindowBase(unittest.TestCase):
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

    def tearDown(self):
        self.win.mon.stop()
        self.win.deleteLater()

    def _stack_pages(self):
        return [self.win.stack.widget(i).widget() for i in range(self.win.stack.count())]


class MemoryRegistrationTests(_WindowBase):
    def test_exactly_one_memory_page_in_the_stack(self):
        pages = [p for p in self._stack_pages() if isinstance(p, MemoryPage)]
        self.assertEqual(len(pages), 1)
        self.assertIs(pages[0], self.win.memory_page)

    def test_memory_route_points_at_the_canonical_page(self):
        index = self.win.page_index["memory"]
        self.assertIs(self.win.stack.widget(index).widget(), self.win.memory_page)

    def test_every_stack_widget_is_registered(self):
        """No abandoned page: stack count equals route count, ids are unique."""
        self.assertEqual(self.win.stack.count(), len(ROUTES))
        self.assertEqual(set(self.win.page_index), set(ROUTES))
        ids = [id(p) for p in self._stack_pages()]
        self.assertEqual(len(ids), len(set(ids)))
        for key, index in self.win.page_index.items():
            self.assertLess(index, self.win.stack.count(), key)
            self.assertIsNotNone(self.win.stack.widget(index).widget(), key)

    def test_no_duplicate_indices(self):
        indices = list(self.win.page_index.values())
        self.assertEqual(len(indices), len(set(indices)))

    def test_legacy_memory_helpers_are_gone(self):
        for name in ("pg_mem", "refresh_mem", "_mem_done", "restrict_sel",
                     "restore_sel", "mem_info", "proc_table", "app_table"):
            self.assertFalse(hasattr(self.win, name), name)

    def test_navigation_to_memory_selects_the_page(self):
        self.win.on_nav("memory")
        self.assertEqual(self.win.current_key, "memory")
        self.assertEqual(self.win.stack.currentIndex(), self.win.page_index["memory"])
        self.assertIs(self.win.stack.currentWidget().widget(), self.win.memory_page)

    def test_repeated_navigation_does_not_add_widgets(self):
        count = self.win.stack.count()
        index = self.win.page_index["memory"]
        for _ in range(5):
            self.win.on_nav("memory")
            self.win.on_nav("dashboard")
        self.assertEqual(self.win.stack.count(), count)
        self.assertEqual(self.win.page_index["memory"], index)


class MemoryRefreshPathTests(_WindowBase):
    def test_navigation_refreshes_once_and_only_the_visible_page(self):
        self.win.last = dict(SAMPLE)
        calls = []
        original = self.win.refresh_memory

        def counting():
            calls.append(1)
            original()

        self.win.refresh_memory = counting
        self.win.on_nav("memory")
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.win.memory_page.sample["ram_total"], SAMPLE["ram_total"])
        self.assertEqual(self.win.memory_page._summary_value.text(), "66% used")

    def test_displayed_page_receives_live_samples(self):
        self.win.on_nav("memory")
        self.win.on_sample(dict(SAMPLE))
        self.assertEqual(self.win.memory_page._ram_rows._values["Total"].text(), "2782 MB")

    def test_hidden_memory_page_is_not_refreshed_by_navigation(self):
        self.win.on_nav("memory")
        self.win.memory_page.clear()
        self.win.last = dict(SAMPLE)
        # No device sample pushed, and the page is no longer visible.
        self.win.on_nav("dashboard")
        self.assertEqual(self.win.memory_page.sample, {})
        self.assertEqual(self.win.memory_page._summary_value.text(), "No data")

    def test_disconnect_clears_the_displayed_values(self):
        self.win.on_nav("memory")
        self.win.on_sample(dict(SAMPLE))
        self.assertNotEqual(self.win.memory_page._summary_value.text(), "No data")
        self.win.adb.serial = None
        self.win.on_status("err", "Device disconnected")
        self.assertEqual(self.win.memory_page._summary_value.text(), "No data")
        for card in ("ram", "zram", "swap"):
            rows = getattr(self.win.memory_page, f"_{card}_rows")
            for label in rows._values:
                self.assertEqual(rows._values[label].text(), "—", label)
        self.assertEqual(self.win.memory_page._proc_table.rowCount(), 0)

    def test_dashboard_to_memory_to_dashboard(self):
        self.win.on_nav("dashboard")
        self.win.on_nav("memory")
        self.assertEqual(self.win.current_key, "memory")
        self.win.on_nav("dashboard")
        self.assertEqual(self.win.current_key, "dashboard")
        self.assertEqual(self.win.stack.currentIndex(), self.win.page_index["dashboard"])


class RouteTests(_WindowBase):
    def test_every_route_navigates(self):
        count = self.win.stack.count()
        for route in ROUTES:
            with self.subTest(route=route):
                self.win.on_nav(route)
                self.assertEqual(self.win.current_key, route)
                self.assertEqual(self.win.stack.currentIndex(), self.win.page_index[route])
                self.assertEqual(self.win.stack.count(), count)

    def test_transitions_keep_the_stack_stable(self):
        count = self.win.stack.count()
        for a in ROUTES:
            for b in ROUTES[:4]:
                self.win.on_nav(a)
                self.win.on_nav(b)
                self.assertEqual(self.win.stack.count(), count)

    def test_unknown_and_none_keys_are_no_ops(self):
        self.win.on_nav("settings")
        for bad in ("does-not-exist", None, ""):
            self.win.on_nav(bad)
            self.assertEqual(self.win.current_key, "settings")
            self.assertEqual(self.win.stack.currentIndex(), self.win.page_index["settings"])

    def test_no_registration_during_navigation(self):
        index = dict(self.win.page_index)
        for route in ROUTES * 2:
            self.win.on_nav(route)
        self.assertEqual(self.win.page_index, index)


class DisconnectedMemoryTests(_WindowBase):
    connected = False

    def test_memory_navigation_without_a_device(self):
        self.win.on_nav("memory")
        self.assertEqual(self.win.current_key, "memory")
        self.assertEqual(self.win.memory_page._summary_value.text(), "No data")
        self.assertEqual(self.win.statusBar().currentMessage(),
                         "Connect the phone to view memory info")

    def test_set_notes_survives_until_cleared(self):
        self.win.memory_page.set_notes("Low-memory-killer props: none exposed")
        self.assertIn("Low-memory-killer props", self.win.memory_page._notes.text())
        self.win.memory_page.clear()
        self.assertEqual(self.win.memory_page._notes.text(), "")


if __name__ == "__main__":
    unittest.main()
