"""Battery page UI behaviour (redesigned page), offscreen with fixtures only.

Covers the new sections (gauge, condition scale, warnings, technical list),
connected/disconnected states, missing sensors, theme changes, resizing and
navigation away/back. No device is contacted and no user config is touched.
"""
from __future__ import annotations

import os
import unittest
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from ui import theme  # noqa: E402
from ui.pages.battery import BatteryPage  # noqa: E402

APP = QApplication.instance() or QApplication([])

SAMPLE = {
    "batt_level": 87,
    "batt_temp": 31.2,
    "batt_status": "Charging",
    "batt_mv": 4012,
    "cur_ma": 450,
    "thermal_status": 1,
    "zones": [("cpu-thermal", 38.5), ("gpu", 41.0)],
    "powered": ["USB"],
}

# Everything MainWindow.on_sample reads, for the navigation/live-push test.
FULL_SAMPLE = dict(
    SAMPLE,
    cpu_pct=42.0, policies=[], cores=[],
    ram_total=2_800_000, ram_avail=1_000_000, ram_used_pct=64.3,
    cached_kb=0, zram_used=0, zram_size=0, swap_total=0, swap_free=0,
    psi_some10=0.5, psi_full10=0.0,
    disk=(51_000_000, 30_000_000, 20_500_000), zone_max=41.0,
)


def _adb(serial="TEST123"):
    adb = MagicMock()
    adb.serial = serial
    adb.transport = "usb"
    adb.sh.return_value = MagicMock(out="", ok=False, rc=1)
    return adb


class BatteryLayoutTests(unittest.TestCase):
    def setUp(self):
        self.page = BatteryPage()
        self.addCleanup(self.page.deleteLater)

    def tearDown(self):
        self.page.close()

    def test_gauge_tracks_charge_level(self):
        self.page.set_sample(dict(SAMPLE))
        self.assertEqual(self.page._gauge.level, 87)
        self.page.set_sample({})
        self.assertIsNone(self.page._gauge.level)

    def test_overview_facts(self):
        self.page.set_sample(dict(SAMPLE))
        self.assertEqual(self.page._fact_voltage.text(), "4.01 V")
        self.assertEqual(self.page._fact_temp.text(), "31.2 °C")
        self.assertEqual(self.page._fact_current.text(), "450 mA")

    def test_missing_facts_stay_unavailable(self):
        self.page.set_sample(dict(SAMPLE, batt_mv=None, cur_ma=None, batt_temp=None))
        self.assertEqual(self.page._fact_voltage.text(), "—")
        self.assertEqual(self.page._fact_current.text(), "—")
        self.assertEqual(self.page._fact_temp.text(), "—")

    def test_statistics_include_thermal_status(self):
        self.page.set_sample(dict(SAMPLE))
        self.assertEqual(self.page._rows._values["Thermal status"].text(), "Light (1)")
        self.assertEqual(self.page._rows._values["Charge level"].text(), "87%")

    def test_technical_information_lists_raw_values(self):
        self.page.set_sample(dict(SAMPLE))
        values = self.page._rows._values
        self.assertEqual(values["Reported level"].text(), "87")
        self.assertEqual(values["Reported voltage"].text(), "4012 mV")
        self.assertEqual(values["Reported current"].text(), "450 mA")
        self.assertEqual(values["Thermal status code"].text(), "Light (1)")
        self.assertEqual(values["Hottest zone"].text(), "gpu 41 °C")
        self.assertEqual(values["Zones reported"].text(), "2")

    def test_technical_values_are_blank_when_unavailable(self):
        self.page.set_sample({})
        values = self.page._rows._values
        self.assertEqual(values["Reported level"].text(), "—")
        self.assertEqual(values["Hottest zone"].text(), "—")
        self.assertEqual(values["Zones reported"].text(), "—")

    def test_charging_state_pill(self):
        self.page.set_sample(dict(SAMPLE))
        self.assertEqual(self.page._charge_pill.text_value(), "Charging")
        self.page.set_sample(dict(SAMPLE, batt_status="Discharging", powered=[]))
        self.assertEqual(self.page._charge_pill.text_value(), "Discharging")
        self.page.set_sample(dict(SAMPLE, batt_status=None))
        self.assertEqual(self.page._charge_pill.text_value(), "Status unavailable")


