"""Memory Monitor page: capacity maths, sections, states, theme and navigation.

Every reading is a synthetic fixture; nothing here contacts a real device.
Run: .venv\\Scripts\\python.exe -B -m unittest discover tests
"""
from __future__ import annotations

import os
import unittest
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from ui import theme  # noqa: E402
from ui import tokens as T  # noqa: E402
from ui.pages.memory import MemoryPage, memory_split  # noqa: E402

APP = QApplication.instance() or QApplication([])

MEMINFO = [
    "MemTotal:        2848452 kB",
    "MemFree:          210000 kB",
    "MemAvailable:     980000 kB",
    "Buffers:           12000 kB",
    "Cached:           700000 kB",
    "Active:          1200000 kB",
    "Inactive:         700000 kB",
    "Slab:             330000 kB",
    "Shmem:            190000 kB",
    "SwapTotal:       1427452 kB",
    "SwapFree:        1000000 kB",
]

FULL = {
    "ram_total": 2_848_452,
    "ram_avail": 980_000,
    "ram_used_pct": 65.6,
    "mem_free_kb": 210_000,
    "buffers_kb": 12_000,
    "active_kb": 1_200_000,
    "inactive_kb": 700_000,
    "slab_kb": 330_000,
    "shmem_kb": 190_000,
    "cached_kb": 700_000,
    "swap_total": 1_427_452,
    "swap_free": 1_000_000,
    "zram_size": 1_427_452,
    "zram_used": 427_452,
    "psi_some10": 0.5,
    "psi_full10": 0.2,
    "meminfo_raw": list(MEMINFO),
}

UNITS = ("ram", "zram", "swap")


