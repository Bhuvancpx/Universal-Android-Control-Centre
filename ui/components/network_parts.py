"""Painted widgets for the Network Monitor page.

The meter reads the live design tokens at paint time, so a theme or accent
change repaints it without rebuilding the page (`retint()` is called by
ui.theme for every live window).

A missing reading paints the empty track and no fill: an unknown signal is never
drawn as a weak or a strong link.
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from .. import tokens as T

# RSSI bands used for the assessment pill and the meter tone (dBm).
RSSI_STRONG, RSSI_GOOD, RSSI_FAIR = -50.0, -70.0, -80.0
# The meter spans a usable Wi-Fi range: -100 dBm (no link) to -40 dBm (excellent).
RSSI_MIN, RSSI_MAX = -100.0, -40.0


def rssi_state(rssi: float | None) -> tuple[str, str]:
    """(tone, label) for a signal strength; muted when it was not reported."""
    if rssi is None:
        return "muted", "N/A"
    if rssi >= RSSI_STRONG:
        return "success", "Strong"
    if rssi >= RSSI_GOOD:
        return "success", "Good"
    if rssi >= RSSI_FAIR:
        return "warning", "Fair"
    return "danger", "Weak"


def rssi_tone(rssi: float | None) -> str:
    tone, _ = rssi_state(rssi)
    return {"success": T.SUCCESS, "warning": T.WARNING,
            "danger": T.DANGER}.get(tone, T.MUTED)


def rssi_quality(rssi: float | None) -> float | None:
    """0..1 fill for the meter, or None when the signal was not reported."""
    if rssi is None:
        return None
    span = RSSI_MAX - RSSI_MIN
    return max(0.0, min(1.0, (float(rssi) - RSSI_MIN) / span))


class SignalMeter(QWidget):
    """Rounded signal-strength bar: fill proportional to RSSI, tinted by band."""

    def __init__(self, parent: QWidget | None = None, *, height: int = 8) -> None:
        super().__init__(parent)
        self.rssi: float | None = None
        self._bar_h = height
        self.setMinimumHeight(height)
        self.setMaximumHeight(height)
        self.setAccessibleName("Wi-Fi signal strength")

    def set_signal(self, rssi: float | None) -> None:
        self.rssi = rssi
        quality = rssi_quality(rssi)
        self.setAccessibleDescription(
            "unavailable" if quality is None
            else f"{quality * 100:.0f} percent of the usable range")
        self.update()

    def retint(self) -> None:
        self.update()

    def paintEvent(self, event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = max(2, self.width())
        h = float(self._bar_h)
        y = (self.height() - h) / 2.0

        shape = QPainterPath()
        shape.addRoundedRect(QRectF(0, y, w, h), h / 2, h / 2)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(T.TRACK))
        p.drawPath(shape)

        quality = rssi_quality(self.rssi)
        if quality:
            p.save()
            p.setClipPath(shape)
            p.fillRect(QRectF(0, y, w * quality, h), QColor(rssi_tone(self.rssi)))
            p.restore()
        p.end()
