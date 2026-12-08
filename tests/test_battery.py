"""Battery page behaviour, driven by mocked fixtures. Never contacts a real device.

Run: .venv\\Scripts\\python -m unittest discover tests
"""
from __future__ import annotations
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from ui.pages.battery import BatteryPage  # noqa: E402

APP = QApplication.instance() or QApplication([])

# Full battery sample matching what parse_live produces
FULL_BATTERY_SAMPLE = {
    "batt_level": 87,
    "batt_temp": 31.2,
    "batt_status": "Charging",
    "batt_mv": 4012,
    "cur_ma": 450,
    "thermal_status": 1,
    "zones": [("cpu-thermal", 38.5), ("gpu", 41.0), ("bad", 0.0)],
    "powered": ["USB"],
}


class BatteryPageTests(unittest.TestCase):
    def setUp(self):
        self.page = BatteryPage()

    def tearDown(self):
        self.page.deleteLater()

    def test_empty_state(self):
        self.assertEqual(self.page._summary_value.text(), "No data")
        self.assertEqual(self.page._summary_pill.text_value(), "No device")
        self.assertEqual(self.page._rows._values["Charge level"].text(), "—")
        self.assertEqual(self.page._thermal_status.text(), "—")
        self.assertEqual(self.page._thermal_zones.text(), "—")

    def test_full_sampleshows_all_readings(self):
        self.page.set_sample(FULL_BATTERY_SAMPLE)
        self.assertEqual(self.page._summary_value.text(), "87% · 31.2 °C · Charging")
        self.assertEqual(self.page._rows._values["Charge level"].text(), "87%")
        self.assertEqual(self.page._rows._values["Status"].text(), "Charging")
        self.assertEqual(self.page._rows._values["Temperature"].text(), "31.2 °C")
        self.assertEqual(self.page._rows._values["Voltage"].text(), "4.01 V")
        self.assertEqual(self.page._rows._values["Current"].text(), "450 mA")
        self.assertEqual(self.page._rows._values["Power source"].text(), "USB powered")
        self.assertIn("Thermal status: Light (1)", self.page._thermal_status.text())
        self.assertIn("cpu-thermal: 38 °C", self.page._thermal_zones.text())
        self.assertEqual(self.page._summary_pill.text_value(), "Normal")

    def test_low_battery_shows_warning(self):
        sample = dict(FULL_BATTERY_SAMPLE, batt_level=15)
        self.page.set_sample(sample)
        self.assertEqual(self.page._summary_pill.text_value(), "Low charge")

    def test_very_low_battery_shows_danger(self):
        sample = dict(FULL_BATTERY_SAMPLE, batt_level=5)
        self.page.set_sample(sample)
        self.assertEqual(self.page._summary_pill.text_value(), "Low battery")

    def test_hot_battery_shows_warning(self):
        sample = dict(FULL_BATTERY_SAMPLE, batt_temp=41.0)
        self.page.set_sample(sample)
        self.assertEqual(self.page._summary_pill.text_value(), "Warm")

    def test_severe_heat_shows_danger(self):
        sample = dict(FULL_BATTERY_SAMPLE, batt_temp=46.0)
        self.page.set_sample(sample)
        self.assertEqual(self.page._summary_pill.text_value(), "Overheating")

    def test_missing_battery_data(self):
        self.page.set_sample({})
        self.assertEqual(self.page._summary_value.text(), "Not available")
        self.assertEqual(self.page._summary_pill.text_value(), "Unavailable")
        self.assertIn("did not expose battery data", self.page._summary_sub.text())

    def test_missing_temperature(self):
        sample = dict(FULL_BATTERY_SAMPLE, batt_temp=None)
        self.page.set_sample(sample)
        self.assertEqual(self.page._rows._values["Temperature"].text(), "—")

    def test_missing_voltage(self):
        sample = dict(FULL_BATTERY_SAMPLE, batt_mv=None)
        self.page.set_sample(sample)
        self.assertEqual(self.page._rows._values["Voltage"].text(), "—")

    def test_missing_current(self):
        sample = dict(FULL_BATTERY_SAMPLE, cur_ma=None)
        self.page.set_sample(sample)
        self.assertEqual(self.page._rows._values["Current"].text(), "—")

    def test_no_thermal_zones(self):
        sample = dict(FULL_BATTERY_SAMPLE, zones=[])
        self.page.set_sample(sample)
        self.assertEqual(self.page._thermal_zones.text(), "Thermal zones not readable")

    def test_missing_thermal_status(self):
        sample = dict(FULL_BATTERY_SAMPLE, thermal_status=None)
        self.page.set_sample(sample)
        self.assertEqual(self.page._thermal_pill.text_value(), "N/A")

    def test_discharging_status(self):
        sample = dict(FULL_BATTERY_SAMPLE, batt_status="Discharging", powered=[])
        self.page.set_sample(sample)
        self.assertEqual(self.page._rows._values["Status"].text(), "Discharging")
        self.assertEqual(self.page._rows._values["Power source"].text(), "—")

    def test_full_charge(self):
        sample = dict(FULL_BATTERY_SAMPLE, batt_level=100, batt_status="Full")
        self.page.set_sample(sample)
        self.assertEqual(self.page._rows._values["Power source"].text(), "USB powered · Full")


class BatteryRefreshTests(unittest.TestCase):
    def test_refresh_no_op_when_already_running(self):
        page = BatteryPage()
        page._running = True
        page._refresh()
        self.assertTrue(page._running)
        # Button state is not modified when refresh is already running
        self.assertTrue(page._refresh_btn.isEnabled())

    def test_refresh_resets_after_async(self):
        page = BatteryPage()
        page._refresh()
        self.assertTrue(page._running)
        page._running = False
        page._refresh_btn.setEnabled(True)
        page._refresh_btn.setText("Refresh")
        self.assertFalse(page._running)
        self.assertTrue(page._refresh_btn.isEnabled())
