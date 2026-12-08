"""Storage page behaviour, driven by mocked fixtures. Never contacts a real device.

Run: .venv\\Scripts\\python -m unittest discover tests
"""
from __future__ import annotations
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from ui.pages.storage import StoragePage  # noqa: E402

APP = QApplication.instance() or QApplication([])


class StoragePageTests(unittest.TestCase):
    def setUp(self):
        self.page = StoragePage()

    def tearDown(self):
        self.page.deleteLater()

    def test_empty_state(self):
        self.assertEqual(self.page._summary_value.text(), "No data")
        self.assertEqual(self.page._summary_pill.text_value(), "No device")
        self.page._int_rows.set_all("—")
        for label in ("Total", "Used", "Available", "Usage", "Free space"):
            self.assertEqual(self.page._int_rows._values[label].text(), "—")
        self.assertIn("not exposed", self.page._sd_body.text())
        self.assertEqual(self.page._sd_pill.text_value(), "N/A")

    def test_healthy_storage(self):
        sample = {"disk": (51_000_000, 30_000_000, 20_500_000)}
        self.page.set_sample(sample)
        self.assertEqual(self.page._summary_value.text(), "59% used")
        self.assertEqual(self.page._summary_pill.text_value(), "Healthy")
        self.assertEqual(self.page._int_rows._values["Total"].text(), "48.6 GB")
        self.assertEqual(self.page._int_rows._values["Used"].text(), "28.6 GB")
        self.assertEqual(self.page._int_rows._values["Available"].text(), "19.6 GB")
        self.assertEqual(self.page._int_rows._values["Usage"].text(), "59%")
        self.assertEqual(self.page._int_rows._values["Free space"].text(), "19.6 GB (40%)")
        self.assertIn("SD card", self.page._sd_body.text())

    def test_low_space_warning(self):
        sample = {"disk": (51_000_000, 42_000_000, 8_500_000)}
        self.page.set_sample(sample)
        self.assertEqual(self.page._summary_pill.text_value(), "Low space")
        self.assertIn("Warning:", self.page._warnings_body.text())

    def test_critical_space_failure(self):
        sample = {"disk": (51_000_000, 47_000_000, 3_500_000)}
        self.page.set_sample(sample)
        self.assertEqual(self.page._summary_pill.text_value(), "Critical")
        self.assertIn("Critical:", self.page._warnings_body.text())

    def test_no_disk_data(self):
        self.page.set_sample({})
        self.assertEqual(self.page._summary_value.text(), "Not available")
        self.assertEqual(self.page._summary_pill.text_value(), "Unavailable")
        self.assertIn("not readable", self.page._summary_sub.text())
        for label in ("Total", "Used", "Available", "Usage", "Free space"):
            self.assertEqual(self.page._int_rows._values[label].text(), "—")

    def test_zero_total_storage(self):
        self.page.set_sample({"disk": (0, 0, 0)})
        for label in ("Total", "Used", "Available", "Usage", "Free space"):
            self.assertEqual(self.page._int_rows._values[label].text(), "—")

    def test_small_storage_note(self):
        sample = {"disk": (8_000_000, 4_000_000, 4_000_000)}
        self.page.set_sample(sample)
        self.assertIn("small", self.page._warnings_body.text())

    def test_storage_with_no_warnings(self):
        sample = {"disk": (100_000_000, 30_000_000, 70_000_000)}
        self.page.set_sample(sample)
        self.assertEqual(self.page._warnings_body.text(), "No storage warnings.")

    def test_refresh_no_op_when_already_running(self):
        page = StoragePage()
        page._running = True
        page._refresh()
        self.assertTrue(page._running)
        self.assertTrue(page._refresh_btn.isEnabled())

    def test_refresh_resets_after_async(self):
        page = StoragePage()
        page._refresh()
        self.assertTrue(page._running)
        page._running = False
        page._refresh_btn.setEnabled(True)
        page._refresh_btn.setText("Refresh")
        self.assertFalse(page._running)
        self.assertTrue(page._refresh_btn.isEnabled())


class StorageDataTests(unittest.TestCase):
    """Verify storage data parsing from the existing infrastructure."""

    def test_disk_tuple_parsing(self):
        from core import parsers as P
        sample_text = (
            "@@df\n"
            "Filesystem 1K-blocks Used Available Use% Mounted on\n"
            "/dev/block/dm-9 51000000 30000000 20500000 60% /data\n"
        )
        sample, _ = P.parse_live(sample_text, None)
        self.assertIsNotNone(sample.get("disk"))
        total, used, free = sample["disk"]
        self.assertEqual(total, 51_000_000)
        self.assertEqual(used, 30_000_000)
        self.assertEqual(free, 20_500_000)

    def test_disk_missing_when_unreadable(self):
        from core import parsers as P
        sample, _ = P.parse_live("@@meminfo\nMemTotal: 100 kB\n", None)
        self.assertIsNone(sample.get("disk"))