class BatteryConditionTests(unittest.TestCase):
    def setUp(self):
        self.page = BatteryPage()
        self.addCleanup(self.page.deleteLater)

    def tearDown(self):
        self.page.close()

    def test_temperature_scale_receives_the_reading(self):
        self.page.set_sample(dict(SAMPLE))
        self.assertEqual(self.page._temp_scale.temp, 31.2)
        self.page.set_sample(dict(SAMPLE, batt_temp=None))
        self.assertIsNone(self.page._temp_scale.temp)

    def test_healthy_reading_produces_no_warnings(self):
        self.page.set_sample(dict(SAMPLE))
        tones = {tone for tone, _ in self.page._warnings}
        self.assertEqual(tones, {"success"})

    def test_low_charge_is_a_warning(self):
        self.page.set_sample(dict(SAMPLE, batt_level=15))
        self.assertTrue(any(tone == "warning" and "Charge level is low" in text
                            for tone, text in self.page._warnings))

    def test_critical_charge_is_danger(self):
        self.page.set_sample(dict(SAMPLE, batt_level=5))
        self.assertTrue(any(tone == "danger" and "critically low" in text
                            for tone, text in self.page._warnings))

    def test_hot_battery_is_danger(self):
        self.page.set_sample(dict(SAMPLE, batt_temp=46.0))
        self.assertTrue(any(tone == "danger" and "critically high" in text
                            for tone, text in self.page._warnings))

    def test_warm_battery_is_warning(self):
        self.page.set_sample(dict(SAMPLE, batt_temp=41.0))
        self.assertTrue(any(tone == "warning" and "elevated" in text
                            for tone, text in self.page._warnings))

    def test_severe_thermal_status_is_danger(self):
        self.page.set_sample(dict(SAMPLE, thermal_status=3))
        self.assertTrue(any(tone == "danger" and "Thermal throttling" in text
                            for tone, text in self.page._warnings))

    def test_missing_sensors_are_distinct_from_healthy(self):
        self.page.set_sample(dict(SAMPLE, batt_temp=None, thermal_status=None))
        tones = {tone for tone, _ in self.page._warnings}
        self.assertEqual(tones, {"muted"})
        messages = " ".join(text for _, text in self.page._warnings)
        self.assertIn("temperature was not reported", messages)
        self.assertIn("Thermal status was not reported", messages)


class BatteryConnectionTests(unittest.TestCase):
    def setUp(self):
        self.page = BatteryPage()
        self.addCleanup(self.page.deleteLater)

    def tearDown(self):
        self.page.close()

    def test_connection_indicator_follows_state(self):
        self.assertEqual(self.page._conn_pill.text_value(), "No device")
        self.page.set_connection(True, "TEST123")
        self.assertEqual(self.page._conn_pill.text_value(), "Device connected")
        self.assertEqual(self.page._conn_pill._tone, "success")
        self.page.set_connection(False)
        self.assertEqual(self.page._conn_pill.text_value(), "No device")

    def test_clear_drops_readings_and_marks_disconnected(self):
        self.page.set_sample(dict(SAMPLE))
        self.page.set_connection(True)
        self.assertEqual(self.page._summary_value.text(), "87% · 31.2 °C · Charging")

        self.page.clear()

        self.assertEqual(self.page.sample, {})
        self.assertEqual(self.page._summary_value.text(), "No data")
        self.assertIsNone(self.page._gauge.level)
        self.assertEqual(self.page._rows._values["Charge level"].text(), "—")
        self.assertEqual(self.page._conn_pill.text_value(), "No device")
        self.assertIsNone(self.page._temp_scale.temp)

    def test_constructor_detects_a_connected_adb(self):
        page = BatteryPage(adb=_adb())
        self.addCleanup(page.deleteLater)
        self.assertEqual(page._conn_pill.text_value(), "Device connected")


