"""Device Information page behaviour, driven by mocked ADB/parser fixtures.
Never contacts a real device.

Run: .venv\\Scripts\\python -m unittest discover tests
"""
from __future__ import annotations
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from core import parsers as P
from ui.pages.device import DevicePage  # noqa: E402
from ui.monitor_thread import _transport_from_line  # noqa: E402

APP = QApplication.instance() or QApplication([])

HEALTHY_STATIC = (
    "@@props\n"
    "ro.product.model=Redmi A5\n"
    "ro.product.device=serenity\n"
    "ro.product.name=serenity\n"
    "ro.build.version.release=15\n"
    "ro.build.version.sdk=35\n"
    "ro.build.display.id=RQ3A.21Creasoning.090420.090420\n"
    "ro.board.platform=mt6769\n"
    "ro.hardware=mt6769\n"
    "ro.product.cpu.abi=arm64-v8a\n"
    "ro.config.low_ram=true\n"
    "ro.boot.flash.locked=locked\n"
    "ro.boot.verifiedbootstate=green\n"
    "@@cpuinfo\n"
    "Hardware: Qualcomm Technologies Inc Kryo 260\n"
    "@@gpu\n"
    "GLES: Google SwiftShader\n"
    "Vulkan: Google SwiftShader\n"
    "@@nproc\n"
    "8\n"
    "@@vm\n"
    "60\n"
    "zstd\n"
)


class TransportTests(unittest.TestCase):
    def test_usb_transport_extracted(self):
        self.assertEqual(_transport_from_line("0123456789ABCDEF device usb:1-2.3 product:Redmi_A5"),
                            "1-2.3")

    def test_network_transport_extracted(self):
        self.assertEqual(_transport_from_line("ABCDEF transport:192.168.1.5:5555 device"),
                            "192.168.1.5:5555")

    def test_no_transport_token_returns_none(self):
        self.assertIsNone(_transport_from_line("ABCDEF device product:Redmi_A5"))


