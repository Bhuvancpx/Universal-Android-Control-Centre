"""Connectivity and audio inspection: read-only dumps, clearly labelled."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget

from core import parsers as P
from ..widgets import Badge, Card, button, fill_table, hbox, label, make_table, run_async, scrollable, vbox

WIFI_SCRIPT = P.NET
AUDIO_SCRIPT = P.AUDIO
BLUETOOTH_SCRIPT = "dumpsys bluetooth_manager 2>/dev/null | head -n 60"
PING_SCRIPT = "ping -c 3 -W 2 1.1.1.1 2>&1; echo @@done"


class ConnectivityPage(QWidget):
    status = Signal(str, str)

    def __init__(self, adb, parent=None):
        super().__init__(parent)
        self.adb = adb

        self.refresh_btn = button("Run connectivity scan", self.refresh, "primary")
        self.badge = Badge("not scanned", "muted")
        top = hbox(self.refresh_btn, self.badge, None,
                   label("Read-only: nothing is changed by this page.", "note"))

        self.t_wifi = make_table(["Wi-Fi metric", "Value"])
        self.t_net = make_table(["Network item", "Value"])
        self.t_audio = make_table(["Audio / Bluetooth item", "Value"])
        self.ping_info = label("Ping has not been run.", "note")

        content = QWidget()
        root = vbox(margins=(22, 18, 22, 22), spacing=12)
        root.addLayout(top)
        wifi_card = Card("Wi-Fi link")
        wifi_card.add(self.t_wifi)
        root.addWidget(wifi_card)
        net_card = Card("Mobile network, DNS and reachability")
        net_card.add(self.t_net)
        net_card.add(self.ping_info)
        root.addWidget(net_card)
        audio_card = Card("Audio and Bluetooth (configuration only)")
        audio_card.add(self.t_audio)
        audio_card.add(label(
            "Audio quality cannot be measured over ADB. Only service availability, codec lists and "
            "volume values are shown; anything the shell user cannot read stays 'not readable'.", "note"))
        root.addWidget(audio_card)
        root.addStretch(1)
        content.setLayout(root)
        outer = vbox()
        outer.addWidget(scrollable(content))
        self.setLayout(outer)

    # -------------------------------------------------------------- actions
    def refresh(self):
        self.badge.set_tone("info", "scanning...")
        self.status.emit("info", "Reading network, audio and Bluetooth state from the device...")
        run_async(self._collect, self._done)

    def _collect(self):
        begin = getattr(self.adb, "begin_operation", None)
        if begin:
            sess = begin()
            try:
                net = sess.sh(WIFI_SCRIPT, timeout=45, check=False)
                audio = sess.sh(AUDIO_SCRIPT, timeout=60, check=False)
                bt = sess.sh(BLUETOOTH_SCRIPT, timeout=45, check=False)
                ping = sess.sh(PING_SCRIPT, timeout=30, check=False)
                return sess.serial, getattr(sess, "epoch", 0), net.out, audio.out, bt.out, ping.out
            finally:
                self.adb.end_operation(sess)
        net = self.adb.sh(WIFI_SCRIPT, timeout=45, check=False)
        audio = self.adb.sh(AUDIO_SCRIPT, timeout=60, check=False)
        bt = self.adb.sh(BLUETOOTH_SCRIPT, timeout=45, check=False)
        ping = self.adb.sh(PING_SCRIPT, timeout=30, check=False)
        return getattr(self.adb, "serial", None), getattr(self.adb, "selection_epoch", 0), net.out, audio.out, bt.out, ping.out

    def _done(self, res, err):
        if err is not None:
            self.badge.set_tone("bad", "failed")
            self.status.emit("err", f"Connectivity scan failed: {err}")
            return
        op_serial, op_epoch, net_out, audio_out, bt_out, ping_out = res
        if op_serial != getattr(self.adb, "serial", None) or op_epoch != getattr(self.adb, "selection_epoch", op_epoch):
            self.badge.set_tone("muted", "not scanned")
            return
        wifi = P.parse_wifi(net_out)
        ping = P.parse_ping(ping_out)
        codecs = P.codecs_found(audio_out + bt_out)

        rssi = wifi.get("rssi")
        fill_table(self.t_wifi, [
            ["SSID / link", "reported" if wifi.get("raw") else "not readable"],
            ["RSSI (dBm)", rssi if rssi is not None else "not readable"],
            ["Link speed (Mbps)", wifi.get("speed") or "not readable"],
            ["Frequency (MHz)", wifi.get("freq") or "not readable"],
            ["Wi-Fi standard", wifi.get("std") or "not reported"],
        ])

        dns = wifi.get("dns") or []
        private_mode = dns[2] if len(dns) > 2 else "not readable"
        specifier = dns[3] if len(dns) > 3 else "not readable"
        mobile = wifi.get("mobile") or []
        fill_table(self.t_net, [
            ["Private DNS mode", private_mode],
            ["Private DNS host", specifier],
            ["DNS servers", ", ".join(dns[:2]) if dns[:2] else "not reported"],
            ["Mobile operator", mobile[0] if len(mobile) > 0 and mobile[0] else "not reported / no SIM"],
            ["Network type", mobile[1] if len(mobile) > 1 and mobile[1] else "not reported"],
            ["SIM state", mobile[2] if len(mobile) > 2 and mobile[2] else "not reported"],
        ])
        if ping.get("loss") is not None:
            self.ping_info.setText(
                f"Ping 1.1.1.1 from the phone: {ping['loss']}% loss, min/avg/max "
                f"{ping.get('min')}/{ping.get('avg')}/{ping.get('max')} ms. "
                "This measures the phone's network, not the PC's.")
        else:
            self.ping_info.setText("Ping produced no parsable result - the ping tool may be restricted "
                                   "on this build (this is not a device fault).")

        audio_status = "readable" if audio_out.strip() else "not readable"
        bt_status = "readable" if bt_out.strip() else "not readable"
        fill_table(self.t_audio, [
            ["Audio service dumps", audio_status],
            ["Bluetooth service dump", bt_status],
            ["A2DP / codecs found", ", ".join(codecs) if codecs else "none listed"],
            ["Volume", self._volume(audio_out)],
        ])
        readable = sum(1 for v in (wifi.get("rssi"), audio_status == "readable", bt_status == "readable") if v)
        self.badge.set_tone("ok" if readable else "warn",
                            f"{readable}/3 sources readable")
        self.status.emit("ok", "Connectivity scan finished.")

    @staticmethod
    def _volume(text: str) -> str:
        import re
        m = re.search(r"volume is (\d+)", text or "")
        return m.group(1) if m else "not readable"
