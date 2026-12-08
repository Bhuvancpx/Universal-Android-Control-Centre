"""Network Monitor page: connectivity states, readings, latency, theme, routing.

Every reading is a synthetic fixture; nothing here contacts a real device.
Run: .venv\\Scripts\\python.exe -B -m unittest discover tests
"""
from __future__ import annotations

import os
import unittest
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from ui import theme  # noqa: E402
from ui import tokens as T  # noqa: E402
from ui.components.network_parts import rssi_quality, rssi_state  # noqa: E402
from ui.pages.network import NetworkPage, band_for  # noqa: E402

APP = QApplication.instance() or QApplication([])

WIFI_RAW = (
    "mWifiInfo SSID: HomeNet-5G, BSSID: 02:00:00:00:00:01, RSSI: -52, "
    "Link speed: 433Mbps, Frequency: 5180MHz, Wi-Fi standard: 11ac"
)

FULL = {
    "rssi": "-52",
    "speed": "433",
    "freq": "5180",
    "std": "Wi-Fi standard: 11ac",
    "ssid": "HomeNet-5G",
    "dns": ["192.168.1.1", "1.1.1.1", "opportunistic", "dns.example"],
    "dns_servers": ["192.168.1.1", "1.1.1.1"],
    "private_dns_mode": "opportunistic",
    "private_dns_specifier": "dns.example",
    "mobile": ["Airtel", "LTE", "READY"],
    "carrier": "Airtel",
    "net_type": "LTE",
    "sim_state": "READY",
    "mobile_data": True,
    "addr4": [{"iface": "wlan0", "cidr": "192.168.1.42/24", "family": "ipv4"},
              {"iface": "rmnet_data0", "cidr": "10.22.8.9/30", "family": "ipv4"}],
    "addr6": [{"iface": "wlan0", "cidr": "fe80::a1b2:c3d4/64", "family": "ipv6"}],
    "route": {"gateway": "192.168.1.1", "dev": "wlan0",
              "lines": ["default via 192.168.1.1 dev wlan0 proto dhcp"]},
    "route6": {"gateway": None, "dev": "wlan0",
               "lines": ["fe80::/64 dev wlan0 proto kernel metric 256"]},
    "raw": WIFI_RAW,
}

NO_WIFI = {
    "rssi": None, "speed": None, "freq": None, "std": None, "ssid": None,
    "dns": [], "mobile": [], "addr4": [], "addr6": [],
    "route": {"gateway": None, "dev": None, "lines": []},
    "route6": {"gateway": None, "dev": None, "lines": []},
    "raw": "",
}


