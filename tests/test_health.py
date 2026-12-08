"""Health scoring: thresholds, N/A handling and the "no readings" rules.

Pure fixtures - no Qt, no ADB, no device.
"""
import unittest

from core import health as H


def sample(**kw):
    """A fully readable device sample, overridable per test."""
    base = dict(batt_level=87, batt_temp=31.2, thermal_status=1, psi_some10=0.5,
                disk=(51_000_000, 30_000_000, 20_500_000))
    base.update(kw)
    return base


def disk_with_free_ratio(free):
    """1000 kB /data with `free` kB available."""
    return (1000, 1000 - free, free)


class NoReadingsTests(unittest.TestCase):
    def test_disconnected_has_no_score(self):
        h = H.evaluate(sample(), False)
        self.assertIsNone(h.score)
        self.assertEqual(h.verdict, "muted")
        self.assertTrue(all(c.state == H.UNAVAILABLE for c in h.checks))

    def test_connected_without_any_reading_is_not_100(self):
        h = H.evaluate({}, True)
        self.assertIsNone(h.score)
        self.assertEqual(h.verdict_text, "Not enough data")
        self.assertEqual(h.available, 0)

    def test_one_reading_is_not_enough_for_a_score(self):
        h = H.evaluate(sample(thermal_status=None, psi_some10=None, disk=None), True)
        self.assertEqual(h.available, 1)
        self.assertIsNone(h.score)

    def test_two_readings_are_enough(self):
        h = H.evaluate(sample(thermal_status=None, psi_some10=None), True)
        self.assertEqual(h.available, 2)
        self.assertEqual(h.score, 100)

    def test_unavailable_rows_are_not_counted_as_passing(self):
        h = H.evaluate(sample(disk=None), True)
        storage = h.get("storage")
        self.assertEqual(storage.state, H.UNAVAILABLE)
        self.assertIn("4 passing", h.footer)      # 5 rows, 1 of them unreadable
        self.assertIn("1 unavailable", h.footer)
        self.assertNotIn("5 passing", h.footer)

    def test_all_unreadable_rows_say_na(self):
        h = H.evaluate(sample(batt_level=None, batt_temp=None, thermal_status=None,
                              psi_some10=None, disk=None), True)
        for key in ("battery", "thermal", "memory", "storage"):
            self.assertEqual(h.get(key).text, "N/A")


class BatteryTests(unittest.TestCase):
    def test_missing_temperature_does_not_read_as_cool(self):
        c = H.battery_check(87, None)
        self.assertEqual(c.state, H.PASS)
        self.assertEqual(c.text, "Level only")
        self.assertEqual(c.penalty, 0)

    def test_missing_level_does_not_read_as_full(self):
        c = H.battery_check(None, 31.2)
        self.assertEqual(c.text, "Temp only")
        self.assertEqual(c.penalty, 0)

    def test_no_battery_data(self):
        c = H.battery_check(None, None)
        self.assertEqual((c.state, c.text, c.penalty), (H.UNAVAILABLE, "N/A", 0))

    def test_charge_level_boundaries(self):
        for level, state, penalty in ((100, H.PASS, 0), (20, H.PASS, 0), (19, H.WARN, 10),
                                      (10, H.WARN, 10), (9, H.FAIL, 25), (0, H.FAIL, 25)):
            with self.subTest(level=level):
                c = H.battery_check(level, 31.0)
                self.assertEqual((c.state, c.penalty), (state, penalty))

    def test_temperature_boundaries(self):
        for temp, state, penalty in ((25.0, H.PASS, 0), (40.0, H.PASS, 0), (40.1, H.WARN, 10),
                                     (45.0, H.WARN, 10), (45.1, H.FAIL, 25), (52.0, H.FAIL, 25)):
            with self.subTest(temp=temp):
                c = H.battery_check(87, temp)
                self.assertEqual((c.state, c.penalty), (state, penalty))

    def test_both_signals_worst_one_wins(self):
        c = H.battery_check(5, 50.0)          # low charge and hot
        self.assertEqual((c.state, c.penalty), (H.FAIL, 25))
        self.assertEqual(c.text, "Low")


class ThermalTests(unittest.TestCase):
    def test_boundaries(self):
        for status, state, penalty in ((0, H.PASS, 0), (1, H.PASS, 0), (2, H.WARN, 12),
                                       (3, H.FAIL, 25), (6, H.FAIL, 25)):
            with self.subTest(status=status):
                c = H.thermal_check(status)
                self.assertEqual((c.state, c.penalty), (state, penalty))

    def test_missing_status_is_unavailable(self):
        self.assertEqual(H.thermal_check(None).state, H.UNAVAILABLE)


class MemoryTests(unittest.TestCase):
    def test_boundaries(self):
        for psi, state, penalty in ((0.0, H.PASS, 0), (0.99, H.PASS, 0), (1.0, H.WARN, 10),
                                    (4.99, H.WARN, 10), (5.0, H.FAIL, 20), (12.0, H.FAIL, 20)):
            with self.subTest(psi=psi):
                c = H.memory_check(psi)
                self.assertEqual((c.state, c.penalty), (state, penalty))

    def test_missing_psi_is_unavailable(self):
        self.assertEqual(H.memory_check(None).state, H.UNAVAILABLE)


class StorageTests(unittest.TestCase):
    def test_free_ratio_boundaries(self):
        for free, state, penalty in ((0.50, H.PASS, 0), (0.21, H.PASS, 0), (0.20, H.WARN, 10),
                                     (0.11, H.WARN, 10), (0.10, H.FAIL, 25), (0.01, H.FAIL, 25)):
            with self.subTest(free=free):
                c = H.storage_check(disk_with_free_ratio(int(free * 1000)))
                self.assertEqual((c.state, c.penalty), (state, penalty))

    def test_unreadable_disk_is_unavailable(self):
        self.assertEqual(H.storage_check(None).state, H.UNAVAILABLE)
        self.assertEqual(H.storage_check((0, 0, 0)).state, H.UNAVAILABLE)


class ScoreTests(unittest.TestCase):
    def test_clean_device_scores_100(self):
        h = H.evaluate(sample(), True)
        self.assertEqual(h.score, 100)
        self.assertEqual(h.verdict, "success")
        self.assertEqual(h.verdict_text, "All systems normal")

    def test_penalties_are_summed(self):
        h = H.evaluate(sample(batt_level=19, thermal_status=2, psi_some10=2.0,
                              disk=disk_with_free_ratio(150)), True)
        self.assertEqual(h.penalty, 42)          # 10 + 12 + 10 + 10
        self.assertEqual(h.score, 58)
        self.assertEqual(h.verdict, "warning")

    def test_worst_case_score(self):
        # 25 (battery) + 25 (thermal) + 20 (memory) + 25 (storage) = 95
        h = H.evaluate(sample(batt_level=1, batt_temp=55, thermal_status=5,
                              psi_some10=20.0, disk=disk_with_free_ratio(5)), True)
        self.assertEqual(h.penalty, 95)
        self.assertEqual(h.score, 5)
        self.assertEqual(h.verdict, "danger")

    def test_partial_data_says_so_without_a_danger_pill(self):
        h = H.evaluate(sample(psi_some10=None), True)
        self.assertEqual(h.score, 100)
        self.assertEqual(h.verdict, "muted")
        self.assertEqual(h.verdict_text, "Partial readings")


if __name__ == "__main__":
    unittest.main()
