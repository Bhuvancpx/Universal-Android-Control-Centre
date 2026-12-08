"""System Tools page behaviour, driven by mocked fixtures. Never contacts a real device.

Run: .venv\Scripts\python -m unittest discover tests
"""
from __future__ import annotations
import os
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from ui.pages.tools import ToolsPage  # noqa: E402

APP = QApplication.instance() or QApplication([])


class ToolsPageTests(unittest.TestCase):
    """Verify System Tools page behaviour."""

    def setUp(self):
        self.adb = MagicMock()
        self.adb.serial = None
        self.adb.path = None
        self.adb.transport = None
        self.store = MagicMock()
        self.page = ToolsPage(adb=self.adb, store=self.store)

    def tearDown(self):
        self.page.deleteLater()

    # ---- empty / disconnected state ----
    def test_empty_state(self):
        """Disconnected page shows empty state."""
        self.assertEqual(self.page._adb_value.text(), "Not connected")
        self.assertEqual(self.page._adb_detail.text(),
                         "Connect the device with USB debugging enabled.")
        self.assertEqual(self.page._adb_pill.text_value(), "No device")
        self.assertEqual(self.page._device_rows._values["Model"].text(), "—")
        self.assertEqual(self.page._device_rows._values["Device"].text(), "—")
        self.assertEqual(self.page._device_rows._values["Android"].text(), "—")
        self.assertEqual(self.page._device_rows._values["Build"].text(), "—")
        self.assertEqual(self.page._device_rows._values["Serial"].text(), "—")
        self.assertEqual(self.page._device_rows._values["Transport"].text(), "—")
        self.assertEqual(self.page._status_label.text(), "")

    def test_disconnected_state(self):
        """Page with serial=None stays in disconnected state."""
        self.page.set_device_info(
            info={"props": {"ro.product.model": "Test Phone"}},
            serial=None,
            connected=False,
            transport="usb",
        )
        self.assertEqual(self.page._adb_value.text(), "Not connected")
        self.assertEqual(self.page._device_rows._values["Model"].text(), "—")

    def test_set_device_without_serial_does_not_crash(self):
        """set_device_info with no serial does not crash."""
        self.page.set_device_info(
            info={"props": {}},
            serial="",
            connected=True,
            transport=None,
        )
        self.assertEqual(self.page._adb_value.text(), "Not connected")

    # ---- connected state ----
    def test_connected_shows_adb_status(self):
        """Connected device shows ADB connected status."""
        self.page.set_device_info(
            info={"props": {"ro.product.model": "Redmi A5"}},
            serial="FAKE123",
            connected=True,
            transport="usb",
        )
        self.assertEqual(self.page._adb_value.text(), "Connected")
        self.assertIn("ADB can reach the device", self.page._adb_detail.text())
        self.assertEqual(self.page._adb_pill.text_value(), "Verified ADB session")
        # Pill shows success state (not muted/no device)
        self.assertNotEqual(self.page._adb_pill.text_value(), "No device")

    def test_device_info_card_shows_properties(self):
        """Device info card shows device properties when connected."""
        props = {
            "ro.product.model": "Redmi A5",
            "ro.product.device": "redmi-a5",
            "ro.build.version.release": "14",
            "ro.build.display.id": "RQ3A.211205.001",
            "ro.product.cpu.abi": "arm64-v8a",
        }
        self.page.set_device_info(
            info={"props": props},
            serial="FAKE123",
            connected=True,
            transport="usb",
        )
        self.assertEqual(self.page._device_rows._values["Model"].text(), "Redmi A5")
        self.assertEqual(self.page._device_rows._values["Device"].text(), "redmi-a5")
        self.assertEqual(self.page._device_rows._values["Android"].text(), "14")
        self.assertEqual(self.page._device_rows._values["Build"].text(),
                         "RQ3A.211205.001")
        self.assertEqual(self.page._device_rows._values["Serial"].text(), "FAKE123")
        self.assertEqual(self.page._device_rows._values["Transport"].text(), "usb")

    def test_missing_properties_show_em_dash(self):
        """Missing properties show em-dash."""
        self.page.set_device_info(
            info={"props": {}},
            serial="FAKE123",
            connected=True,
            transport=None,
        )
        self.assertEqual(self.page._device_rows._values["Model"].text(), "—")
        self.assertEqual(self.page._device_rows._values["Device"].text(), "—")
        self.assertEqual(self.page._device_rows._values["Android"].text(), "—")
        self.assertEqual(self.page._device_rows._values["Build"].text(), "—")
        self.assertEqual(self.page._device_rows._values["Transport"].text(), "—")

    def test_transport_none_shows_em_dash(self):
        """Transport=None shows em-dash."""
        self.page.set_device_info(
            info={"props": {"ro.product.model": "Test"}},
            serial="FAKE123",
            connected=True,
            transport=None,
        )
        self.assertEqual(self.page._device_rows._values["Transport"].text(), "—")

    def test_serial_always_shows(self):
        """Serial is always shown when connected."""
        self.page.set_device_info(
            info={"props": {}},
            serial="FAKE123",
            connected=True,
            transport=None,
        )
        self.assertEqual(self.page._device_rows._values["Serial"].text(), "FAKE123")

    # ---- refresh ----
    def test_refresh_emits_signal(self):
        """Refresh button emits refresh_requested signal."""
        with patch.object(self.page, "refresh_requested") as mock_signal:
            self.page._refresh()
            mock_signal.emit.assert_called_once()

    def test_refresh_sets_status_message(self):
        """Refresh shows status message."""
        self.page._refresh()
        self.assertIn("Refresh requested", self.page._status_label.text())

    def test_refresh_no_op_when_disconnected(self):
        """Refresh works even when disconnected (just emits signal)."""
        self.adb.serial = None
        with patch.object(self.page, "refresh_requested") as mock_signal:
            self.page._refresh()
            mock_signal.emit.assert_called_once()
        self.assertIn("Refresh requested", self.page._status_label.text())

    # ---- set_status helper ----
    def test_set_status_updates_label(self):
        """set_status updates the status label."""
        self.page.set_status("Testing status message")
        self.assertEqual(self.page._status_label.text(), "Testing status message")

    # ---- navigation to related pages (verify buttons exist) ----
    def test_open_reports_button_exists(self):
        """Open reports folder button exists."""
        self.assertIsNotNone(self.page._open_reports_btn)
        self.assertEqual(self.page._open_reports_btn.text(), "Open reports folder")

    def test_open_data_button_exists(self):
        """Open data folder button exists."""
        self.assertIsNotNone(self.page._open_data_btn)
        self.assertEqual(self.page._open_data_btn.text(), "Open data folder")

    def test_refresh_button_exists(self):
        """Refresh button exists."""
        self.assertIsNotNone(self.page._refresh_btn)
        self.assertEqual(self.page._refresh_btn.text(), "Refresh device info")

    # ---- command failures (verify graceful handling) ----
    def test_partial_props_dont_crash(self):
        """Partial properties don't crash the page."""
        props = {"ro.product.model": "Partial Phone"}
        self.page.set_device_info(
            info={"props": props},
            serial="FAKE123",
            connected=True,
            transport="usb",
        )
        # Should not raise; missing fields show "—"
        self.assertEqual(self.page._device_rows._values["Model"].text(), "Partial Phone")
        self.assertEqual(self.page._device_rows._values["Android"].text(), "—")