class MemoryPageTests(unittest.TestCase):
    def setUp(self):
        self.page = MemoryPage()

    def tearDown(self):
        self.page.deleteLater()
        APP.processEvents()

    def _all_rows_em_dash(self):
        for rows in (self.page._ram_rows, self.page._zram_rows,
                     self.page._swap_rows, self.page._bd_rows,
                     self.page._cat_rows, self.page._tech_rows):
            for label in rows._values:
                self.assertEqual(rows._values[label].text(), "—", label)

    # ------------------------------------------------------------ overview
    def test_empty_state_is_neutral(self):
        self.assertEqual(self.page._summary_value.text(), "No data")
        self.assertEqual(self.page._summary_pill.text_value(), "No device")
        self.assertEqual(self.page._conn_pill.text_value(), "No device")
        self.assertIsNone(self.page._donut.used_pct)
        self.assertEqual(self.page._usage_bar.segment_labels, [])
        self._all_rows_em_dash()

    def test_overview_reports_measured_totals(self):
        self.page.set_sample(FULL)
        self.assertEqual(self.page._summary_value.text(), "66% used")
        self.assertEqual(self.page._summary_pill.text_value(), "Normal")
        self.assertIn("1825 MB used of 2782 MB", self.page._summary_sub.text())
        self.assertEqual(self.page._fact_total.text(), "2782 MB")
        self.assertEqual(self.page._fact_used.text(), "1825 MB")
        self.assertEqual(self.page._fact_available.text(), "957 MB")
        self.assertEqual(self.page._ram_rows._values["Usage"].text(), "66%")

    def test_donut_and_bar_reflect_the_reading(self):
        self.page.set_sample(FULL)
        self.assertAlmostEqual(self.page._donut.used_pct, 65.6, places=1)
        self.assertIn("66 percent", self.page._donut.accessibleDescription())
        self.assertEqual(self.page._usage_bar.segment_labels, ["In use", "Free"])
        self.assertIn("In use 66%", self.page._usage_bar.accessibleDescription())

    def test_donut_clears_with_missing_reading(self):
        self.page.set_sample(FULL)
        self.page.set_sample({})
        self.assertIsNone(self.page._donut.used_pct)
        self.assertEqual(self.page._usage_bar.segment_labels, [])

    # ------------------------------------------------------------ breakdown
    def test_breakdown_buckets_are_disjoint_and_sum_to_total(self):
        split = memory_split(2_848_452, 980_000, 210_000)
        self.assertAlmostEqual(split["used"], 1_868_452)
        self.assertAlmostEqual(split["reclaimable"], 770_000)
        self.assertAlmostEqual(split["free"], 210_000)
        self.assertAlmostEqual(
            split["used"] + split["reclaimable"] + split["free"], 2_848_452)

        self.page.set_sample(FULL)
        self.assertEqual(self.page._bd_bar.segment_labels,
                         ["In use", "Reclaimable", "Free"])
        self.assertIn("66%", self.page._bd_rows._values["In use"].text())
        self.assertIn("752 MB", self.page._bd_rows._values["Reclaimable cache"].text())
        self.assertIn("205 MB", self.page._bd_rows._values["Free"].text())
        self.assertIn("2782 MB", self.page._bd_note.text())

    def test_breakdown_without_memfree_says_so(self):
        sample = {k: v for k, v in FULL.items() if k != "mem_free_kb"}
        self.page.set_sample(sample)
        self.assertEqual(self.page._bd_rows._values["Free"].text(), "—")
        self.assertEqual(self.page._bd_rows._values["Reclaimable cache"].text(), "—")
        self.assertIn("MemFree was not reported", self.page._bd_note.text())
        self.assertEqual(self.page._usage_bar.segment_labels, ["In use"])

    def test_reported_categories_are_listed_not_summed(self):
        self.page.set_sample(FULL)
        self.assertEqual(self.page._cat_rows._values["Active"].text(), "1172 MB")
        self.assertEqual(self.page._cat_rows._values["Inactive"].text(), "684 MB")
        self.assertEqual(self.page._cat_rows._values["Buffers"].text(), "12 MB")
        self.assertEqual(self.page._cat_rows._values["Slab"].text(), "322 MB")
        self.assertEqual(self.page._cat_rows._values["Shared memory"].text(), "186 MB")
        self.assertIn("5 reported", self.page._bd_rows._values["Reported categories"].text())
        # The bar still holds only the three disjoint buckets.
        self.assertEqual(self.page._bd_bar.segment_labels,
                         ["In use", "Reclaimable", "Free"])

    def test_missing_categories_stay_blank(self):
        self.page.set_sample({"ram_total": 2_000_000, "ram_avail": 1_000_000,
                              "mem_free_kb": 300_000})
        for label in ("Active", "Inactive", "Buffers", "Slab", "Shared memory"):
            self.assertEqual(self.page._cat_rows._values[label].text(), "—")

    def test_memory_split_handles_missing_and_bad_values(self):
        self.assertIsNone(memory_split(0, 1, 1))
        self.assertIsNone(memory_split(None, 1, 1))
        self.assertIsNone(memory_split(100, None, 1))
        split = memory_split(100, 40, 90)          # MemFree above MemAvailable
        self.assertAlmostEqual(split["free"], 40)
        self.assertAlmostEqual(split["reclaimable"], 0)

    # ------------------------------------------------------------ swap / zRAM
    def test_swap_readings_and_available_line(self):
        self.page.set_sample(FULL)
        self.assertEqual(self.page._swap_rows._values["Total"].text(), "1394 MB")
        self.assertEqual(self.page._swap_rows._values["Used"].text(), "417 MB")
        self.assertEqual(self.page._swap_rows._values["Free"].text(), "977 MB")
        self.assertIn("Available: 977 MB of 1394 MB free", self.page._swap_summary.text())

    def test_missing_swap_is_unavailable_not_zero(self):
        sample = dict(FULL, swap_total=0, swap_free=0)
        self.page.set_sample(sample)
        for label in ("Total", "Used", "Free"):
            self.assertEqual(self.page._swap_rows._values[label].text(), "—")
        self.assertIn("No swap device", self.page._swap_summary.text())

    def test_swap_without_swapfree(self):
        sample = dict(FULL, swap_free=None)
        self.page.set_sample(sample)
        self.assertEqual(self.page._swap_rows._values["Used"].text(), "—")
        self.assertIn("SwapFree was not reported", self.page._swap_summary.text())

    def test_zram_readings(self):
        self.page.set_sample(FULL)
        self.assertEqual(self.page._zram_rows._values["Size"].text(), "1394 MB")
        self.assertEqual(self.page._zram_rows._values["Used"].text(), "417 MB")
        self.assertEqual(self.page._zram_rows._values["Compression"].text(), "30%")
        self.assertIn("counted in the swap total", self.page._zram_note.text())

    def test_missing_zram(self):
        self.page.set_sample(dict(FULL, zram_size=0, zram_used=0))
        for label in ("Size", "Used", "Compression"):
            self.assertEqual(self.page._zram_rows._values[label].text(), "—")
        self.assertIn("zRAM was not reported", self.page._zram_note.text())

    # ------------------------------------------------------------ pressure
    def test_pressure_levels(self):
        for psi, pill in ((0.0, "Normal"), (0.99, "Normal"), (1.0, "Elevated"),
                          (4.9, "Elevated"), (5.0, "Severe"), (18.0, "Severe")):
            with self.subTest(psi=psi):
                self.page.set_sample(dict(FULL, psi_some10=psi))
                self.assertEqual(self.page._psi_pill.text_value(), pill)

    def test_pressure_line_shows_both_averages(self):
        self.page.set_sample(FULL)
        text = self.page._psi_some.text()
        self.assertIn("PSI some avg10: 0.50", text)
        self.assertIn("full avg10: 0.20", text)
        self.assertEqual(self.page._psi_full.text(), "")
        self.assertIn("Low:", self.page._psi_state.text())

    def test_missing_pressure_is_unavailable(self):
        self.page.set_sample(dict(FULL, psi_some10=None, psi_full10=None))
        self.assertEqual(self.page._psi_pill.text_value(), "N/A")
        self.assertIn("not exposed", self.page._psi_some.text())
        self.assertIn("does not expose PSI", self.page._psi_state.text())

    def test_only_full_pressure_is_partial(self):
        self.page.set_sample(dict(FULL, psi_some10=None, psi_full10=0.4))
        self.assertEqual(self.page._psi_pill.text_value(), "Partial")
        self.assertIn("PSI full avg10: 0.40", self.page._psi_full.text())
        self.assertIn("Only the full PSI average", self.page._psi_state.text())

    def test_elevated_pressure_explains_itself(self):
        self.page.set_sample(dict(FULL, psi_some10=2.5))
        self.assertEqual(self.page._psi_pill.text_value(), "Elevated")
        self.assertIn("wait on memory reclaim", self.page._psi_state.text())

    # ------------------------------------------------------------ processes
    def test_process_table_and_summary(self):
        self.page.set_processes([(412.4, "com.example.app", 4242),
                                 (98.1, "system_server", 1337)])
        self.assertEqual(self.page._proc_table.rowCount(), 2)
        self.assertEqual(self.page._proc_table.item(0, 0).text(), "412")
        self.assertEqual(self.page._proc_table.item(0, 1).text(), "com.example.app")
        self.assertIn("Top 2 processes", self.page._proc_summary.text())
        self.assertIn("510 MB accounted", self.page._proc_summary.text())

    def test_process_list_is_capped(self):
        self.page.set_processes([(1.0, f"proc{i}", i) for i in range(60)])
        self.assertEqual(self.page._proc_table.rowCount(), 25)
        self.assertIn("Top 25 processes", self.page._proc_summary.text())

    def test_empty_process_list_is_explained(self):
        self.page.set_processes([(1.0, "proc", 1)])
        self.page.set_processes([])
        self.assertEqual(self.page._proc_table.rowCount(), 0)
        self.assertIn("did not report per-process", self.page._proc_summary.text())

    # ------------------------------------------------------------ information
    def test_technical_rows_show_raw_values(self):
        self.page.set_sample(FULL)
        self.assertEqual(self.page._tech_rows._values["MemTotal"].text(), "2,848,452 kB")
        self.assertEqual(self.page._tech_rows._values["MemFree"].text(), "210,000 kB")
        self.assertEqual(self.page._tech_rows._values["PSI some avg10"].text(), "0.50")
        self.assertIn("MemTotal:", self.page._tech_rows._values["Raw /proc/meminfo"].text())

    def test_technical_rows_blank_when_missing(self):
        self.page.set_sample({"ram_total": 2_000_000, "ram_avail": 1_000_000})
        self.assertEqual(self.page._tech_rows._values["MemFree"].text(), "—")
        self.assertEqual(self.page._tech_rows._values["PSI full avg10"].text(), "—")
        self.assertEqual(self.page._tech_rows._values["Raw /proc/meminfo"].text(), "—")

    # ------------------------------------------------------------ states
    def test_missing_memory_is_unavailable(self):
        self.page.set_sample({})
        self.assertEqual(self.page._summary_value.text(), "Not available")
        self.assertEqual(self.page._summary_pill.text_value(), "Unavailable")
        self.assertIn("not readable", self.page._summary_sub.text())
        self.assertIsNone(self.page._donut.used_pct)
        self.assertEqual(self.page._usage_bar.segment_labels, [])

    def test_zero_total_is_unavailable(self):
        self.page.set_sample({"ram_total": 0, "ram_avail": 0})
        self.assertEqual(self.page._summary_value.text(), "Not available")
        self.assertEqual(self.page._ram_rows._values["Total"].text(), "—")

    def test_missing_available_keeps_usage_percentage(self):
        self.page.set_sample({"ram_total": 2_000_000, "ram_avail": None,
                              "ram_used_pct": 50.0})
        self.assertEqual(self.page._summary_value.text(), "50% used")
        self.assertEqual(self.page._ram_rows._values["Used"].text(), "—")
        self.assertEqual(self.page._ram_rows._values["Available"].text(), "—")
        self.assertIn("available memory was not reported",
                      self.page._summary_sub.text())

    def test_connection_pill_and_clear(self):
        page = MemoryPage(adb=MagicMock(serial="TEST123"))
        self.assertEqual(page._conn_pill.text_value(), "Device connected")
        page.set_sample(FULL)
        page.set_notes("Low-memory-killer props: none exposed")
        self.assertTrue(page._notes.isVisibleTo(page))
        page.clear()
        self.assertEqual(page._conn_pill.text_value(), "No device")
        self.assertEqual(page._summary_value.text(), "No data")
        self.assertEqual(page._notes.text(), "")
        for rows in (page._ram_rows, page._swap_rows, page._zram_rows):
            for label in rows._values:
                self.assertEqual(rows._values[label].text(), "—", label)
        page.deleteLater()

    def test_refresh_is_single_flight(self):
        page = MemoryPage()
        page._running = True
        page._refresh()
        self.assertTrue(page._refresh_btn.isEnabled())
        self.assertEqual(page._refresh_btn.text(), "Refresh")
        page.deleteLater()


