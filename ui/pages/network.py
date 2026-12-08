"""Network Monitor page: read-only network diagnostics from the NET parser.

Sections
--------
Header        title, description, device-connection indicator, Refresh.
Connectivity  three separate states: ADB session, Wi-Fi link, internet.
Wi-Fi         SSID, signal meter and RSSI, link speed, band, IP address.
Mobile        carrier, network type, data state, SIM state, signal.
Configuration IPv4 / IPv6 addresses, gateway, DNS servers, Private DNS.
Latency       a ping the user runs explicitly, with its endpoint named.
Information   the raw readings behind every figure above.

The three connectivity states are deliberately independent. A working ADB
session says only that the debugging transport works; it is not evidence that
the phone has Wi-Fi, a carrier or internet access. "Internet" stays "Not
measured" until a latency test actually returns a reply.

Nothing here is invented: a missing property is shown as unavailable, and no
Wi-Fi credential (password, PSK, BSSID history) is ever read or displayed. The
page runs offscreen, never contacts a device on its own, and uses only the
read-only NET script and `ping`.
"""
from __future__ import annotations

import re

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QVBoxLayout, QWidget)

from core import parsers as P
from core.engine import HOST
from .. import tokens as T
from ..components.card import Card
from ..components.network_parts import SignalMeter, rssi_state, rssi_tone
from ..components.pills import Pill, tone_color
from ..widgets import run_async

ADB_NOTE = (
    "ADB, the Wi-Fi link and internet reachability are three separate "
    "measurements. A connected ADB session alone does not mean the phone can "
    "reach the internet."
)

LATENCY_NOTE = (
    "The latency test runs ping on the phone itself, so it measures the phone's "
    "route to the target — not this computer's connection."
)

WIFI_UNAVAILABLE = (
    "Wi-Fi information was not exposed by the device. Android hides SSID and "
    "signal details from the shell user on some builds even while connected."
)


def _text(text: str, *, size: int = 12, weight: int | None = None,
          muted: bool = False, wrap: bool = False, mono: bool = False) -> QLabel:
    label = QLabel(text)
    css = [f"color: {T.MUTED if muted else T.TEXT}", f"font-size: {size}px"]
    if weight:
        css.append(f"font-weight: {weight}")
    if mono:
        css.append("font-family: Consolas, 'Cascadia Mono', monospace")
    label.setStyleSheet("; ".join(css) + ";")
    label.setWordWrap(wrap)
    return label


def _section_header(title: str, caption: str = "") -> QWidget:
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(2)
    v.addWidget(_text(title, size=13, weight=600))
    cap = _text(caption, size=11, muted=True, wrap=True)
    cap.setVisible(bool(caption))
    v.addWidget(cap)
    return w


def _divider() -> QFrame:
    line = QFrame()
    line.setFixedWidth(1)
    line.setStyleSheet(f"background: {T.BORDER}; border: none;")
    return line