class ToolsPageIntegrationTests(unittest.TestCase):
    """Verify Tools page integrates correctly with dependencies."""

    def setUp(self):
        self.adb = MagicMock()
        self.adb.serial = "TEST123"
        self.adb.path = "/fake/adb"
        self.store = MagicMock()
        self.page = ToolsPage(adb=self.adb, store=self.store)

    def tearDown(self):
        self.page.deleteLater()

    def test_page_accepts_adb_and_store(self):
        """Page can be constructed with explicit adb and store."""
        self.assertIs(self.page._adb, self.adb)
        self.assertIs(self.page._store, self.store)

    def test_page_defaults_allow_standalone_use(self):
        """Page can be constructed with no arguments (standalone mode)."""
        page = ToolsPage()
        self.assertIsNone(page._adb)
        self.assertIsNone(page._store)
        # Should not crash - empty state applied
        self.assertEqual(page._adb_value.text(), "Not connected")
        page.deleteLater()

    def test_set_device_info_with_none_info(self):
        """set_device_info handles None info dict gracefully."""
        self.page.set_device_info(
            info=None,
            serial="FAKE123",
            connected=True,
            transport="usb",
        )
        # Should show em-dashes for missing props
        self.assertEqual(self.page._device_rows._values["Model"].text(), "—")
        self.assertEqual(self.page._adb_value.text(), "Connected")


if __name__ == "__main__":
    unittest.main()