class NetworkPageTests(unittest.TestCase):
    def setUp(self):
        self.page = NetworkPage()

    def tearDown(self):
        self.page.deleteLater()
        APP.processEvents()

    def _row(self, rows, label):
        return rows._values[label].text()

    # ------------------------------------------------------------ states
    def test_empty_state_is_neutral(self):
        self.assertEqual(self.page._wifi_value.text(), "No data")
        self.assertEqual(self.page._wifi_pill.text_value(), "No device")
        self.assertEqual(self.page._ping_value.text(), "—")
        self.assertEqual(self.page._ping_pill.text_value(), "Not run")
        self.assertEqual(self.page._internet_pill.text_value(), "Not measured")
        self.assertEqual(self.page._adb_pill.text_value(), "No device")
        self.assertIsNone(self.page._signal_meter.rssi)

    def test_connection_updates_only_the_adb_state(self):
        page = NetworkPage(adb=MagicMock(serial="TEST123", transport="usb"))
        self.assertEqual(page._conn_pill.text_value(), "Device connected")
        self.assertEqual(page._adb_pill.text_value(), "Connected")
        self.assertEqual(page._adb_value.text(), "TEST123")
        self.assertEqual(page._tech_rows._values["ADB serial"].text(), "TEST123")
        # ADB says nothing about Wi-Fi or internet.
        self.assertEqual(page._wifi_link_pill.text_value(), "Not inspected")
        self.assertEqual(page._internet_pill.text_value(), "Not measured")
        page.deleteLater()

    def test_clear_drops_every_reading(self):
        self.page.set_connection(True, "TEST123")
        self.page.set_wifi_data(FULL)
        self.page.set_ping_result({"loss": 0, "min": 1, "avg": 2, "max": 3},
                                  "8.8.8.8", "")
        self.page.clear()
        self.assertEqual(self.page._conn_pill.text_value(), "No device")
        self.assertEqual(self.page._adb_pill.text_value(), "No device")
        self.assertEqual(self.page._wifi_value.text(), "No data")
        self.assertEqual(self.page._internet_pill.text_value(), "Not measured")
        self.assertEqual(self.page._ping_pill.text_value(), "Not run")
        for rows in (self.page._wifi_rows, self.page._mobile_rows,
                     self.page._cfg_rows, self.page._tech_rows):
            for label in rows._values:
                self.assertEqual(rows._values[label].text(), "—", label)

    # ------------------------------------------------------------ Wi-Fi
    def test_wifi_readings_and_rows(self):
        self.page.set_wifi_data(FULL)
        self.assertEqual(self.page._wifi_ssid.text(), "HomeNet-5G")
        self.assertIn("RSSI -52 dBm", self.page._wifi_value.text())
        self.assertIn("433 Mbps", self.page._wifi_value.text())
        self.assertIn("5 GHz", self.page._wifi_value.text())
        self.assertEqual(self.page._wifi_pill.text_value(), "Good")
        self.assertEqual(self.page._wifi_link_pill.text_value(), "Connected")
        self.assertEqual(self._row(self.page._wifi_rows, "Signal"), "-52 dBm")
        self.assertEqual(self._row(self.page._wifi_rows, "Link speed"), "433 Mbps")
        self.assertEqual(self._row(self.page._wifi_rows, "Frequency"), "5180 MHz")
        self.assertEqual(self._row(self.page._wifi_rows, "Band"), "5 GHz")
        self.assertEqual(self._row(self.page._wifi_rows, "Standard"),
                         "Wi-Fi standard: 11ac")
        self.assertEqual(self._row(self.page._wifi_rows, "IP address"),
                         "192.168.1.42/24")
        self.assertAlmostEqual(self.page._signal_meter.rssi, -52.0)

    def test_signal_bands(self):
        for rssi, label in ((-40, "Strong"), (-50, "Strong"), (-51, "Good"),
                            (-70, "Good"), (-71, "Fair"), (-80, "Fair"),
                            (-81, "Weak"), (-95, "Weak"), (None, "N/A")):
            with self.subTest(rssi=rssi):
                self.page.set_wifi_data(dict(FULL, rssi=None if rssi is None else str(rssi)))
                self.assertEqual(self.page._wifi_pill.text_value(), label)

    def test_signal_quality_helpers(self):
        self.assertIsNone(rssi_quality(None))
        self.assertEqual(rssi_quality(-100), 0.0)
        self.assertEqual(rssi_quality(-40), 1.0)
        self.assertAlmostEqual(rssi_quality(-70), 0.5)
        self.assertEqual(rssi_state(None), ("muted", "N/A"))

    def test_missing_signal_keeps_the_other_readings(self):
        self.page.set_wifi_data(dict(FULL, rssi=None))
        self.assertEqual(self.page._wifi_pill.text_value(), "N/A")
        self.assertEqual(self._row(self.page._wifi_rows, "Signal"), "—")
        self.assertIsNone(self.page._signal_meter.rssi)
        self.assertIn("link 433 Mbps", self.page._wifi_value.text())

    def test_missing_link_speed(self):
        self.page.set_wifi_data(dict(FULL, speed=None))
        self.assertEqual(self._row(self.page._wifi_rows, "Link speed"), "—")
        self.assertNotIn("Mbps", self.page._wifi_value.text())
        self.assertEqual(self.page._wifi_pill.text_value(), "Good")

    def test_no_wifi_data_is_unavailable(self):
        self.page.set_wifi_data(NO_WIFI)
        self.assertEqual(self.page._wifi_value.text(), "Not available")
        self.assertEqual(self.page._wifi_pill.text_value(), "Unavailable")
        self.assertEqual(self.page._wifi_link_pill.text_value(), "Unavailable")
        self.assertIn("not exposed", self.page._wifi_detail.text())

    def test_ssid_hidden_but_link_up(self):
        self.page.set_wifi_data(dict(FULL, ssid=None))
        self.assertEqual(self.page._wifi_ssid.text(), "SSID not exposed")
        self.assertEqual(self.page._wifi_link_pill.text_value(), "Link up")

    def test_band_helper(self):
        self.assertEqual(band_for(2412), "2.4 GHz")
        self.assertEqual(band_for(2437), "2.4 GHz")
        self.assertEqual(band_for(5180), "5 GHz")
        self.assertEqual(band_for(6115), "6 GHz")
        self.assertIsNone(band_for(1234))
        self.assertIsNone(band_for(None))

    # ------------------------------------------------------------ mobile
    def test_mobile_readings(self):
        self.page.set_wifi_data(FULL)
        self.assertEqual(self._row(self.page._mobile_rows, "Carrier"), "Airtel")
        self.assertEqual(self._row(self.page._mobile_rows, "Network type"), "LTE")
        self.assertEqual(self._row(self.page._mobile_rows, "Mobile data"), "On")
        self.assertEqual(self._row(self.page._mobile_rows, "SIM state"), "READY")

    def test_mobile_data_off(self):
        self.page.set_wifi_data(dict(FULL, mobile_data=False))
        self.assertEqual(self._row(self.page._mobile_rows, "Mobile data"), "Off")

    def test_mobile_unavailable(self):
        self.page.set_wifi_data(NO_WIFI)
        for label in ("Carrier", "Network type", "Mobile data", "SIM state"):
            self.assertEqual(self._row(self.page._mobile_rows, label), "—")
        self.assertIn("No carrier or radio data", self.page._mobile_note.text())

    def test_mobile_data_state_unknown_is_blank(self):
        self.page.set_wifi_data(dict(FULL, mobile_data=None))
        self.assertEqual(self._row(self.page._mobile_rows, "Mobile data"), "—")

    # ------------------------------------------------------------ configuration
    def test_addresses_gateway_and_dns(self):
        self.page.set_wifi_data(FULL)
        self.assertIn("wlan0 192.168.1.42/24", self._row(self.page._cfg_rows,
                                                          "IPv4 addresses"))
        self.assertIn("rmnet_data0 10.22.8.9/30",
                      self._row(self.page._cfg_rows, "IPv4 addresses"))
        self.assertIn("fe80::a1b2:c3d4/64",
                      self._row(self.page._cfg_rows, "IPv6 addresses"))
        self.assertEqual(self._row(self.page._cfg_rows, "Gateway"),
                         "192.168.1.1 · wlan0")
        self.assertEqual(self._row(self.page._cfg_rows, "DNS servers"),
                         "192.168.1.1, 1.1.1.1")
        self.assertEqual(self._row(self.page._cfg_rows, "Private DNS"),
                         "opportunistic · dns.example")
        self.assertEqual(self._row(self.page._cfg_rows, "Interfaces"),
                         "wlan0, rmnet_data0")

    def test_legacy_dns_summary_block(self):
        self.page.set_wifi_data(FULL)
        self.assertIn("DNS servers: 192.168.1.1, 1.1.1.1, opportunistic, dns.example",
                      self.page._dns_body.text())
        self.assertIn("Mobile network: Airtel, LTE, READY",
                      self.page._dns_body.text())

    def test_no_dns_summary(self):
        self.page.set_wifi_data(NO_WIFI)
        self.assertIn("No DNS/mobile data", self.page._dns_body.text())

    def test_configuration_missing(self):
        self.page.set_wifi_data(NO_WIFI)
        for label in ("IPv4 addresses", "IPv6 addresses", "Gateway",
                      "DNS servers", "Private DNS", "Interfaces"):
            self.assertEqual(self._row(self.page._cfg_rows, label), "—")

    def test_gateway_without_via_still_names_the_device(self):
        self.page.set_wifi_data(dict(FULL, route={"gateway": None, "dev": "wlan0",
                                                  "lines": ["default dev wlan0"]}))
        self.assertEqual(self._row(self.page._cfg_rows, "Gateway"),
                         "not reported · wlan0")

    # ------------------------------------------------------------ latency
    def test_ping_success(self):
        self.page.set_ping_result({"loss": 0, "min": 20.1, "avg": 25.5,
                                   "max": 40.2}, "8.8.8.8", "PING 8.8.8.8 ...")
        self.assertIn("loss 0%", self.page._ping_value.text())
        self.assertIn("25.5", self.page._ping_value.text())
        self.assertEqual(self.page._ping_pill.text_value(), "Success")
        self.assertEqual(self.page._internet_pill.text_value(), "Reachable")
        self.assertIn("8.8.8.8", self.page._internet_value.text())
        self.assertIn("Endpoint tested: 8.8.8.8", self.page._ping_endpoint.text())

    def test_ping_total_loss_is_not_reported_as_reachable(self):
        self.page.set_ping_result({"loss": 100, "min": None, "avg": None,
                                   "max": None}, "1.1.1.1", "")
        self.assertIn("100%", self.page._ping_value.text())
        self.assertIn("no round-trip time", self.page._ping_value.text())
        self.assertEqual(self.page._internet_pill.text_value(), "No reply")

    def test_ping_partial_loss(self):
        self.page.set_ping_result({"loss": 10, "min": 20.0, "avg": 100.0,
                                   "max": 300.0}, "1.1.1.1", "")
        self.assertEqual(self.page._ping_pill.text_value(), "High loss")
        self.assertEqual(self.page._internet_pill.text_value(), "Reachable")

    def test_ping_unavailable(self):
        self.page.set_ping_result({"loss": None, "min": None, "avg": None,
                                   "max": None}, "8.8.8.8", "")
        self.assertEqual(self.page._ping_pill.text_value(), "Failed")
        self.assertEqual(self.page._internet_pill.text_value(), "No reply")
        self.assertIn("No reply from 8.8.8.8", self.page._internet_value.text())

    def test_ping_unavailable_keeps_the_endpoint_named(self):
        self.page.set_ping_result({"loss": None}, "example.invalid", "")
        self.assertIn("example.invalid", self.page._ping_endpoint.text())

    def test_ping_host_input_default_and_buttons(self):
        self.assertEqual(self.page._ping_host_input.text(), "8.8.8.8")
        self.assertEqual(self.page._ping_btn.text(), "Run latency test (10 pings)")
        self.assertEqual(self.page._inspect_btn.text(), "Inspect Wi-Fi / DNS")

    # ------------------------------------------------------------ technical
    def test_technical_rows(self):
        self.page.set_wifi_data(FULL)
        self.assertEqual(self._row(self.page._tech_rows, "Wi-Fi raw"), "reported")
        self.assertIn("SSID: HomeNet-5G",
                      self.page._tech_rows._values["Raw mWifiInfo"].text())
        self.assertIn("default via 192.168.1.1",
                      self._row(self.page._tech_rows, "Default route"))
        self.assertIn("fe80::/64", self._row(self.page._tech_rows, "IPv6 route"))
        self.assertEqual(self._row(self.page._tech_rows, "Mobile data"), "enabled")
        self.assertIn("wlan0 ipv4", self.page._tech_rows._values["Raw ip addr"].text())

    def test_technical_rows_blank_when_missing(self):
        self.page.set_wifi_data(NO_WIFI)
        for label in ("Wi-Fi raw", "Default route", "IPv6 route", "Mobile data",
                      "DNS mode"):
            self.assertEqual(self._row(self.page._tech_rows, label), "—")
        self.assertEqual(self.page._tech_rows._values["Raw mWifiInfo"].text(), "—")

    # ------------------------------------------------------------ refresh
    def test_inspect_is_single_flight(self):
        self.page._running = True
        self.page._inspect()
        self.assertTrue(self.page._inspect_btn.isEnabled())
        self.assertTrue(self.page._refresh_btn.isEnabled())


