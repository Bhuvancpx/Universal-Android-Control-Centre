"""Dashboard widget behaviour, driven by fixtures. Never contacts a device.

The widgets are built on Qt's offscreen platform plugin, so the suite runs in a
terminal without a visible window.
"""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from ui.main_window import NAV_GROUPS, PAGE_TITLES  # noqa: E402
from ui.pages.dashboard import DashboardPage  # noqa: E402
from ui.widgets import Spark  # noqa: E402

APP = QApplication.instance() or QApplication([])

SAMPLE = dict(batt_level=87, batt_temp=31.2, batt_status="Charging",
              thermal_status=1, psi_some10=0.5, cpu_pct=42.0, policies=[],
              ram_total=2_800_000, ram_avail=1_000_000, ram_used_pct=64.3,
              disk=(51_000_000, 30_000_000, 20_500_000))


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.page = DashboardPage()

    def tearDown(self):
        self.page.deleteLater()

    def test_sample_updates_every_metric(self):
        self.page.set_link(True, "Connected: ABC123", "ABC123")
        self.page.update_sample(dict(SAMPLE))
        self.assertEqual(self.page.card_battery.value.text(), "87%")
        self.assertIn("°C", self.page.card_battery.footer.text())
        self.assertIn("GB", self.page.card_memory.value.text())
        self.assertIn("GB", self.page.card_storage.value.text())
        self.assertEqual(self.page.cpu_value.text(), "42%")
        self.assertEqual(self.page.ring.score, 100)
        self.assertEqual(self.page.health_pill.text_value(), "All systems normal")
        self.assertTrue(self.page.card_memory.meter.isVisibleTo(self.page))

    def test_connected_without_readings_shows_no_score(self):
        self.page.set_link(True, "Connected: ABC123", "ABC123")
        self.page.update_sample({})
        self.assertIsNone(self.page.ring.score)
        self.assertEqual(self.page.health_pill.text_value(), "Not enough data")
        self.assertEqual(self.page.check_rows["battery"].value.text(), "N/A")
        self.assertEqual(self.page.card_battery.value.text(), "—")

    def test_disconnect_clears_values_meters_and_colours(self):
        self.page.set_link(True, "Connected: ABC123", "ABC123")
        self.page.update_sample(dict(SAMPLE, batt_level=4, batt_temp=51.0))
        self.assertEqual(self.page.card_battery.tone, "#F26D6D")   # DANGER while low

        self.page.set_link(False, "No device: connect the phone with USB debugging on", None)

        for card in (self.page.card_battery, self.page.card_memory,
                     self.page.card_storage, self.page.card_link):
            self.assertEqual(card.value.text(), "—")
            self.assertTrue(card.meter.isHidden())
            self.assertTrue(card.badge.isHidden())
            self.assertEqual(card.tone, card.base_tone, "warning colour survived a disconnect")
        self.assertEqual(self.page.cpu_value.text(), "—")
        self.assertEqual(self.page.cpu_sub.text(), "No device data")
        self.assertEqual(len(self.page.spark.d), 0)
        self.assertIsNone(self.page.ring.score)
        self.assertEqual(self.page.health_pill.text_value(), "Waiting for data")
        self.assertIn("Waiting", self.page.health_footer.text())
        self.assertEqual(self.page.net_pill.text_value(), "Offline")
        self.assertEqual(self.page.net_value.text(), "No session")

    def test_connection_card_claims_no_percentage_or_quality(self):
        self.page.set_link(True, "Connected: ABC123", "ABC123")
        self.assertTrue(self.page.card_link.meter.isHidden(), "connection card drew a meter")
        self.assertEqual(self.page.net_pill.text_value(), "Connected")
        self.assertNotIn("Stable", self.page.net_pill.text_value())

    def test_missing_temperature_is_reported_as_missing(self):
        self.page.set_link(True, "Connected: ABC123", "ABC123")
        self.page.update_sample(dict(SAMPLE, batt_temp=None))
        self.assertEqual(self.page.check_rows["battery"].value.text(), "Level only")

    def test_missing_cpu_sample_keeps_the_text_empty(self):
        self.page.set_link(True, "Connected: ABC123", "ABC123")
        self.page.update_sample(dict(SAMPLE, cpu_pct=None))
        self.assertEqual(self.page.cpu_value.text(), "—")
        self.assertEqual(self.page.spark.d[-1], None)


class SparkTests(unittest.TestCase):
    def test_none_is_a_gap_not_zero(self):
        s = Spark(n=10)
        s.push(40)
        s.push(None)
        s.push(60)
        self.assertEqual(list(s.d), [40, None, 60])
        s.grab()          # painting with a gap must not fail
        self.assertEqual(len(s.d), 3)

    def test_clear_empties_the_history(self):
        s = Spark(n=10)
        s.push(40)
        s.clear()
        self.assertEqual(len(s.d), 0)
        s.grab()


class NavRouteTests(unittest.TestCase):
    def test_every_enabled_route_has_a_page(self):
        keys = [k for _, entries in NAV_GROUPS for k, *_ in entries]
        self.assertEqual(len(keys), len(set(keys)), "duplicate navigation key")
        enabled = [k for _, entries in NAV_GROUPS for k, _, _, e, *_ in entries if e]
        self.assertEqual(set(enabled), set(PAGE_TITLES))

    def test_every_page_title_has_a_route(self):
        enabled = {k for _, entries in NAV_GROUPS for k, _, _, e, *_ in entries if e}
        self.assertEqual(set(PAGE_TITLES) - enabled, set())

    def test_disabled_routes_explain_themselves(self):
        for _, entries in NAV_GROUPS:
            for key, label, shape, enabled, *rest in entries:
                self.assertTrue(key and label and shape)
                if not enabled:
                    self.assertTrue(rest and rest[0], f"{key} is disabled without a tooltip")

    def test_page_titles_are_title_and_subtitle(self):
        for key, value in PAGE_TITLES.items():
            self.assertEqual(len(value), 2, key)
            self.assertTrue(value[0] and value[1], key)


if __name__ == "__main__":
    unittest.main()
