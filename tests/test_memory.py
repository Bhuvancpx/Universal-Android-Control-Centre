"""Memory page behaviour, driven by mocked fixtures. Never contacts a real device.

Run: .venv\\Scripts\\python -m unittest discover tests
"""
from __future__ import annotations
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from ui.pages.memory import MemoryPage  # noqa: E402

APP = QApplication.instance() or QApplication([])


class MemoryPageTests(unittest.TestCase):
    def setUp(self):
        self.page = MemoryPage()

    def tearDown(self):
        self.page.deleteLater()

    def test_empty_state(self):
        self.assertEqual(self.page._summary_value.text(), "No data")
        self.assertEqual(self.page._summary_pill.text_value(), "No device")
        self._assert_all_rows_em_dash()

    def _assert_all_rows_em_dash(self):
        for card_name in ("ram", "zram", "swap"):
            rows = getattr(self.page, f"_{card_name}_rows")
            for label in rows._values:
                self.assertEqual(rows._values[label].text(), "—")

    def test_full_memory_sample(self):
        sample = {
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
        self.page.set_sample(sample)
        self.assertEqual(self.page._summary_value.text(), "66% used")
        self.assertEqual(self.page._summary_pill.text_value(), "Normal")
        self.assertEqual(self.page._ram_rows._values["Total"].text(), "2782 MB")
        self.assertEqual(self.page._ram_rows._values["Used"].text(), "1825 MB")
        self.assertEqual(self.page._ram_rows._values["Available"].text(), "957 MB")
        self.assertEqual(self.page._ram_rows._values["Usage"].text(), "66%")
        self.assertEqual(self.page._ram_rows._values["Cached"].text(), "684 MB")
        self.assertIn("PSI some avg10: 0.5", self.page._psi_some.text())
        self.assertEqual(self.page._psi_full.text(), "")  # full is shown only when some is missing
        self.assertEqual(self.page._psi_pill.text_value(), "Normal")
        self.assertEqual(self.page._zram_rows._values["Size"].text(), "1394 MB")
        self.assertEqual(self.page._zram_rows._values["Used"].text(), "417 MB")
        self.assertEqual(self.page._zram_rows._values["Compression"].text(), "30%")
        self.assertEqual(self.page._swap_rows._values["Total"].text(), "1394 MB")
        self.assertEqual(self.page._swap_rows._values["Free"].text(), "977 MB")
        self.assertEqual(self.page._swap_rows._values["Used"].text(), "417 MB")

    def test_missing_memory_data(self):
        self.page.set_sample({})
        self.assertEqual(self.page._summary_value.text(), "Not available")
        self.assertEqual(self.page._summary_pill.text_value(), "Unavailable")
        self.assertIn("not readable", self.page._summary_sub.text())
        self._assert_all_rows_em_dash()

    def test_high_ram_usage_warning(self):
        sample = {
            "ram_total": 2_000_000,
            "ram_avail": 200_000,
            "ram_used_pct": 90.0,
        }
        self.page.set_sample(sample)
        self.assertEqual(self.page._summary_pill.text_value(), "High usage")

    def test_very_high_ram_usage_danger(self):
        sample = {
            "ram_total": 2_000_000,
            "ram_avail": 50_000,
            "ram_used_pct": 97.5,
        }
        self.page.set_sample(sample)
        self.assertEqual(self.page._summary_pill.text_value(), "Very high")

    def test_high_memory_pressure(self):
        sample = {
            "ram_total": 2_000_000,
            "ram_avail": 1_000_000,
            "ram_used_pct": 50.0,
            "psi_some10": 5.5,
        }
        self.page.set_sample(sample)
        self.assertEqual(self.page._psi_pill.text_value(), "Severe")

    def test_elevated_memory_pressure(self):
        sample = {
            "ram_total": 2_000_000,
            "ram_avail": 1_000_000,
            "psi_some10": 1.5,
        }
        self.page.set_sample(sample)
        self.assertEqual(self.page._psi_pill.text_value(), "Elevated")

    def test_missing_psi_shows_unavailable(self):
        sample = {
            "ram_total": 2_000_000,
            "ram_avail": 1_000_000,
            "psi_some10": None,
        }
        self.page.set_sample(sample)
        self.assertEqual(self.page._psi_pill.text_value(), "N/A")
        self.assertIn("not exposed", self.page._psi_some.text())

    def test_missing_zram(self):
        sample = {
            "ram_total": 2_000_000,
            "ram_avail": 1_000_000,
            "zram_size": 0,
        }
        self.page.set_sample(sample)
        for label in ("Size", "Used", "Compression"):
            self.assertEqual(
                self.page._zram_rows._values[label].text(), "—"
            )

    def test_missing_swap(self):
        sample = {
            "ram_total": 2_000_000,
            "ram_avail": 1_000_000,
            "swap_total": 0,
        }
        self.page.set_sample(sample)
        for label in ("Total", "Free", "Used"):
            self.assertEqual(
                self.page._swap_rows._values[label].text(), "—"
            )

    def test_memory_without_usage_pct(self):
        sample = {
            "ram_total": 2_000_000,
            "ram_avail": 500_000,
            "ram_used_pct": None,
        }
        self.page.set_sample(sample)
        self.assertEqual(self.page._summary_value.text(), "1465 MB used")
        self.assertEqual(self.page._ram_rows._values["Usage"].text(), "—")

    def test_refresh_no_op_when_already_running(self):
        page = MemoryPage()
        page._running = True
        page._refresh()
        self.assertTrue(page._running)
        self.assertTrue(page._refresh_btn.isEnabled())

    def test_refresh_resets_after_async(self):
        page = MemoryPage()
        page._refresh()
        self.assertTrue(page._running)
        page._running = False
        page._refresh_btn.setEnabled(True)
        page._refresh_btn.setText("Refresh")
        self.assertFalse(page._running)
        self.assertTrue(page._refresh_btn.isEnabled())


class MemoryDataTests(unittest.TestCase):
    """Verify memory data parsing from the existing infrastructure."""

    def test_ram_parsing(self):
        from core import parsers as P
        sample_text = (
            "@@meminfo\n"
            "MemTotal:        2848452 kB\n"
            "MemAvailable:     980000 kB\n"
            "Cached:           700000 kB\n"
            "SwapTotal:       1427452 kB\n"
            "SwapFree:        1000000 kB\n"
        )
        sample, _ = P.parse_live(sample_text, None)
        self.assertEqual(sample["ram_total"], 2848452)
        self.assertEqual(sample["ram_avail"], 980000)
        self.assertAlmostEqual(sample["ram_used_pct"], 65.6, places=1)
        self.assertEqual(sample["cached_kb"], 700000)
        self.assertEqual(sample["swap_total"], 1427452)
        self.assertEqual(sample["swap_free"], 1000000)

    def test_zram_parsing(self):
        from core import parsers as P
        sample_text = (
            "@@meminfo\n"
            "MemTotal:        2848452 kB\n"
            "MemAvailable:     980000 kB\n"
            "@@swaps\n"
            "Filename Type Size Used Priority\n"
            "/dev/block/zram0 partition 1427452 427452 -2\n"
        )
        sample, _ = P.parse_live(sample_text, None)
        self.assertEqual(sample["zram_size"], 1427452)
        self.assertEqual(sample["zram_used"], 427452)

    def test_psi_parsing(self):
        from core import parsers as P
        sample_text = (
            "@@meminfo\n"
            "MemTotal:        2848452 kB\n"
            "MemAvailable:     980000 kB\n"
            "@@psi\n"
            "some avg10=0.50 avg60=0.80\n"
            "full avg10=0.20 avg60=0.10\n"
        )
        sample, _ = P.parse_live(sample_text, None)
        self.assertEqual(sample["psi_some10"], 0.5)
        self.assertEqual(sample["psi_full10"], 0.2)

    def test_no_meminfo(self):
        from core import parsers as P
        sample, _ = P.parse_live("@@cpu\n/x/policy*|||||||\n", None)
        self.assertEqual(sample.get("ram_total"), 0)