class NetworkThemeTests(unittest.TestCase):
    def tearDown(self):
        theme.apply_palette("Dark (default)", "#0F84FF", 13)
        APP.processEvents()

    def test_theme_and_accent_keep_readings(self):
        page = NetworkPage()
        page.show()
        QTest.qWait(60)
        page.set_wifi_data(FULL)
        before = page._wifi_value.text()

        theme.apply_palette("Light", "#22D3EE", 13)
        QTest.qWait(60)
        APP.processEvents()

        self.assertEqual(page._wifi_value.text(), before)
        self.assertEqual(T.ACCENT, "#22D3EE")
        self.assertEqual(page._wifi_pill.text_value(), "Good")
        self.assertFalse(page.grab().isNull())
        page.close()
        page.deleteLater()

    def test_page_survives_resizing(self):
        page = NetworkPage()
        page.show()
        page.set_wifi_data(FULL)
        page.set_ping_result({"loss": 0, "min": 1.0, "avg": 2.0, "max": 3.0},
                             "8.8.8.8", "")
        for width, height in ((700, 900), (1035, 1200), (1246, 700)):
            with self.subTest(width=width):
                page.resize(width, height)
                QTest.qWait(30)
                APP.processEvents()
                self.assertFalse(page.grab().isNull())
        page.close()
        page.deleteLater()