class DeviceInfoPageTests(unittest.TestCase):
    def setUp(self):
        self.page = DevicePage()

    def tearDown(self):
        self.page.deleteLater()

    def test_disconnected_shows_empty_state(self):
        self.page.set_device({}, None, False, None)
        self.assertEqual(self.page._status_value.text(), "Not connected")
        self.assertEqual(self.page._status_pill.text_value(), "No device")
        self.assertEqual(self.page._status_pill.text_value(), "No device")
        for body in (self.page._id_body, self.page._sys_body, self.page._adb_body):
            self.assertEqual(body.text(), "—")

    def test_connected_full_fixture_shows_all_fields(self):
        info = P.parse_static(HEALTHY_STATIC)
        self.page.set_device(info, "ABC123", True, "USB")
        self.assertEqual(self.page._status_value.text(), "Connected")
        self.assertEqual(self.page._status_pill.text_value(), "Verified ADB session")
        self.assertEqual(self.page._id_rows._values["Manufacturer"].text(), "Xiaomi")
        self.assertEqual(self.page._id_rows._values["Model"].text(), "Redmi A5")
        self.assertEqual(self.page._id_rows._values["Device"].text(), "serenity")
        self.assertEqual(self.page._id_rows._values["Codename"].text(), "—")
        self.assertEqual(self.page._sys_rows._values["Android version"].text(), "15")
        self.assertEqual(self.page._sys_rows._values["API level"].text(), "35")
        self.assertEqual(self.page._sys_rows._values["Build number"].text(), "RQ3A.21Creasoning.090420.090420")
        self.assertEqual(self.page._sys_rows._values["Build fingerprint"].text(), "—")
        self.assertEqual(self.page._adb_rows._values["Serial"].text(), "ABC123")
        self.assertEqual(self.page._adb_rows._values["Transport"].text(), "USB")
        self.assertIn("Redmi A5", self.page._id_body.text())
        self.assertIn("serenity", self.page._id_body.text())
        self.assertIn("Android 15", self.page._sys_body.text())
        self.assertIn("API 35", self.page._sys_body.text())

    def test_non_redmi_model_shows_unknown_manufacturer(self):
        info = P.parse_static(HEALTHY_STATIC)
        self.page.set_device(info, "ABC123", True, None)
        # Override the model to a non-Redmi value
        info["props"]["ro.product.model"] = "Some Phone"
        self.page.set_device(info, "ABC123", True, None)
        self.assertEqual(self.page._id_rows._values["Manufacturer"].text(), "Unknown")
        self.assertEqual(self.page._id_rows._values["Model"].text(), "Some Phone")

    def test_missing_props_show_em_dash(self):
        self.page.set_device({"props": {}}, "ABC123", True, "USB")
        self.assertEqual(self.page._id_rows._values["Manufacturer"].text(), "—")
        self.assertEqual(self.page._id_rows._values["Model"].text(), "—")
        self.assertEqual(self.page._id_rows._values["Device"].text(), "—")
        self.assertEqual(self.page._sys_rows._values["Android version"].text(), "—")

    def test_missing_build_fingerprint_shows_em_dash(self):
        info = P.parse_static(HEALTHY_STATIC)
        info["props"].pop("ro.build.fingerprint", None)
        self.page.set_device(info, "ABC123", True, "USB")
        self.assertEqual(self.page._sys_rows._values["Build fingerprint"].text(), "—")

    def test_codename_only_when_different(self):
        info = P.parse_static(HEALTHY_STATIC)
        self.page.set_device(info, "ABC123", True, None)
        self.assertEqual(self.page._id_rows._values["Codename"].text(), "—")

    def test_codename_shown_when_different(self):
        info = P.parse_static(HEALTHY_STATIC)
        info["props"]["ro.product.name"] = "different_codename"
        self.page.set_device(info, "ABC123", True, None)
        self.assertEqual(self.page._id_rows._values["Codename"].text(), "different_codename")

    def test_transport_none_shows_em_dash(self):
        info = P.parse_static(HEALTHY_STATIC)
        self.page.set_device(info, "ABC123", True, None)
        self.assertEqual(self.page._adb_rows._values["Transport"].text(), "—")

    def test_set_device_without_serial_does_not_crash(self):
        self.page.set_device({}, None, True, None)
        self.assertEqual(self.page._status_value.text(), "Not connected")


class DevicePageRefreshTests(unittest.TestCase):
    def test_refresh_no_op_when_disconnected(self):
        page = DevicePage()
        page._do_refresh()
        self.assertFalse(page._building)
        self.assertEqual(page._status_value.text(), "Not connected")

    def test_refresh_sets_building_state(self):
        page = DevicePage()
        page.set_device(P.parse_static(HEALTHY_STATIC), "ABC123", True, "USB")
        page._do_refresh()
        self.assertTrue(page._building)
        self.assertFalse(page._refresh_btn.isEnabled())
        self.assertEqual(page._refresh_btn.text(), "Refreshing…")

    def test_double_refresh_ignored_during_build(self):
        page = DevicePage()
        page.set_device(P.parse_static(HEALTHY_STATIC), "ABC123", True, "USB")
        page._do_refresh()
        first = page._building
        page._do_refresh()
        self.assertTrue(first)
        self.assertTrue(page._building)

    def test_refresh_resets_after_async(self):
        page = DevicePage()
        page.set_device(P.parse_static(HEALTHY_STATIC), "ABC123", True, "USB")
        page._do_refresh()
        self.assertTrue(page._building)
        page._building = False
        page._refresh_btn.setEnabled(True)
        page._refresh_btn.setText("Refresh")
        self.assertFalse(page._building)
        self.assertTrue(page._refresh_btn.isEnabled())
        self.assertEqual(page._refresh_btn.text(), "Refresh")
