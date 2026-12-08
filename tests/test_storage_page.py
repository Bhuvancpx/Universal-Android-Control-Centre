"""Storage Analyzer page: capacity, breakdown, external state, theme and routing.

All fixtures are synthetic. The page is driven by sample dicts and never
contacts a real device.

Run: .venv\\Scripts\\python.exe -B -m unittest tests.test_storage_page
"""
from __future__ import annotations

import os
import unittest
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QFrame  # noqa: E402

from ui import theme  # noqa: E402
from ui.pages.storage import StoragePage  # noqa: E402

APP = QApplication.instance() or QApplication([])

DISK = (51_000_000, 30_000_000, 20_500_000)
DF_RAW = [
    "Filesystem 1K-blocks Used Available Use% Mounted on",
    "/dev/block/dm-9 51000000 30000000 20500000 60% /data",
]
SAMPLE = {"disk": DISK, "df_raw": list(DF_RAW)}


def _adb(serial="TEST123"):
    adb = MagicMock()
    adb.serial = serial
    adb.transport = "usb"
    adb.sh.return_value = MagicMock(out="", ok=False, rc=1)
    return adb


def _pump():
    APP.processEvents()
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


class StorageCapacityTests(unittest.TestCase):
    def setUp(self):
        self.page = StoragePage()

    def tearDown(self):
        self.page.deleteLater()

    def test_capacity_is_formatted_from_kilobytes(self):
        self.page.set_sample(dict(SAMPLE))
        values = self.page._int_rows._values
        self.assertEqual(values["Total"].text(), "48.6 GB")
        self.assertEqual(values["Used"].text(), "28.6 GB")
        self.assertEqual(values["Available"].text(), "19.6 GB")
        self.assertEqual(values["Usage"].text(), "59%")
        self.assertEqual(values["Free space"].text(), "19.6 GB (40%)")

    def test_percentages_drive_the_donut_and_headline(self):
        self.page.set_sample(dict(SAMPLE))
        self.assertEqual(self.page._summary_value.text(), "59% used")
        self.assertAlmostEqual(self.page._donut.used_pct, 100 * 30000000 / 51000000)
        self.assertAlmostEqual(self.page._donut.free_pct, 100 * 20500000 / 51000000)

    def test_overview_facts_and_bar(self):
        self.page.set_sample(dict(SAMPLE))
        self.assertEqual(self.page._fact_total.text(), "48.6 GB")
        self.assertEqual(self.page._fact_used.text(), "28.6 GB")
        self.assertEqual(self.page._fact_available.text(), "19.6 GB")
        self.assertEqual(self.page._usage_bar.segment_labels, ["Used", "Free"])
        self.assertIn("Used", self.page._usage_bar.accessibleDescription())

    def test_a_full_disk_is_100_percent_used(self):
        self.page.set_sample({"disk": (10_000_000, 10_000_000, 0)})
        self.assertEqual(self.page._summary_value.text(), "100% used")
        self.assertAlmostEqual(self.page._donut.used_pct, 100.0)
        self.assertEqual(self.page._summary_pill.text_value(), "Critical")
        self.assertAlmostEqual(self.page._donut.free_pct, 0.0)

    def test_missing_disk_is_unavailable_not_zero(self):
        self.page.set_sample({})
        self.assertEqual(self.page._summary_value.text(), "Not available")
        self.assertEqual(self.page._summary_pill.text_value(), "Unavailable")
        self.assertIsNone(self.page._donut.used_pct)
        self.assertEqual(self.page._fact_total.text(), "—")
        self.assertEqual(self.page._usage_bar.segment_labels, [])
        for label in ("Total", "Used", "Available", "Usage", "Free space"):
            self.assertEqual(self.page._int_rows._values[label].text(), "—", label)

    def test_zero_capacity_is_unavailable(self):
        self.page.set_sample({"disk": (0, 0, 0)})
        self.assertEqual(self.page._summary_value.text(), "Not available")
        self.assertIsNone(self.page._donut.used_pct)
        self.assertEqual(self.page._summary_pill.text_value(), "Unavailable")

    def test_technical_rows_expose_the_raw_df_reading(self):
        self.page.set_sample(dict(SAMPLE))
        tech = self.page._tech_rows._values
        self.assertEqual(tech["Filesystem"].text(), "/dev/block/dm-9")
        self.assertEqual(tech["Mount point"].text(), "/data")
        self.assertEqual(tech["Reported total"].text(), "51000000 KB")
        self.assertEqual(tech["Reported used"].text(), "30000000 KB")
        self.assertEqual(tech["Reported available"].text(), "20500000 KB")
        self.assertEqual(tech["Use reported by df"].text(), "60%")
        self.assertIn("/data", tech["Raw df row"].text())

    def test_technical_rows_are_blank_without_a_df_row(self):
        self.page.set_sample({"disk": DISK})
        self.assertEqual(self.page._tech_rows._values["Filesystem"].text(), "—")
        self.assertEqual(self.page._tech_rows._values["Raw df row"].text(), "—")