class BatteryThemeAndLayoutTests(unittest.TestCase):
    def setUp(self):
        theme.apply_palette("Dark (default)", "#0F84FF", 13)
        self.page = BatteryPage()
        self.addCleanup(self.page.deleteLater)

    def tearDown(self):
        self.page.close()
        theme.apply_palette("Dark (default)", "#0F84FF", 13)
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_theme_change_repaints_gauge_and_cards(self):
        self.page.set_sample(dict(SAMPLE))
        self.page.show()
        QTest.qWait(60)

        theme.apply_palette("Light", "#A78BFA", 13)

        cards = [w for w in self.page.findChildren(QWidget)
                 if w.objectName() == "card"]
        self.assertTrue(cards, "the page should still have cards")
        self.assertTrue(any("#FFFFFF" in c.styleSheet() for c in cards))
        pixmap = self.page.grab()
        self.assertFalse(pixmap.isNull())
        # The reading is unchanged by a theme switch.
        self.assertEqual(self.page._gauge.level, 87)
        self.assertEqual(self.page._summary_value.text(), "87% · 31.2 °C · Charging")

    def test_accent_change_keeps_page_functional(self):
        self.page.set_sample(dict(SAMPLE))
        self.page.show()
        QTest.qWait(40)
        theme.apply_palette("Dark (default)", "#3BD68B", 13)
        self.assertEqual(self.page._summary_pill.text_value(), "Normal")
        self.assertFalse(self.page.grab().isNull())

    def test_page_survives_narrow_and_short_sizes(self):
        self.page.set_sample(dict(SAMPLE))
        self.page.show()
        for width, height in ((720, 1200), (1240, 640), (980, 900)):
            with self.subTest(size=(width, height)):
                self.page.resize(width, height)
                QTest.qWait(30)
                self.assertFalse(self.page.grab().isNull())
                self.assertEqual(self.page._gauge.width(), 146)


class BatteryNavigationTests(unittest.TestCase):
    def setUp(self):
        from core.store import Store
        from ui.main_window import MainWindow

        self.win = MainWindow(_adb(), Store())
        # Detach the monitor so its own "no device" status cannot race the
        # assertions below; the page's reaction to status signals is tested
        # explicitly with on_status().
        self.win.mon.stop()
        self.win.mon.wait(3000)
        APP.processEvents()
        self.win.adb.serial = "TEST123"
        self.win.adb.transport = "usb"
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        try:
            self.win.mon.stop()
        finally:
            self.win.close()
            self.win.deleteLater()
            APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_live_sample_reaches_the_open_page(self):
        self.win.on_nav("battery")
        self.win.on_sample(dict(FULL_SAMPLE))
        self.assertEqual(self.win.battery_page._summary_value.text(),
                         "87% · 31.2 °C · Charging")

    def test_navigation_away_and_back_keeps_the_page_working(self):
        self.win.on_nav("battery")
        self.win.on_sample(dict(FULL_SAMPLE, batt_level=64))
        self.assertIn("64%", self.win.battery_page._summary_value.text())

        self.win.on_nav("storage")
        self.win.on_nav("battery")

        self.assertEqual(self.win.current_key, "battery")
        self.assertEqual(self.win.battery_page._conn_pill.text_value(), "Device connected")
        self.assertIn("64%", self.win.battery_page._summary_value.text())
        self.assertEqual(self.win.battery_page._gauge.level, 64)

    def test_disconnect_clears_the_page(self):
        self.win.on_nav("battery")
        self.win.on_sample(dict(FULL_SAMPLE))
        self.win.on_status("err", "No device: connect the phone")

        self.assertEqual(self.win.battery_page._summary_value.text(), "No data")
        self.assertEqual(self.win.battery_page._conn_pill.text_value(), "No device")
        self.assertIsNone(self.win.battery_page._gauge.level)

    def test_disconnected_window_does_not_show_a_device(self):
        from core.store import Store
        from ui.main_window import MainWindow

        win = MainWindow(_adb(serial=None), Store())
        self.addCleanup(win.deleteLater)
        win.on_nav("battery")
        self.assertEqual(win.battery_page._conn_pill.text_value(), "No device")
        win.mon.stop()


if __name__ == "__main__":
    unittest.main()