class NetworkNavigationTests(unittest.TestCase):
    def setUp(self):
        from core.store import Store
        from ui.main_window import MainWindow

        self.adb = MagicMock()
        self.adb.serial = "TEST123"
        self.adb.transport = "usb"
        self.adb.sh.return_value = MagicMock(out="", ok=False, rc=1)
        self.win = MainWindow(self.adb, Store())
        self.win.resize(1246, 778)
        self.win.mon.stop()
        self.win.mon.wait(3000)
        APP.processEvents()

    def tearDown(self):
        self.win.mon.stop()
        self.win.mon.wait(3000)
        APP.processEvents()
        self.win.close()
        self.win.deleteLater()
        APP.processEvents()

    def _current_page(self):
        widget = self.win.stack.currentWidget()
        inner = getattr(widget, "widget", None)
        return inner() if callable(inner) else widget

    def test_navigation_marks_the_connection(self):
        self.win.on_nav("network")
        QTest.qWait(200)
        APP.processEvents()
        self.assertIs(self._current_page(), self.win.network_page)
        self.assertEqual(self.win.current_key, "network")
        self.assertEqual(self.win.network_page._conn_pill.text_value(),
                         "Device connected")

    def test_disconnect_clears_the_page(self):
        page = self.win.network_page
        page.set_connection(True, "TEST123")
        page.set_wifi_data(FULL)
        self.win.on_status("error", "device offline")
        APP.processEvents()
        self.assertEqual(page._wifi_value.text(), "No data")
        self.assertEqual(page._conn_pill.text_value(), "No device")
        self.assertEqual(page._cfg_rows._values["Gateway"].text(), "—")
        self.assertEqual(page._internet_pill.text_value(), "Not measured")