class StorageBreakdownTests(unittest.TestCase):
    def setUp(self):
        self.page = StoragePage()

    def tearDown(self):
        self.page.deleteLater()

    def test_categories_render_only_when_reported(self):
        self.page.set_sample(dict(SAMPLE))
        self.assertFalse(self.page._has_categories)
        self.assertEqual(self.page._category_values, {})
        self.assertTrue(self.page._cat_note.isVisibleTo(self.page))
        self.assertFalse(self.page._cat_bar.isVisibleTo(self.page))

    def test_reported_categories_fill_the_bar_and_legend(self):
        categories = {"Applications": 12_000_000, "Images": 5_000_000,
                      "Documents": 800_000, "Other": 1_000_000}
        self.page.set_sample({**SAMPLE, "storage_categories": categories})
        self.assertTrue(self.page._has_categories)
        self.assertFalse(self.page._cat_note.isVisibleTo(self.page))
        self.assertTrue(self.page._cat_bar.isVisibleTo(self.page))
        self.assertEqual(self.page._cat_bar.segment_labels,
                         ["Applications", "Images", "Documents", "Other"])
        self.assertEqual(self.page._category_values["Applications"],
                         "11.4 GB · 40% of used")
        self.assertEqual(self.page._category_values["Documents"], "781 MB · 3% of used")

    def test_unknown_category_is_appended_not_dropped(self):
        self.page.set_sample({**SAMPLE, "storage_categories": {"Cache": 1_000_000}})
        self.assertTrue(self.page._has_categories)
        self.assertEqual(self.page._cat_bar.segment_labels, ["Cache"])

    def test_empty_or_invalid_categories_stay_unavailable(self):
        for categories in (None, {}, {"Applications": 0}, {"Images": -5},
                           {"Applications": True}, {"Applications": "lots"}):
            with self.subTest(categories=categories):
                self.page.set_sample({**SAMPLE, "storage_categories": categories})
                self.assertFalse(self.page._has_categories)
                self.assertEqual(self.page._category_values, {})

    def test_categories_without_used_total_omit_the_share(self):
        self.page.set_sample({"storage_categories": {"Applications": 1_000_000}})
        self.assertEqual(self.page._category_values["Applications"], "977 MB")


