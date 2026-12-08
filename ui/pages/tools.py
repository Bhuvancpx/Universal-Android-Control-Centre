"""System Tools page: device information shortcuts, ADB status, and safe system operations.

Provides quick access to device information, ADB connection status, and existing
safe operations from the engine. No experimental tweaks or destructive commands.

Runs offscreen and is unit-testable.
"""
from __future__ import annotations
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QLabel, QPushButton, QVBoxLayout, QWidget,
                              QHBoxLayout, QFrame)
from ..components.card import Card
from ..components.pills import Pill
from ..widgets import run_async


class ToolsPage(QWidget):
    """System tools page with device info shortcuts and ADB status."""
    refresh_requested = Signal()

    def __init__(self, parent=None, adb=None, store=None):
        super().__init__(parent)
        self.setObjectName("page")
        self._adb = adb
        self._store = store

        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(12)

        outer.addWidget(self._header())
        outer.addWidget(self._adb_card())
        outer.addWidget(self._device_info_card())
        outer.addWidget(self._quick_actions_card())
        outer.addStretch(1)

        self._apply_state()

    # ------------------------------------------------------------ header
    def _header(self):
        card = Card(padding=(18, 14, 18, 14), spacing=6)
        title = QLabel("System Tools")
        title.setObjectName("cardTitle")
        sub = QLabel(
            "Quick access to device information, ADB connection status, and "
            "system operations. All operations are read-only or safely reversible."
        )
        sub.setObjectName("sub")
        sub.setWordWrap(True)
        card.add(title)
        card.add(sub)
        return card

    # ------------------------------------------------------------ ADB
    def _adb_card(self):
        card = Card()
        adb_title = QLabel("ADB connection")
        adb_title.setObjectName("cardTitle")
        self._adb_value = QLabel("—")
        self._adb_value.setObjectName("big")
        self._adb_detail = QLabel("")
        self._adb_detail.setObjectName("sub")
        self._adb_detail.setWordWrap(True)
        card.add(adb_title)
        card.add(self._adb_value)
        card.add(self._adb_detail)
        self._adb_pill = Pill("", "muted")
        card.add(self._adb_pill)
        return card

    # ------------------------------------------------------------ device info
    def _device_info_card(self):
        card = Card(spacing=8)
        info_title = QLabel("Device information shortcuts")
        info_title.setObjectName("cardTitle")
        info_title.setStyleSheet("color: #8A93A6; font-size: 11px; font-weight: 600;")
        card.add(info_title)

        self._device_rows = _Rows(card, [
            ("Model", "model"),
            ("Device", "device"),
            ("Android", "android"),
            ("Build", "build"),
            ("Serial", "serial"),
            ("Transport", "transport"),
        ])
        return card

    # ------------------------------------------------------------ quick actions
    def _quick_actions_card(self):
        card = Card(spacing=8)
        qa_title = QLabel("Quick actions")
        qa_title.setObjectName("cardTitle")
        qa_title.setStyleSheet("color: #8A93A6; font-size: 11px; font-weight: 600;")
        card.add(qa_title)

        row1 = QWidget()
        h1 = QHBoxLayout(row1)
        h1.setContentsMargins(0, 0, 0, 0)
        h1.setSpacing(8)
        self._refresh_btn = QPushButton("Refresh device info")
        self._refresh_btn.setObjectName("primary")
        self._refresh_btn.setCursor(Qt.PointingHandCursor)
        self._refresh_btn.clicked.connect(self._refresh)
        h1.addWidget(self._refresh_btn)
        self._open_reports_btn = QPushButton("Open reports folder")
        self._open_reports_btn.setObjectName("secondary")
        self._open_reports_btn.setCursor(Qt.PointingHandCursor)
        h1.addWidget(self._open_reports_btn)
        h1.addStretch(1)
        card.body.addWidget(row1)

        row2 = QWidget()
        h2 = QHBoxLayout(row2)
        h2.setContentsMargins(0, 0, 0, 0)
        h2.setSpacing(8)
        self._open_data_btn = QPushButton("Open data folder")
        self._open_data_btn.setObjectName("secondary")
        self._open_data_btn.setCursor(Qt.PointingHandCursor)
        h2.addWidget(self._open_data_btn)
        h2.addStretch(1)
        card.body.addWidget(row2)

        self._status_label = QLabel("")
        self._status_label.setObjectName("sub")
        self._status_label.setWordWrap(True)
        card.body.addWidget(self._status_label)
        return card

    # ------------------------------------------------------------ state
    def _apply_state(self):
        self._adb_value.setText("Not connected")
        self._adb_detail.setText("Connect the device with USB debugging enabled.")
        self._adb_pill.set_tone("muted")
        self._adb_pill.set_text("No device")
        self._device_rows.set_all("—")
        self._status_label.setText("")

    def set_device_info(self, info: dict, serial: str, connected: bool,
                         transport: str = None):
        """Update the page from device information."""
        if not connected or not serial:
            self._apply_state()
            return

        self._adb_value.setText("Connected")
        self._adb_detail.setText(
            f"ADB can reach the device and shell sessions are working."
        )
        self._adb_pill.set_tone("success")
        self._adb_pill.set_text("Verified ADB session")

        props = info.get("props", {}) if info else {}
        self._device_rows.set("Model", props.get("ro.product.model") or "—")
        self._device_rows.set("Device", props.get("ro.product.device") or "—")
        self._device_rows.set("Android",
                              props.get("ro.build.version.release") or "—")
        self._device_rows.set("Build",
                              props.get("ro.build.display.id") or "—")
        self._device_rows.set("Serial", serial)
        self._device_rows.set("Transport", transport or "—")

    def _refresh(self):
        self._status_label.setText("Refresh requested — updating device info…")
        self.refresh_requested.emit()

    def set_status(self, message: str):
        self._status_label.setText(message)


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