def _num(value) -> float | None:
    """A reading as a float, whether the parser produced a string or a number."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        match = re.search(r"-?\d+(?:\.\d+)?", value)
        if match:
            return float(match.group())
    return None


def band_for(freq_mhz: float | None) -> str | None:
    """2.4 / 5 / 6 GHz band for a channel frequency, or None when unknown."""
    if freq_mhz is None:
        return None
    if 2400 <= freq_mhz <= 2500:
        return "2.4 GHz"
    if 4900 <= freq_mhz <= 5900:
        return "5 GHz"
    if 5925 <= freq_mhz <= 7125:
        return "6 GHz"
    return None


def _addresses(entries) -> list[str]:
    return [f"{e['iface']} {e['cidr']}" for e in (entries or [])
            if isinstance(e, dict) and e.get("iface") and e.get("cidr")]


class NetworkPage(QWidget):
    """Read-only network information page."""

    refresh_requested = Signal()

    def __init__(self, parent=None, adb=None):
        super().__init__(parent)
        self.setObjectName("page")
        self._adb = adb
        self._running = False
        self._ping_host = "8.8.8.8"
        self._wifi_data = {}
        self._net_text = ""
        self._internet: dict | None = None
        self._connected = bool(isinstance(getattr(adb, "serial", None), str)
                               and getattr(adb, "serial", None))

        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 14, 22, 18)
        outer.setSpacing(12)

        outer.addWidget(self._header())
        outer.addWidget(self._connectivity_card())
        outer.addWidget(self._wifi_card())
        outer.addWidget(self._mobile_card())
        outer.addWidget(self._configuration_card())
        outer.addWidget(self._latency_card())
        outer.addWidget(self._information_card())
        outer.addStretch(1)

        self._apply_empty_state()
        self.set_connection(self._connected,
                            getattr(adb, "serial", None) if self._connected else "")

    # ------------------------------------------------------------ header
    def _header(self) -> QWidget:
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(2, 0, 2, 0)
        h.setSpacing(12)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        col.addWidget(_text("Network monitor", size=17, weight=700))
        col.addWidget(_text(
            "ADB transport, Wi-Fi link, mobile network, addresses and a latency "
            "test, read live from this device. Read-only — no setting is "
            "changed and no credential is read.",
            size=12, muted=True, wrap=True))

        self._conn_pill = Pill("No device", "muted")
        self._conn_pill.setAccessibleName("Device connection")
        self._refresh_btn = QPushButton("Refresh")
        self._refresh_btn.setObjectName("primary")
        self._refresh_btn.setCursor(Qt.PointingHandCursor)
        self._refresh_btn.setAccessibleName("Refresh network readings")
        self._refresh_btn.clicked.connect(self._inspect)

        h.addLayout(col, 1)
        h.addWidget(self._conn_pill, 0, Qt.AlignVCenter)
        h.addWidget(self._refresh_btn, 0, Qt.AlignVCenter)
        return row

    # ------------------------------------------------------------ connectivity
    def _connectivity_card(self) -> Card:
        card = Card(padding=(16, 14, 16, 14), spacing=10)
        card.add(_section_header(
            "Connectivity overview",
            "Three independent states. None of them is inferred from another."))

        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(18)
        self._adb_value, self._adb_pill = self._state(h, "ADB SESSION")
        h.addWidget(_divider())
        self._link_value, self._wifi_link_pill = self._state(h, "WI-FI LINK")
        h.addWidget(_divider())
        self._internet_value, self._internet_pill = self._state(h, "INTERNET")
        card.add(row)
        card.add(_text(ADB_NOTE, size=10, muted=True, wrap=True))
        return card

    def _state(self, layout: QHBoxLayout, caption: str) -> tuple[QLabel, Pill]:
        block = QWidget()
        v = QVBoxLayout(block)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)
        v.addWidget(_text(caption, size=9, weight=600, muted=True))
        value = _text("—", size=14, weight=600, wrap=True)
        v.addWidget(value)
        pill = Pill("", "muted")
        pill.setAccessibleName(caption.title())
        v.addWidget(pill, 0, Qt.AlignLeft)
        layout.addWidget(block, 1)
        return value, pill

    # ------------------------------------------------------------ Wi-Fi
    def _wifi_card(self) -> Card:
        card = Card(padding=(16, 14, 16, 14), spacing=8)
        card.add(_section_header(
            "Wi-Fi", "SSID, signal strength, negotiated link speed and band."))

        head = QWidget()
        h = QHBoxLayout(head)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(12)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        self._wifi_ssid = _text("Not inspected", size=20, weight=700, wrap=True)
        self._wifi_value = _text("No data", size=12, muted=True, wrap=True)
        col.addWidget(self._wifi_ssid)
        col.addWidget(self._wifi_value)
        self._wifi_pill = Pill("", "muted")
        self._wifi_pill.setAccessibleName("Wi-Fi signal")
        h.addLayout(col, 1)
        h.addWidget(self._wifi_pill, 0, Qt.AlignTop)
        card.add(head)

        self._signal_meter = SignalMeter()
        self._signal_meter.setMinimumWidth(180)
        card.add(self._signal_meter)

        self._wifi_rows = _Rows()
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(28)
        grid.setVerticalSpacing(6)
        for i, label in enumerate(("Signal", "Link speed", "Frequency", "Band",
                                   "Standard", "IP address")):
            grid.addWidget(self._wifi_rows.row(label), i // 2, i % 2)
        holder = QWidget()
        holder.setLayout(grid)
        card.add(holder)

        self._wifi_detail = _text("", size=11, muted=True, wrap=True)
        card.add(self._wifi_detail)
        return card

    # ------------------------------------------------------------ mobile
    def _mobile_card(self) -> Card:
        card = Card(padding=(16, 14, 16, 14), spacing=8)
        card.add(_section_header(
            "Mobile network",
            "Carrier and radio state come from system properties; they can be "
            "absent on Wi-Fi-only devices or when the shell user cannot read them."))

        self._mobile_rows = _Rows()
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(28)
        grid.setVerticalSpacing(6)
        for i, label in enumerate(("Carrier", "Network type", "Mobile data",
                                   "SIM state")):
            grid.addWidget(self._mobile_rows.row(label), i // 2, i % 2)
        holder = QWidget()
        holder.setLayout(grid)
        card.add(holder)

        self._mobile_note = _text("Mobile network readings were not available.",
                                  size=10, muted=True, wrap=True)
        card.add(self._mobile_note)
        return card

    # ------------------------------------------------------------ configuration
    def _configuration_card(self) -> Card:
        card = Card(padding=(16, 14, 16, 14), spacing=8)
        card.add(_section_header(
            "Network configuration",
            "Addresses read from the device's interfaces and routing table."))

        self._cfg_rows = _Rows()
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(28)
        grid.setVerticalSpacing(6)
        for i, label in enumerate(("IPv4 addresses", "IPv6 addresses", "Gateway",
                                   "DNS servers", "Private DNS", "Interfaces")):
            grid.addWidget(self._cfg_rows.row(label), i // 2, i % 2)
        holder = QWidget()
        holder.setLayout(grid)
        card.add(holder)

        # Legacy summary line: DNS / Private DNS / mobile, as one block.
        self._dns_body = _text("", size=11, muted=True, wrap=True)
        self._dns_body.setAccessibleName("DNS and mobile summary")
        card.add(self._dns_body)

        self._inspect_btn = QPushButton("Inspect Wi-Fi / DNS")
        self._inspect_btn.setObjectName("secondary")
        self._inspect_btn.setCursor(Qt.PointingHandCursor)
        self._inspect_btn.clicked.connect(self._inspect)
        card.add_row(self._inspect_btn)
        return card

    # ------------------------------------------------------------ latency
    def _latency_card(self) -> Card:
        card = Card(padding=(16, 14, 16, 14), spacing=8)
        card.add(_section_header(
            "Latency",
            "ICMP echo sent from the phone to one named endpoint."))

        head = QWidget()
        h = QHBoxLayout(head)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(12)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        self._ping_endpoint = _text("No test has run yet.", size=11, muted=True,
                                    wrap=True)
        self._ping_value = _text("—", size=18, weight=700, wrap=True)
        col.addWidget(self._ping_endpoint)
        col.addWidget(self._ping_value)
        self._ping_pill = Pill("", "muted")
        self._ping_pill.setAccessibleName("Latency test result")
        h.addLayout(col, 1)
        h.addWidget(self._ping_pill, 0, Qt.AlignTop)
        card.add(head)

        self._ping_detail = _text("", size=11, muted=True, wrap=True)
        card.add(self._ping_detail)

        controls = QWidget()
        ch = QHBoxLayout(controls)
        ch.setContentsMargins(0, 0, 0, 0)
        ch.setSpacing(8)
        self._ping_host_input = QLineEdit(self._ping_host)
        self._ping_host_input.setMaximumWidth(200)
        self._ping_host_input.setPlaceholderText("Ping target (IP or hostname)")
        self._ping_host_input.setAccessibleName("Ping target")
        ch.addWidget(self._ping_host_input)
        self._ping_btn = QPushButton("Run latency test (10 pings)")
        self._ping_btn.setObjectName("primary")
        self._ping_btn.setCursor(Qt.PointingHandCursor)
        self._ping_btn.clicked.connect(self._ping)
        ch.addWidget(self._ping_btn)
        ch.addStretch(1)
        card.add(controls)

        card.add(_text(LATENCY_NOTE, size=10, muted=True, wrap=True))
        return card

    # ------------------------------------------------------------ information
    def _information_card(self) -> Card:
        card = Card(padding=(16, 14, 16, 14), spacing=10)
        card.add(_section_header(
            "Network information",
            "Raw readings as reported by the device. Missing fields stay blank "
            "rather than being estimated."))

        self._tech_rows = _Rows()
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(28)
        grid.setVerticalSpacing(6)
        for i, label in enumerate(("ADB transport", "ADB serial", "Wi-Fi raw",
                                   "Default route", "IPv6 route", "Mobile data",
                                   "Mobile properties", "DNS mode")):
            grid.addWidget(self._tech_rows.row(label), i // 2, i % 2)
        holder = QWidget()
        holder.setLayout(grid)
        card.add(holder)
        card.add(self._tech_rows.block("Raw mWifiInfo"))
        card.add(self._tech_rows.block("Raw ip addr"))
        return card

    # ------------------------------------------------------------ state
    def _apply_empty_state(self) -> None:
        """Neutral state: nothing has been read yet."""
        self._wifi_data = {}
        self._internet = None
        self._wifi_ssid.setText("Not inspected")
        self._wifi_value.setText("No data")
        self._wifi_value.setStyleSheet(f"color: {T.MUTED}; font-size: 12px;")
        self._wifi_detail.setText("Connect the device and press Inspect Wi-Fi / DNS.")
        self._wifi_pill.set_tone("muted")
        self._wifi_pill.set_text("No device")
        self._signal_meter.set_signal(None)
        self._wifi_rows.set_all("—")
        self._mobile_rows.set_all("—")
        self._mobile_note.setText(
            "Mobile network readings were not available. "
            "The device has not been inspected yet.")
        self._mobile_note.setStyleSheet(f"color: {T.MUTED}; font-size: 10px;")
        self._cfg_rows.set_all("—")
        self._dns_body.setText("")
        self._link_value.setText("Not inspected")
        self._wifi_link_pill.set_tone("muted")
        self._wifi_link_pill.set_text("Not inspected")
        self._internet_value.setText("No test has run")
        self._internet_pill.set_tone("muted")
        self._internet_pill.set_text("Not measured")
        self._ping_endpoint.setText("No test has run yet.")
        self._ping_value.setText("—")
        self._ping_value.setStyleSheet(f"color: {T.TEXT}; font-size: 18px; font-weight: 700;")
        self._ping_detail.setText("")
        self._ping_pill.set_tone("muted")
        self._ping_pill.set_text("Not run")
        self._tech_rows.set_all("—")

    def clear(self) -> None:
        """Drop every reading so a disconnect cannot leave stale network values."""
        self._apply_empty_state()
        self.set_connection(False)

    def set_connection(self, connected: bool, detail: str = "") -> None:
        """Update the device-connection indicator in the header and overview."""
        self._connected = bool(connected)
        self._conn_pill.set_tone("success" if connected else "muted")
        self._conn_pill.set_text("Device connected" if connected else "No device")
        self._conn_pill.setToolTip(detail if connected and detail else "No ADB session")
        self._adb_pill.set_tone("success" if connected else "muted")
        self._adb_pill.set_text("Connected" if connected else "No device")
        if connected:
            self._adb_value.setText(detail or "Session ready")
            self._tech_rows.set("ADB serial", detail or "—")
            transport = getattr(self._adb, "transport", None)
            self._tech_rows.set("ADB transport", transport or "—")
        else:
            self._adb_value.setText("No ADB session")
            self._tech_rows.set("ADB serial", "—")
            self._tech_rows.set("ADB transport", "—")

    # ------------------------------------------------------------ Wi-Fi readings
    def set_wifi_data(self, data: dict):
        """Update every network reading from parsed NET output."""
        data = data or {}
        self._wifi_data = data
        rssi = _num(data.get("rssi"))
        speed = _num(data.get("speed"))
        freq = _num(data.get("freq"))
        std = data.get("std") or ""
        ssid = data.get("ssid")
        dns = [str(x) for x in (data.get("dns") or [])]
        mobile = [str(x) for x in (data.get("mobile") or [])]
        raw = data.get("raw") or ""
        addr4 = data.get("addr4") or []
        addr6 = data.get("addr6") or []

        # -- Legacy summary line, kept for the dashboard cards and its tests.
        if rssi is None and not speed and not freq:
            self._wifi_value.setText("Not available")
            self._wifi_ssid.setText("Not available")
            self._wifi_detail.setText(WIFI_UNAVAILABLE)
            self._wifi_pill.set_tone("muted")
            self._wifi_pill.set_text("Unavailable")
            self._link_value.setText("No Wi-Fi data")
            self._wifi_link_pill.set_tone("muted")
            self._wifi_link_pill.set_text("Unavailable")
        else:
            bits = []
            if rssi is not None:
                bits.append(f"RSSI {rssi:.0f} dBm")
            if speed is not None:
                bits.append(f"link {speed:.0f} Mbps")
            if freq is not None:
                bits.append(f"{freq:.0f} MHz")
            band = band_for(freq)
            if band:
                bits.append(band)
            if std:
                bits.append(std)
            self._wifi_value.setText(" · ".join(bits) if bits else "—")
            self._wifi_ssid.setText(ssid or "SSID not exposed")

            detail_bits = []
            if dns:
                detail_bits.append("DNS: " + ", ".join(dns))
            if mobile:
                detail_bits.append("Mobile: " + ", ".join(mobile))
            if raw:
                detail_bits.append(raw)
            self._wifi_detail.setText("\n".join(detail_bits) if detail_bits else "")

            tone, label = rssi_state(rssi)
            self._wifi_pill.set_tone(tone)
            self._wifi_pill.set_text(label)

            self._link_value.setText(ssid or "Wi-Fi link up")
            self._wifi_link_pill.set_tone("success")
            self._wifi_link_pill.set_text("Connected" if ssid else "Link up")

        # -- Wi-Fi rows
        self._signal_meter.set_signal(rssi)
        signal_text = "—" if rssi is None else f"{rssi:.0f} dBm"
        self._wifi_rows.set("Signal", signal_text)
        signal_label = self._wifi_rows.value_label("Signal")
        if signal_label is not None:
            signal_label.setStyleSheet(
                f"color: {rssi_tone(rssi)}; font-size: 11px;"
                " font-family: Consolas, 'Cascadia Mono', monospace;")
        self._wifi_rows.set("Link speed",
                            "—" if speed is None else f"{speed:.0f} Mbps")
        self._wifi_rows.set("Frequency",
                            "—" if freq is None else f"{freq:.0f} MHz")
        self._wifi_rows.set("Band", band_for(freq) or "—")
        self._wifi_rows.set("Standard", std or "—")
        ip4 = [e for e in addr4 if isinstance(e, dict)]
        wifi_ip = next((e["cidr"] for e in ip4
                        if str(e.get("iface", "")).startswith("wlan")), None)
        if wifi_ip is None and ip4:
            wifi_ip = ip4[0]["cidr"]
        self._wifi_rows.set("IP address", wifi_ip or "—")

        # -- Mobile
        self._set_mobile(data, mobile)

        # -- Configuration
        self._set_configuration(data, addr4, addr6, dns)

        # -- Technical
        self._set_technical(data, addr4, addr6, mobile)

        # -- Legacy DNS / mobile block (exact wording other pages rely on)
        dns_lines = []
        if dns:
            dns_lines.append("DNS servers: " + ", ".join(dns))
        if mobile:
            dns_lines.append("Mobile network: " + ", ".join(mobile))
        self._dns_body.setText(
            "\n".join(dns_lines) if dns_lines else "No DNS/mobile data available")

    def _set_mobile(self, data: dict, mobile: list[str]) -> None:
        carrier = data.get("carrier")
        net_type = data.get("net_type")
        sim_state = data.get("sim_state")
        data_state = data.get("mobile_data")

        self._mobile_rows.set("Carrier", carrier or "—")
        self._mobile_rows.set("Network type", net_type or "—")
        if data_state is None:
            self._mobile_rows.set("Mobile data", "—")
        else:
            self._mobile_rows.set("Mobile data", "On" if data_state else "Off")
        self._mobile_rows.set("SIM state", sim_state or "—")

        reported = [v for v in (carrier, net_type, sim_state) if v]
        if not reported:
            self._mobile_note.setText(
                "No carrier or radio data was reported. Wi-Fi-only devices and "
                "builds that hide telephony properties from the shell user show "
                "this state, and nothing is inferred from it.")
            self._mobile_note.setStyleSheet(f"color: {T.MUTED}; font-size: 10px;")
        else:
            self._mobile_note.setText(
                "Read from gsm.* system properties. These describe the radio "
                "state only; they do not measure throughput or coverage quality.")
            self._mobile_note.setStyleSheet(f"color: {T.MUTED}; font-size: 10px;")

    def _set_configuration(self, data: dict, addr4, addr6, dns) -> None:
        v4 = _addresses(addr4)
        v6 = _addresses(addr6)
        self._cfg_rows.set("IPv4 addresses", "\n".join(v4) if v4 else "—")
        self._cfg_rows.set("IPv6 addresses", "\n".join(v6) if v6 else "—")

        route = data.get("route") or {}
        gateway = route.get("gateway")
        dev = route.get("dev")
        if gateway:
            self._cfg_rows.set("Gateway", gateway + (f" · {dev}" if dev else ""))
        elif dev:
            self._cfg_rows.set("Gateway", f"not reported · {dev}")
        else:
            self._cfg_rows.set("Gateway", "—")

        servers = data.get("dns_servers")
        if servers is None:
            servers = [x for x in dns if re.fullmatch(r"[0-9A-Fa-f:.]+", x)
                       and ("." in x or ":" in x)]
        self._cfg_rows.set("DNS servers",
                           ", ".join(servers) if servers else "—")

        mode = data.get("private_dns_mode")
        spec = data.get("private_dns_specifier")
        if mode:
            self._cfg_rows.set("Private DNS", mode + (f" · {spec}" if spec else ""))
        else:
            self._cfg_rows.set("Private DNS", "—")

        names = []
        for entry in list(addr4) + list(addr6):
            if isinstance(entry, dict) and entry.get("iface") \
                    and entry["iface"] not in names:
                names.append(entry["iface"])
        self._cfg_rows.set("Interfaces", ", ".join(names) if names else "—")

    def _set_technical(self, data: dict, addr4, addr6, mobile) -> None:
        raw = (data.get("raw") or "").strip()
        self._tech_rows.set("Wi-Fi raw", "reported" if raw else "—")
        self._tech_rows.set("Raw mWifiInfo", raw or "—")

        route = data.get("route") or {}
        lines = route.get("lines") or []
        self._tech_rows.set("Default route", lines[0] if lines else "—")
        route6 = data.get("route6") or {}
        lines6 = route6.get("lines") or []
        self._tech_rows.set("IPv6 route", lines6[0] if lines6 else "—")

        data_state = data.get("mobile_data")
        self._tech_rows.set(
            "Mobile data", "—" if data_state is None
            else ("enabled" if data_state else "disabled"))
        self._tech_rows.set("Mobile properties", ", ".join(mobile) if mobile else "—")

        mode = data.get("private_dns_mode")
        spec = data.get("private_dns_specifier")
        bits = [x for x in (mode, spec) if x]
        self._tech_rows.set("DNS mode", " · ".join(bits) if bits else "—")

        addr_lines = [f"iface {e.get('iface')} {e.get('family')} {e.get('cidr')}"
                      for e in list(addr4 or []) + list(addr6 or [])
                      if isinstance(e, dict)]
        self._tech_rows.set("Raw ip addr",
                            "\n".join(addr_lines) if addr_lines else "—")

    # ------------------------------------------------------------ latency
    def set_ping_result(self, result: dict, host: str, raw_output: str):
        """Update the latency card from a parsed ping result."""
        result = result or {}
        loss = result.get("loss")
        rtt_min = result.get("min")
        rtt_avg = result.get("avg")
        rtt_max = result.get("max")
        self._ping_endpoint.setText(
            f"Endpoint tested: {host} — ICMP echo from the phone.")

        if loss is None:
            self._internet = {"host": host, "loss": None}
            self._ping_value.setText("Ping failed")
            self._ping_value.setStyleSheet(
                f"color: {T.DANGER}; font-size: 18px; font-weight: 700;")
            self._ping_detail.setText(
                raw_output[:500] if raw_output else
                f"No reply from {host}. The phone does not report a route to "
                "this endpoint, or ICMP is blocked.")
            self._ping_pill.set_tone("danger")
            self._ping_pill.set_text("Failed")
            self._internet_value.setText(f"No reply from {host}")
            self._internet_pill.set_tone("danger")
            self._internet_pill.set_text("No reply")
            return

        if rtt_avg is None:
            value = f"{host}: loss {loss}% · no round-trip time reported"
            detail = f"Sent 10 packets to {host}; no reply carried a time."
        else:
            parts = "/".join(
                f"{v:.1f}" if isinstance(v, (int, float)) else "—"
                for v in (rtt_min, rtt_avg, rtt_max))
            value = f"{host}: loss {loss}% · min/avg/max {parts} ms"
            detail = (f"Sent 10 packets to {host}. "
                      f"Average round-trip: {rtt_avg:.1f} ms.")

        self._ping_value.setText(value)
        self._ping_value.setStyleSheet(f"color: {T.TEXT}; font-size: 18px; font-weight: 700;")
        self._ping_detail.setText(detail)

        if loss == 0:
            tone, label = "success", "Success"
        elif loss <= 5:
            tone, label = "warning", "Minor loss"
        else:
            tone, label = "danger", "High loss"
        self._ping_pill.set_tone(tone)
        self._ping_pill.set_text(label)

        self._internet = {"host": host, "loss": loss}
        if loss >= 100:
            self._internet_value.setText(f"All packets lost to {host}")
            self._internet_pill.set_tone("danger")
            self._internet_pill.set_text("No reply")
        else:
            self._internet_value.setText(
                f"{host} replied ({loss}% loss, {rtt_avg:.0f} ms avg)"
                if rtt_avg is not None else f"{host} replied ({loss}% loss)")
            self._internet_pill.set_tone("success")
            self._internet_pill.set_text("Reachable")

    def _ping(self):
        """Run a ping latency test from the device to the entered endpoint."""
        host = self._ping_host_input.text().strip()
        if not host:
            host = self._ping_host
        if not HOST.match(host):
            QMessageBox.warning(
                self, "Invalid host",
                "Use a hostname or IP address only."
            )
            return
        self._ping_host = host
        self._ping_endpoint.setText(
            f"Endpoint: {host} — ICMP echo from the phone.")
        self._ping_value.setText("Pinging…")
        self._ping_detail.setText("")
        self._ping_pill.set_tone("info")
        self._ping_pill.set_text("Running")

        def done(res, err):
            if err:
                self._internet = {"host": host, "loss": None}
                self._ping_value.setText("Ping failed")
                self._ping_value.setStyleSheet(
                    f"color: {T.DANGER}; font-size: 18px; font-weight: 700;")
                self._ping_detail.setText(str(err))
                self._ping_pill.set_tone("danger")
                self._ping_pill.set_text("Error")
                self._internet_value.setText(f"Test error for {host}")
                self._internet_pill.set_tone("danger")
                self._internet_pill.set_text("No reply")
                return
            if res is None:
                self._internet = {"host": host, "loss": None}
                self._ping_value.setText("Ping failed")
                self._ping_value.setStyleSheet(
                    f"color: {T.DANGER}; font-size: 18px; font-weight: 700;")
                self._ping_detail.setText("No response")
                self._ping_pill.set_tone("danger")
                self._ping_pill.set_text("Failed")
                self._internet_value.setText(f"No reply from {host}")
                self._internet_pill.set_tone("danger")
                self._internet_pill.set_text("No reply")
                return
            self.set_ping_result(res, host, res.get("raw", ""))

        run_async(lambda: self._run_ping(host), done)

    # ------------------------------------------------------------ inspect
    def _inspect(self):
        """Inspect Wi-Fi, addressing and DNS information."""
        if self._running:
            return
        self._running = True
        self._inspect_btn.setEnabled(False)
        self._inspect_btn.setText("Inspecting…")
        self._refresh_btn.setEnabled(False)
        self._refresh_btn.setText("Refreshing…")

        def done(res, err):
            self._running = False
            self._inspect_btn.setEnabled(True)
            self._inspect_btn.setText("Inspect Wi-Fi / DNS")
            self._refresh_btn.setEnabled(True)
            self._refresh_btn.setText("Refresh")
            if err:
                self._wifi_value.setText("Error")
                self._wifi_detail.setText(f"Inspection failed: {err}")
                return
            if res is None:
                self._apply_empty_state()
                self.set_connection(self._connected)
                return
            self.set_wifi_data(res)

        run_async(lambda: self._fetch_net(), done)

    def _fetch_net(self):
        """Fetch Wi-Fi, addressing and DNS information from the device."""
        from core.adb import Adb
        adb = self._adb
        if adb is None:
            adb = Adb()
        if not adb.path or not adb.serial:
            return None
        try:
            r = adb.sh(P.NET, check=False)
            data = P.parse_wifi(r.out)
            data["raw"] = data.get("raw") or r.out
            return data
        except Exception:
            return None

    def _run_ping(self, host: str):
        """Run a ping test on the device and return the parsed result."""
        from core.adb import Adb
        adb = self._adb
        if adb is None:
            adb = Adb()
        if not adb.path or not adb.serial:
            return None
        try:
            r = adb.sh(f"ping -c 10 -i 0.4 -W 2 {host}", timeout=40, check=False)
            data = P.parse_ping(r.out)
            data["raw"] = r.out
            return data
        except Exception:
            return None


class _Rows:
    """Registry of reading labels used by the page's card grids.

    `row()` builds a compact key/value line; `block()` a caption above a
    wrapping raw value. Both register their value label under the same key so a
    reading can be updated (and asserted) without knowing where it sits.
    """

    def __init__(self):
        self._labels: dict[str, QLabel] = {}
        self._values: dict[str, QLabel] = {}

    def row(self, label: str) -> QWidget:
        line = QWidget()
        h = QHBoxLayout(line)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(10)
        self._labels[label] = _text(label, size=11, muted=True)
        h.addWidget(self._labels[label])
        h.addStretch(1)
        value = _text("—", size=11, mono=True)
        value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        value.setWordWrap(True)
        h.addWidget(value)
        self._values[label] = value
        return line

    def block(self, label: str) -> QWidget:
        holder = QWidget()
        v = QVBoxLayout(holder)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)
        v.addWidget(_text(label, size=11, muted=True))
        value = _text("—", size=11, mono=True, wrap=True)
        value.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        v.addWidget(value)
        self._values[label] = value
        return holder

    def value_label(self, label: str) -> QLabel | None:
        return self._values.get(label)

    def set(self, label: str, value: str) -> None:
        widget = self._values.get(label)
        if widget is not None:
            widget.setText(value)

    def set_all(self, value: str) -> None:
        for widget in self._values.values():
            # The signal value keeps its own state colour; only its text resets.
            widget.setText(value)
