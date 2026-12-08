"""Network page behaviour, driven by mocked fixtures. Never contacts a real device.

Run: .venv\\Scripts\\python -m unittest discover tests
"""
from __future__ import annotations
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from ui.pages.network import NetworkPage  # noqa: E402

APP = QApplication.instance() or QApplication([])


class NetworkPageTests(unittest.TestCase):
    def setUp(self):
        self.page = NetworkPage()

    def tearDown(self):
        self.page.deleteLater()

    def test_empty_state(self):
        self.assertEqual(self.page._wifi_value.text(), "No data")
        self.assertEqual(self.page._wifi_pill.text_value(), "No device")
        self.assertEqual(self.page._ping_value.text(), "—")
        self.assertEqual(self.page._ping_pill.text_value(), "Not run")

    def test_wifi_data_strong_signal(self):
        data = {
            "rssi": -45,
            "speed": "72",
            "freq": "5180",
            "std": "Wi-Fi standard: 11ac",
            "dns": ["192.168.1.1", "8.8.8.8"],
            "mobile": [],
            "raw": "mWifiInfo SSID: MyNetwork, RSSI: -45, Link speed: 72Mbps, Frequency: 5180MHz",
        }
        self.page.set_wifi_data(data)
        self.assertIn("RSSI -45 dBm", self.page._wifi_value.text())
        self.assertIn("72 Mbps", self.page._wifi_value.text())
        self.assertEqual(self.page._wifi_pill.text_value(), "Strong")

    def test_wifi_data_weak_signal(self):
        data = {
            "rssi": -85,
            "speed": "12",
            "freq": "2437",
            "std": "",
            "dns": [],
            "mobile": [],
            "raw": "",
        }
        self.page.set_wifi_data(data)
        self.assertEqual(self.page._wifi_pill.text_value(), "Weak")

    def test_wifi_data_no_rssi(self):
        data = {
            "rssi": None,
            "speed": None,
            "freq": None,
            "std": "",
            "dns": [],
            "mobile": [],
            "raw": "",
        }
        self.page.set_wifi_data(data)
        self.assertEqual(self.page._wifi_value.text(), "Not available")
        self.assertEqual(self.page._wifi_pill.text_value(), "Unavailable")

    def test_wifi_data_with_dns(self):
        data = {
            "rssi": -60,
            "dns": ["192.168.1.1", "1.1.1.1"],
            "mobile": ["gsm.operator.alpha: Verizon"],
            "raw": "",
        }
        self.page.set_wifi_data(data)
        self.assertIn("DNS servers: 192.168.1.1, 1.1.1.1", self.page._dns_body.text())
        self.assertIn("Mobile network: gsm.operator.alpha: Verizon", self.page._dns_body.text())

    def test_wifi_data_no_dns(self):
        data = {"rssi": -60, "dns": [], "mobile": [], "raw": ""}
        self.page.set_wifi_data(data)
        self.assertIn("No DNS/mobile data", self.page._dns_body.text())

    def test_ping_success(self):
        result = {"loss": 0, "min": 20.1, "avg": 25.5, "max": 40.2}
        self.page.set_ping_result(result, "8.8.8.8", "PING 8.8.8.8 ...")
        self.assertIn("loss 0%", self.page._ping_value.text())
        self.assertIn("25.5", self.page._ping_value.text())
        self.assertEqual(self.page._ping_pill.text_value(), "Success")

    def test_ping_with_loss(self):
        result = {"loss": 10, "min": 20.0, "avg": 100.0, "max": 300.0}
        self.page.set_ping_result(result, "1.1.1.1", "PING 1.1.1.1 ...")
        self.assertEqual(self.page._ping_pill.text_value(), "High loss")

    def test_ping_failure(self):
        result = {"loss": None, "min": None, "avg": None, "max": None}
        self.page.set_ping_result(result, "8.8.8.8", "")
        self.assertEqual(self.page._ping_pill.text_value(), "Failed")

    def test_ping_button_labels(self):
        self.assertEqual(self.page._ping_btn.text(), "Run latency test (10 pings)")
        self.assertEqual(self.page._inspect_btn.text(), "Inspect Wi-Fi / DNS")

    def test_ping_host_input_default(self):
        self.assertEqual(self.page._ping_host_input.text(), "8.8.8.8")


class NetworkDataTests(unittest.TestCase):
    """Verify network data parsing from the existing infrastructure."""

    def test_wifi_parsing(self):
        from core import parsers as P
        text = (
            "@@wifi\n"
            "mWifiInfo SSID: TestNet, RSSI: -55, Link speed: 72Mbps, "
            "Frequency: 5180MHz, Wi-Fi standard: 11ac\n"
            "@@dns\n"
            "192.168.1.1\n"
            "8.8.8.8\n"
            "opportunistic\n"
            "one.one.one.one\n"
            "@@mobile\n"
            "Verizon\n"
            "3G\n"
        )
        data = P.parse_wifi(text)
        self.assertEqual(data["rssi"], "-55")
        self.assertEqual(data["speed"], "72")
        self.assertEqual(data["freq"], "5180")
        self.assertIn("11ac", data["std"])
        self.assertIn("192.168.1.1", data["dns"])
        self.assertIn("8.8.8.8", data["dns"])

    def test_ping_parsing(self):
        from core import parsers as P
        text = (
            "PING 8.8.8.8 (8.8.8.8): 56 data bytes\n"
            "64 bytes from 8.8.8.8: icmp_seq=0 ttl=118 time=20.1 ms\n"
            "64 bytes from 8.8.8.8: icmp_seq=1 ttl=118 time=30.2 ms\n"
            "\n"
            "--- 8.8.8.8 ping statistics ---\n"
            "10 packets transmitted, 10 received, 0% packet loss\n"
            "round-trip min/avg/max = 20.1/25.5/40.2 ms\n"
        )
        result = P.parse_ping(text)
        self.assertEqual(result["loss"], 0)
        self.assertEqual(result["min"], 20.1)
        self.assertEqual(result["avg"], 25.5)
        self.assertEqual(result["max"], 40.2)

    def test_ping_no_response(self):
        from core import parsers as P
        result = P.parse_ping("Request timeout for icmp_seq 0")
        self.assertIsNone(result.get("loss"))