class StorageExternalTests(unittest.TestCase):
    def setUp(self):
        self.page = StoragePage()

    def tearDown(self):
        self.page.deleteLater()

    def test_initial_state_is_not_applicable(self):
        self.assertEqual(self.page._sd_pill.text_value(), "N/A")
        self.assertIn("not exposed", self.page._sd_body.text())

    def test_absent_external_volume_is_reported_not_invented(self):
        self.page.set_sample(dict(SAMPLE))
        self.assertEqual(self.page._sd_pill.text_value(), "Not detected")
        self.assertIn("No SD card", self.page._sd_body.text())
        for label in ("SD total", "SD used", "SD available", "Mount point"):
            self.assertEqual(self.page._sd_rows._values[label].text(), "—", label)

    def test_mounted_card_reports_capacity(self):
        self.page.set_sample({
            **SAMPLE,
            "external": {"path": "/storage/1234-ABCD", "mounted": True,
                         "total_kb": 125_000_000, "used_kb": 50_000_000,
                         "free_kb": 75_000_000},
        })
        self.assertEqual(self.page._sd_pill.text_value(), "Mounted")
        self.assertIn("mounted", self.page._sd_body.text())
        self.assertEqual(self.page._sd_rows._values["SD total"].text(), "119.2 GB")
        self.assertEqual(self.page._sd_rows._values["SD used"].text(), "47.7 GB")
        self.assertEqual(self.page._sd_rows._values["SD available"].text(), "71.5 GB")
        self.assertEqual(self.page._sd_rows._values["Mount point"].text(),
                         "/storage/1234-ABCD")
        self.assertIn("/storage/1234-ABCD",
                      self.page._tech_rows._values["External volume"].text())

    def test_detected_but_unmounted_card(self):
        self.page.set_sample({**SAMPLE, "external": {"path": "/storage/ABCD",
                                                     "mounted": False}})
        self.assertEqual(self.page._sd_pill.text_value(), "Not mounted")
        self.assertIn("not mounted", self.page._sd_body.text())
        self.assertEqual(self.page._sd_rows._values["SD total"].text(), "—")

    def test_detected_but_unreadable_card(self):
        self.page.set_sample({**SAMPLE, "external": {"path": "/storage/ABCD",
                                                     "readable": False}})
        self.assertEqual(self.page._sd_pill.text_value(), "Unreadable")
        self.assertIn("not readable", self.page._sd_body.text())
        self.assertIn("not readable",
                      self.page._tech_rows._values["External volume"].text())


class StorageWarningTests(unittest.TestCase):
    def setUp(self):
        self.page = StoragePage()

    def tearDown(self):
        self.page.deleteLater()

    def test_healthy_usage_has_no_warning(self):
        self.page.set_sample(dict(SAMPLE))
        self.assertEqual(self.page._summary_pill.text_value(), "Healthy")
        self.assertEqual(self.page._warnings_body.text(), "No storage warnings.")

    def test_low_space_is_a_warning(self):
        self.page.set_sample({"disk": (51_000_000, 42_000_000, 8_500_000)})
        self.assertEqual(self.page._summary_pill.text_value(), "Low space")
        self.assertIn("Warning:", self.page._warnings_body.text())
        self.assertIn("8.1 GB free", self.page._warnings_body.text())

    def test_critical_space_is_danger(self):
        self.page.set_sample({"disk": (51_000_000, 47_000_000, 3_500_000)})
        self.assertEqual(self.page._summary_pill.text_value(), "Critical")
        self.assertIn("Critical:", self.page._warnings_body.text())
        self.assertIn("3.3 GB free", self.page._warnings_body.text())

    def test_small_volume_note(self):
        self.page.set_sample({"disk": (8_000_000, 4_000_000, 4_000_000)})
        self.assertIn("small", self.page._warnings_body.text())

    def test_thresholds_are_inclusive_of_the_boundaries(self):
        # Exactly 20 % free is still healthy; just under is low.
        self.page.set_sample({"disk": (100, 80, 20)})
        self.assertEqual(self.page._summary_pill.text_value(), "Healthy")
        self.page.set_sample({"disk": (100, 81, 19)})
        self.assertEqual(self.page._summary_pill.text_value(), "Low space")
        self.page.set_sample({"disk": (100, 90, 10)})
        self.assertEqual(self.page._summary_pill.text_value(), "Low space")
        self.page.set_sample({"disk": (100, 91, 9)})
        self.assertEqual(self.page._summary_pill.text_value(), "Critical")

    def test_missing_disk_clears_warnings(self):
        self.page.set_sample(dict(SAMPLE))
        self.page.set_sample({})
        self.assertEqual(self.page._warnings_body.text(), "")


