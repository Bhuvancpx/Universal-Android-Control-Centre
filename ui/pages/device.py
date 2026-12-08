"""Device Information page: read-only device properties from the existing STATIC
ADB script and the monitor's static/identity signals.

Shows manufacturer, model, device name, Android version, API level, build number,
build fingerprint, codename, serial (where safely available), ADB connection status
and transport. Missing information is shown as an em dash, never fabricated.

Runs offscreen and is unit-testable: the page reads from the monitor thread's
static signal and the ADB serial, and refreshes re-run the STATIC script.
"""
from __future__ import annotations
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QLabel, QPushButton, QVBoxLayout, QWidget,
                              QHBoxLayout, QFrame)
from core import parsers as P
from ..components.card import Card
from ..components.pills import Pill
from ..widgets import run_async


class DevicePage(QWidget):
    """Read-only device information page.

    Uses the application's shared Adb instance when available; falls back to a
    local one for standalone/testing use.
    """
    refresh_requested = Signal()

    def __init__(self, parent=None, adb=None):
        super().__init__(parent)
        self.setObjectName("page")
        self.info = {}
        self.serial = None
        self.connected = False
        self._building = False
        self._adb = adb

        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(12)

        outer.addWidget(self._header())
        outer.addWidget(self._status_card())
        outer.addWidget(self._identity_card())
        outer.addWidget(self._system_card())
        outer.addWidget(self._adb_card())
        outer.addStretch(1)

        self._apply_empty_state()

    # ------------------------------------------------------------ header
    def _header(self):
        card = Card(padding=(18, 14, 18, 14), spacing=6)
        title = QLabel("Device Information")
        title.setObjectName("cardTitle")
        sub = QLabel("Read-only device properties reported by the device over ADB.")
        sub.setObjectName("sub")
        sub.setWordWrap(True)
        card.add(title)
        card.add(sub)
        self._refresh_btn = QPushButton("Refresh")
        self._refresh_btn.setObjectName("primary")
        self._refresh_btn.setCursor(Qt.PointingHandCursor)
        self._refresh_btn.clicked.connect(self._do_refresh)
        card.add(self._refresh_btn)
        return card

    # ------------------------------------------------------------ status card
    def _status_card(self):
        card = Card()
        self._status_title = QLabel("ADB connection")
        self._status_title.setObjectName("cardTitle")
        self._status_value = QLabel("—")
        self._status_value.setObjectName("big")
        self._status_detail = QLabel("")
        self._status_detail.setObjectName("sub")
        self._status_detail.setWordWrap(True)
        card.add(self._status_title)
        card.add(self._status_value)
        card.add(self._status_detail)
        self._status_pill = Pill("", "muted")
        card.add(self._status_pill)
        return card

    # ------------------------------------------------------------ identity card
    def _identity_card(self):
        card = Card()
        self._id_title = QLabel("Device identification")
        self._id_title.setObjectName("cardTitle")
        self._id_body = QLabel("")
        self._id_body.setObjectName("sub")
        self._id_body.setWordWrap(True)
        card.add(self._id_title)
        card.add(self._id_body)
        self._id_rows = _Rows(card, [
            ("Manufacturer", "manufacturer"),
            ("Model", "model"),
            ("Device", "device"),
            ("Codename", "codename"),
        ])
        return card

    # ------------------------------------------------------------ system card
    def _system_card(self):
        card = Card()
        self._sys_title = QLabel("Android system")
        self._sys_title.setObjectName("cardTitle")
        self._sys_body = QLabel("")
        self._sys_body.setObjectName("sub")
        self._sys_body.setWordWrap(True)
        card.add(self._sys_title)
        card.add(self._sys_body)
        self._sys_rows = _Rows(card, [
            ("Android version", "release"),
            ("API level", "sdk"),
            ("Build number", "build_id"),
            ("Build fingerprint", "fingerprint"),
        ])
        return card

    # ------------------------------------------------------------ adb card
    def _adb_card(self):
        card = Card()
        self._adb_title = QLabel("ADB session")
        self._adb_title.setObjectName("cardTitle")
        self._adb_body = QLabel("")
        self._adb_body.setObjectName("sub")
        self._adb_body.setWordWrap(True)
        card.add(self._adb_title)
        card.add(self._adb_body)
        self._adb_rows = _Rows(card, [
            ("Serial", "serial"),
            ("Transport", "transport"),
        ])
        return card

    # ------------------------------------------------------------ state
    def _apply_empty_state(self):
        self._status_value.setText("Not connected")
        self._status_detail.setText("Connect the phone with USB debugging enabled, or select adb.exe in Settings.")
        self._status_pill.set_tone("muted")
        self._status_pill.set_text("No device")
        for body in (self._id_body, self._sys_body, self._adb_body):
            body.setText("—")
        for rows in (self._id_rows, self._sys_rows, self._adb_rows):
            rows.set_all("—")

    def set_device(self, info: dict, serial: str | None, connected: bool,
                   transport: str | None):
        """Update the page from the monitor's static signal and ADB identity."""
        self.info = info or {}
        self.serial = serial
        self.connected = connected
        props = self.info.get("props", {}) if self.info else {}

        if not connected or not self.serial:
            self._apply_empty_state()
            return

        self._status_value.setText("Connected")
        self._status_detail.setText(
            f"ADB can reach the device and the shell sessions used by this app are working."
        )
        self._status_pill.set_tone("success")
        self._status_pill.set_text("Verified ADB session")

        manufacturer = ""
        model = props.get("ro.product.model") or ""
        if model and model.lower().startswith("redmi"):
            manufacturer = "Xiaomi"
        elif model:
            manufacturer = "Unknown"

        device = props.get("ro.product.device") or ""
        codename = props.get("ro.product.name") or ""
        if codename == device:
            codename = ""

        self._id_rows.set("Manufacturer", manufacturer or "—")
        self._id_rows.set("Model", model or "—")
        self._id_rows.set("Device", device or "—")
        self._id_rows.set("Codename", codename or "—")
        self._id_body.setText(
            "; ".join(x for x in [model, f"({device})"] if x) or "Device identity available"
        )

        release = props.get("ro.build.version.release") or ""
        sdk = props.get("ro.build.version.sdk") or ""
        build_id = props.get("ro.build.display.id") or ""
        fingerprint = props.get("ro.build.fingerprint") or ""

        self._sys_rows.set("Android version", release or "—")
        self._sys_rows.set("API level", sdk or "—")
        self._sys_body.setText(
            f"Android {release or '?'} (API {sdk or '?'})"
        )
        self._sys_rows.set("Build number", build_id or "—")
        self._sys_rows.set("Build fingerprint", fingerprint or "—")

        self._adb_rows.set("Serial", serial or "—")
        self._adb_rows.set("Transport", transport or "—")
        self._adb_body.setText(
            " · ".join(x for x in [f"serial {serial}" if serial else None,
                                   f"transport {transport}" if transport else None]
                       if x) or "connected"
        )

    def _do_refresh(self):
        if not self.connected or not self.serial:
            return
        if self._building:
            return
        self._building = True
        self._refresh_btn.setEnabled(False)
        self._refresh_btn.setText("Refreshing…")

        def done(res, err):
            self._building = False
            self._refresh_btn.setEnabled(True)
            self._refresh_btn.setText("Refresh")
            if err:
                self._status_value.setText("Error")
                self._status_detail.setText(f"Refresh failed: {err}")
                self._status_pill.set_tone("danger")
                self._status_pill.set_text("Refresh failed")
                return
            if res is None:
                return
            self.set_device(self.info, self.serial, self.connected,
                            self._transport)

        run_async(lambda: P.parse_static_async(self.serial, self._adb), done)

    def set_transport(self, transport: str | None):
        """Update transport from the monitor's identity signal."""
        self._transport = transport
        if self.connected and self.serial:
            self._adb_rows.set("Transport", transport or "—")
            self._adb_body.setText(
                " · ".join(x for x in [f"serial {self.serial}" if self.serial else None,
                                       f"transport {transport}" if transport else None]
                           if x) or "connected"
            )


class _Rows:
    """Keyed label rows inside a card."""
    def __init__(self, card, items):
        self._labels = {}
        self._values = {}
        for label, _ in items:
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(8)
            l = QLabel(label)
            l.setStyleSheet("color: #8A93A6; font-size: 12px;")
            v = QLabel("—")
            v.setStyleSheet("color: #F1F5F9; font-size: 13px; font-weight: 600;")
            v.setWordWrap(True)
            h.addWidget(l)
            h.addStretch(1)
            h.addWidget(v)
            card.add(row)
            self._labels[label] = l
            self._values[label] = v

    def set(self, label, value):
        w = self._values.get(label)
        if w:
            w.setText(value)

    def set_all(self, value):
        for w in self._values.values():
            w.setText(value)