class MemoryThemeTests(unittest.TestCase):
    def tearDown(self):
        theme.apply_palette("Dark (default)", "#0F84FF", 13)
        APP.processEvents()

    def test_theme_and_accent_change_keep_the_readings(self):
        page = MemoryPage()
        page.show()
        QTest.qWait(60)
        page.set_sample(FULL)
        before = page._summary_value.text()

        theme.apply_palette("Light", "#F472B6", 13)
        QTest.qWait(60)
        APP.processEvents()

        self.assertEqual(page._summary_value.text(), before)
        self.assertEqual(T.ACCENT, "#F472B6")
        self.assertEqual(page._bd_bar.segment_labels,
                         ["In use", "Reclaimable", "Free"])
        pixmap = page.grab()
        self.assertFalse(pixmap.isNull())
        page.close()
        page.deleteLater()

    def test_accent_change_repaints_the_donut(self):
        page = MemoryPage()
        page.show()
        QTest.qWait(60)
        page.set_sample(FULL)
        theme.apply_palette("Dark (default)", "#3BD68B", 13)
        QTest.qWait(40)
        self.assertEqual(len(page._donut.grab().toImage().bits()), 150 * 150 * 4)
        page.close()
        page.deleteLater()

    def test_page_survives_resizing(self):
        page = MemoryPage()
        page.show()
        page.set_sample(FULL)
        for width, height in ((700, 900), (1035, 1100), (1246, 700)):
            with self.subTest(width=width):
                page.resize(width, height)
                QTest.qWait(30)
                APP.processEvents()
                pixmap = page.grab()
                self.assertFalse(pixmap.isNull())
                self.assertGreater(pixmap.width(), 100)
        page.close()
        page.deleteLater()