class NetworkParserTests(unittest.TestCase):
    TEXT = (
        "@@wifi\n"
        "mWifiInfo SSID: \"TestNet 5G\", RSSI: -55, Link speed: 72Mbps, "
        "Frequency: 5180MHz, Wi-Fi standard: 11ac\n"
        "@@dns\n192.168.1.1\n8.8.8.8\nopportunistic\none.one.one.one\n"
        "@@mobile\nVerizon\nLTE\nREADY\n"
        "@@mobile_data\n1\n"
        "@@addr\n"
        "2: wlan0: <BROADCAST,MULTICAST,UP> mtu 1500\n"
        "    link/ether 02:00:00:00:00:01 brd ff:ff:ff:ff:ff:ff\n"
        "    inet 192.168.1.42/24 brd 192.168.1.255 scope global wlan0\n"
        "@@addr6\n"
        "2: wlan0: <BROADCAST,MULTICAST,UP> mtu 1500\n"
        "    inet6 fe80::a1b2:c3d4/64 scope link\n"
        "@@route\n"
        "default via 192.168.1.1 dev wlan0 proto dhcp src 192.168.1.42\n"
        "@@route6\n"
        "fe80::/64 dev wlan0 proto kernel metric 256\n"
    )

    def test_new_wifi_keys(self):
        from core import parsers as P
        data = P.parse_wifi(self.TEXT)
        self.assertEqual(data["ssid"], "TestNet 5G")
        self.assertEqual(data["dns_servers"], ["192.168.1.1", "8.8.8.8"])
        self.assertEqual(data["private_dns_mode"], "opportunistic")
        self.assertEqual(data["private_dns_specifier"], "one.one.one.one")
        self.assertEqual(data["carrier"], "Verizon")
        self.assertEqual(data["net_type"], "LTE")
        self.assertEqual(data["sim_state"], "READY")
        self.assertIs(data["mobile_data"], True)
        self.assertEqual(data["route"]["gateway"], "192.168.1.1")
        self.assertEqual(data["route"]["dev"], "wlan0")

    def test_addresses_parsed(self):
        from core import parsers as P
        data = P.parse_wifi(self.TEXT)
        self.assertEqual(data["addr4"],
                         [{"iface": "wlan0", "cidr": "192.168.1.42/24",
                           "family": "ipv4"}])
        self.assertEqual(data["addr6"][0]["cidr"], "fe80::a1b2:c3d4/64")
        self.assertEqual(data["addr6"][0]["family"], "ipv6")

    def test_legacy_keys_still_parse(self):
        from core import parsers as P
        data = P.parse_wifi(self.TEXT)
        self.assertEqual(data["rssi"], "-55")
        self.assertEqual(data["speed"], "72")
        self.assertEqual(data["freq"], "5180")
        self.assertIn("11ac", data["std"])
        self.assertIn("192.168.1.1", data["dns"])
        self.assertEqual(len(data["mobile"]), 3)

    def test_missing_sections_do_not_crash(self):
        from core import parsers as P
        data = P.parse_wifi("")
        self.assertIsNone(data["ssid"])
        self.assertIsNone(data["rssi"])
        self.assertEqual(data["addr4"], [])
        self.assertIsNone(data["mobile_data"])
        self.assertEqual(data["route"]["gateway"], None)

    def test_unknown_ssid_is_none(self):
        from core import parsers as P
        data = P.parse_wifi("@@wifi\nmWifiInfo SSID: <unknown ssid>, RSSI: -70\n")
        self.assertIsNone(data["ssid"])
        self.assertEqual(data["rssi"], "-70")

    def test_parse_ip_addr_and_routes_directly(self):
        from core import parsers as P
        entries = P.parse_ip_addr("3: rmnet_data0: <UP> mtu 1400\n"
                                  "    inet 10.0.0.5/30 scope global rmnet_data0\n")
        self.assertEqual(entries[0]["iface"], "rmnet_data0")
        self.assertEqual(entries[0]["family"], "ipv4")
        routes = P.parse_routes("default via 10.0.0.1 dev rmnet_data0\n"
                                "10.0.0.0/30 dev rmnet_data0 scope link\n")
        self.assertEqual(routes["gateway"], "10.0.0.1")
        self.assertEqual(len(routes["lines"]), 2)


if __name__ == "__main__":
    unittest.main()
