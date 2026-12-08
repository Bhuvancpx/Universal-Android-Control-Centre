"""Content header: page title, subtitle, device identity, status and actions.

Geometry from the recovered render: 63 px band with a hairline bottom border,
page title ~21 px, muted subtitle, and a right cluster of status pill, device
label, Refresh and Settings.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from .. import tokens as T
from .pills import Pill


class HeaderBar(QFrame):
    refresh_clicked = Signal()
    settings_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("headerBar")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(T.HEADER_H)
        self.setStyleSheet(
            f"QFrame#headerBar {{ background: {T.BG}; border-bottom: 1px solid {T.BORDER}; }}"
            f"QLabel {{ background: transparent; }}"
        )

        h = QHBoxLayout(self)
        h.setContentsMargins(T.CONTENT_PAD_L, 10, T.CONTENT_PAD_R, 10)
        h.setSpacing(12)

        self.title = QLabel("Dashboard")
        self.title.setStyleSheet(f"color: {T.TEXT}; font-size: {T.TYPE_TITLE}px; font-weight: 700;")
        self.subtitle = QLabel("Live device overview and system health")
        self.subtitle.setStyleSheet(f"color: {T.MUTED}; font-size: 12px;")

        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(1)
        left.addWidget(self.title)
        left.addWidget(self.subtitle)

        self.status_pill = Pill("No device", "muted")
        self.status_pill.setAccessibleName("Connection status")

        self.device_label = QLabel("—")
        self.device_label.setStyleSheet(f"color: {T.MUTED}; font-size: 12px;")
        self.device_label.setAccessibleName("Connected device")

        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.setCursor(Qt.PointingHandCursor)
        self.refresh_btn.setAccessibleName("Refresh metrics")
        self.refresh_btn.clicked.connect(self.refresh_clicked.emit)

        self.settings_btn = QPushButton("Settings")
        self.settings_btn.setCursor(Qt.PointingHandCursor)
        self.settings_btn.setAccessibleName("Settings")
        self.settings_btn.clicked.connect(self.settings_clicked.emit)

        h.addLayout(left)
        h.addStretch(1)
        h.addWidget(self.status_pill)
        h.addWidget(self.device_label)
        h.addWidget(self.refresh_btn)
        h.addWidget(self.settings_btn)

    # -- state
    def set_title(self, title: str, subtitle: str = "") -> None:
        self.title.setText(title)
        self.subtitle.setText(subtitle)
        self.subtitle.setVisible(bool(subtitle))

    def set_connected(self, connected: bool, identity: str = "") -> None:
        self.status_pill.set_tone("success" if connected else "muted")
        self.status_pill.set_text("Device connected" if connected else "No device")
        self.device_label.setText(identity or "—")

    def set_device_identity(self, model: str, serial: str | None) -> None:
        self.device_label.setText(f"{model} · {serial}" if serial else (model or "—"))