class MemoryNavigationTests(unittest.TestCase):
    def setUp(self):
        from core.store import Store
        from ui.main_window import MainWindow

        self.adb = MagicMock()
        self.adb.serial = "TEST123"
        self.adb.transport = "usb"
        self.adb.sh.return_value = MagicMock(out="", ok=False, rc=1)
        self.win = MainWindow(self.adb, Store())
        self.win.resize(1246, 778)
        # The mocked ADB has no device, so let the monitor finish before the
        # assertions: a late status signal must not race the navigation test.
        self.win.mon.stop()
        self.win.mon.wait(3000)
        APP.processEvents()

    def tearDown(self):
        self.win.mon.stop()
        self.win.mon.wait(3000)
        APP.processEvents()
        self.win.close()
        self.win.deleteLater()
        APP.processEvents()

    def _current_page(self):
        """The page inside the stack's scroll area wrapper."""
        widget = self.win.stack.currentWidget()
        inner = getattr(widget, "widget", None)
        return inner() if callable(inner) else widget

    def test_navigation_targets_the_canonical_page_and_marks_the_connection(self):
        self.win.on_nav("memory")
        APP.processEvents()
        self.assertIs(self._current_page(), self.win.memory_page)
        self.assertEqual(self.win.current_key, "memory")
        self.assertEqual(self.win.memory_page._conn_pill.text_value(),
                         "Device connected")

    def test_live_sample_updates_the_open_page(self):
        self.win.on_nav("memory")
        sample = dict(
            cpu_pct=42.0, policies=[], cores=[], batt_level=80, batt_temp=30.0,
            batt_mv=4000, cur_ma=100, batt_status="Discharging", powered=[],
            zones=[], zone_max=None, thermal_status=1,
            disk=(51_000_000, 30_000_000, 20_500_000),
            df_raw=[], ram_avail_mb=957, **FULL)
        self.win.on_sample(sample)
        APP.processEvents()
        self.assertEqual(self.win.memory_page._summary_value.text(), "66% used")
        self.assertEqual(
            self.win.memory_page._ram_rows._values["Total"].text(), "2782 MB")

    def test_disconnect_clears_the_page(self):
        self.win.on_nav("memory")
        self.win.memory_page.set_sample(FULL)
        self.win.on_status("error", "device offline")
        APP.processEvents()
        self.assertEqual(self.win.memory_page._summary_value.text(), "No data")
        self.assertEqual(self.win.memory_page._conn_pill.text_value(), "No device")
        self.assertEqual(
            self.win.memory_page._ram_rows._values["Used"].text(), "—")

    def test_refresh_button_runs_a_single_flight_fetch(self):
        self.win.on_nav("memory")
        page = self.win.memory_page
        page._refresh_btn.click()
        # The fetch is in flight (or already finished): the button is never left
        # stuck disabled with the old label.
        QTest.qWait(400)
        APP.processEvents()
        self.assertTrue(page._refresh_btn.isEnabled())
        self.assertEqual(page._refresh_btn.text(), "Refresh")
        self.assertFalse(page._running)