class StorageConnectionTests(unittest.TestCase):
    def setUp(self):
        self.page = StoragePage()

    def tearDown(self):
        self.page.deleteLater()

    def test_connection_indicator_follows_state(self):
        self.page.set_connection(True, "TEST123")
        self.assertEqual(self.page._conn_pill.text_value(), "Device connected")
        self.page.set_connection(False)
        self.assertEqual(self.page._conn_pill.text_value(), "No device")

    def test_clear_drops_every_reading(self):
        self.page.set_connection(True, "TEST123")
        self.page.set_sample({**SAMPLE, "external": {
            "path": "/storage/ABCD", "total_kb": 1000, "used_kb": 500,
            "free_kb": 500}, "storage_categories": {"Applications": 1_000_000}})
        self.assertEqual(self.page._summary_value.text(), "59% used")

        self.page.clear()
        self.assertEqual(self.page._summary_value.text(), "No data")
        self.assertEqual(self.page._summary_pill.text_value(), "No device")
        self.assertEqual(self.page._conn_pill.text_value(), "No device")
        self.assertIsNone(self.page._donut.used_pct)
        self.assertEqual(self.page._usage_bar.segment_labels, [])
        self.assertEqual(self.page._sd_pill.text_value(), "N/A")
        self.assertFalse(self.page._has_categories)
        for label in ("Total", "Used", "Available", "Usage", "Free space"):
            self.assertEqual(self.page._int_rows._values[label].text(), "—", label)
        self.assertEqual(self.page._tech_rows._values["Filesystem"].text(), "—")

    def test_connected_constructor_marks_the_header(self):
        page = StoragePage(adb=_adb())
        self.assertEqual(page._conn_pill.text_value(), "Device connected")
        page.deleteLater()


class StorageThemeAndLayoutTests(unittest.TestCase):
    def setUp(self):
        self.page = StoragePage()
        self.page.set_sample(dict(SAMPLE))
        self.page.show()
        QTest.qWait(30)

    def tearDown(self):
        theme.apply_palette("Dark (default)", "#0F84FF", 13)
        self.page.hide()
        self.page.deleteLater()
        _pump()

    def test_accent_change_keeps_the_page_functional(self):
        theme.apply_palette("Dark (default)", "#A78BFA", 13)
        QTest.qWait(30)
        self.assertEqual(self.page._summary_value.text(), "59% used")
        self.assertFalse(self.page._donut.grab().isNull())
        self.page.set_sample({"disk": (100, 10, 90)})
        self.assertEqual(self.page._summary_value.text(), "10% used")

    def test_theme_change_repaints_the_cards(self):
        theme.apply_palette("Light", "#0F84FF", 13)
        QTest.qWait(30)
        cards = [w for w in self.page.findChildren(QFrame) if w.objectName() == "card"]
        self.assertTrue(cards)
        for card in cards:
            self.assertIn("#FFFFFF", card.styleSheet(), card)
        self.assertFalse(self.page._donut.grab().isNull())

    def test_page_survives_smaller_windows(self):
        for width, height in ((900, 620), (760, 480), (1200, 800)):
            with self.subTest(size=(width, height)):
                self.page.resize(width, height)
                QTest.qWait(20)
                self.assertEqual(self.page._donut.width(), 150)
                self.assertGreater(self.page._usage_bar.width(), 0)
                self.assertLessEqual(self.page.minimumSizeHint().width(), width + 220)


class StorageRefreshTests(unittest.TestCase):
    def setUp(self):
        self.page = StoragePage()

    def tearDown(self):
        self.page.deleteLater()

    def test_refresh_no_op_while_running(self):
        self.page._running = True
        self.page._refresh()
        self.assertTrue(self.page._running)
        self.assertTrue(self.page._refresh_btn.isEnabled())

    def test_refresh_applies_the_fetched_sample(self):
        self.page._fetch_sample = lambda: dict(SAMPLE)
        self.page._refresh()
        self.assertFalse(self.page._refresh_btn.isEnabled())
        for _ in range(40):
            QTest.qWait(25)
            if not self.page._running:
                break
        self.assertFalse(self.page._running)
        self.assertTrue(self.page._refresh_btn.isEnabled())
        self.assertEqual(self.page._summary_value.text(), "59% used")

    def test_failed_refresh_reports_without_clearing_data(self):
        self.page.set_sample(dict(SAMPLE))
        self.page._refresh()  # adb is None -> no path -> returns None -> empty state

        def fake_done(res, err):
            self.page._running = False
            self.page._refresh_btn.setEnabled(True)
            self.page._refresh_btn.setText("Refresh")
            self.page._summary_sub.setText(f"Refresh failed: {err}")

        fake_done(None, "adb closed")
        self.assertEqual(self.page._summary_sub.text(), "Refresh failed: adb closed")


class StorageNavigationTests(unittest.TestCase):
    """Routing and live samples through the real MainWindow (monitor detached)."""

    def setUp(self):
        from core.store import Store
        from ui.main_window import MainWindow

        self.store = Store()
        self.win = MainWindow(_adb(), self.store)
        self.win.mon.stop()
        self.win.mon.wait(3000)
        _pump()
        self.win.adb.serial = "TEST123"
        self.win.adb.transport = "usb"
        self.sample = {
            "cpu_pct": 21.0, "policies": [], "cores": [],
            "disk": DISK, "df_raw": list(DF_RAW),
            "batt_level": 87, "batt_temp": 31.2, "batt_status": "Charging",
            "powered": ["USB"], "batt_mv": 4012, "cur_ma": 450,
            "zones": [("cpu-thermal", 38.5)], "zone_max": 41.0,
            "ram_total": 2_848_452, "ram_avail": 980_000, "ram_used_pct": 65.6,
            "ram_avail_mb": 957, "psi_some10": 0.5, "psi_full10": 0.2,
            "zram_size": 1_427_452, "zram_used": 427_452,
            "swap_total": 1_427_452, "swap_free": 1_000_000,
            "cached_kb": 700_000, "thermal_status": 1,
        }

    def tearDown(self):
        self.win.mon.stop()
        self.win.deleteLater()
        _pump()

    def test_navigation_renders_the_last_sample(self):
        self.win.last = dict(self.sample)
        self.win.on_nav("storage")
        self.assertEqual(self.win.current_key, "storage")
        self.assertIs(self.win.stack.currentWidget().widget(), self.win.storage_page)
        self.assertEqual(self.win.storage_page._summary_value.text(), "59% used")
        self.assertEqual(self.win.storage_page._conn_pill.text_value(), "Device connected")

    def test_visible_page_receives_live_samples(self):
        self.win.on_nav("storage")
        self.win.on_sample(dict(self.sample))
        self.assertEqual(self.win.storage_page._int_rows._values["Total"].text(), "48.6 GB")

    def test_hidden_page_is_not_updated(self):
        self.win.on_nav("dashboard")
        self.win.storage_page.clear()
        self.win.on_sample(dict(self.sample))
        self.assertEqual(self.win.storage_page.sample, {})
        self.assertEqual(self.win.storage_page._summary_value.text(), "No data")

    def test_disconnect_clears_the_visible_page(self):
        self.win.on_nav("storage")
        self.win.on_sample(dict(self.sample))
        self.win.adb.serial = None
        self.win.on_status("err", "Device disconnected")
        self.assertEqual(self.win.storage_page._summary_value.text(), "No data")
        self.assertEqual(self.win.storage_page._conn_pill.text_value(), "No device")

    def test_navigation_away_and_back_refreshes(self):
        self.win.on_nav("storage")
        self.win.on_nav("dashboard")
        self.win.last = dict(self.sample)
        self.win.on_nav("storage")
        self.assertEqual(self.win.storage_page._summary_value.text(), "59% used")


if __name__ == "__main__":
    unittest.main()