class MemoryParserTests(unittest.TestCase):
    """The additive meminfo keys the page reads, parsed from the LIVE script."""

    TEXT = ("@@meminfo\n"
            + "\n".join(MEMINFO) + "\n"
            "@@swaps\n"
            "Filename Type Size Used Priority\n"
            "/dev/block/zram0 partition 1427452 427452 -2\n"
            "@@psi\n"
            "some avg10=0.50 avg60=0.80\n"
            "full avg10=0.20 avg60=0.10\n")

    def test_extra_readings(self):
        from core import parsers as P
        sample, _ = P.parse_live(self.TEXT, None)
        self.assertEqual(sample["mem_free_kb"], 210_000)
        self.assertEqual(sample["buffers_kb"], 12_000)
        self.assertEqual(sample["active_kb"], 1_200_000)
        self.assertEqual(sample["inactive_kb"], 700_000)
        self.assertEqual(sample["slab_kb"], 330_000)
        self.assertEqual(sample["shmem_kb"], 190_000)
        self.assertIn("MemTotal:        2848452 kB", sample["meminfo_raw"])

    def test_missing_extra_readings_stay_none(self):
        from core import parsers as P
        sample, _ = P.parse_live("@@meminfo\nMemTotal: 100 kB\nMemAvailable: 50 kB\n",
                                 None)
        self.assertIsNone(sample["mem_free_kb"])
        self.assertIsNone(sample["buffers_kb"])
        self.assertIsNone(sample["active_kb"])

    def test_composition_from_a_parsed_sample_adds_up(self):
        from core import parsers as P
        sample, _ = P.parse_live(self.TEXT, None)
        split = memory_split(sample["ram_total"], sample["ram_avail"],
                             sample["mem_free_kb"])
        self.assertAlmostEqual(
            split["used"] + split["reclaimable"] + split["free"],
            sample["ram_total"])


if __name__ == "__main__":
    unittest.main()
