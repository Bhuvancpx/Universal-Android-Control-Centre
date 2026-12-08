"""Painted widgets for the Storage Analyzer page.

Both widgets read the live design tokens at paint time, so a theme or accent
change repaints them without rebuilding the page (`retint()` is called by
ui.theme for every live window).

Neither widget invents data: a missing reading paints an empty track, never a
plausible-looking bar.
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from .. import theme
from .. import tokens as T

# Same split the rest of the app uses for /data advice (core.health):
# free > 20% healthy, 10-20% tight, below 10% critical.
FREE_WARNING, FREE_DANGER = 20.0, 10.0


def storage_tone(free_pct: float | None) -> str:
    """Token colour for a free-space percentage."""
    if free_pct is None:
        return T.MUTED
    if free_pct < FREE_DANGER:
        return T.DANGER
    if free_pct < FREE_WARNING:
        return T.WARNING
    return T.SUCCESS


class StorageDonut(QWidget):
    """Large capacity donut: the used share as an arc, the percentage centred.

    The arc and the number are the same reading. A missing reading paints the
    track only and an em dash.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.used_pct: float | None = None
        self.free_pct: float | None = None
        self.setFixedSize(150, 150)
        self.setAccessibleName("Storage used")

    def set_usage(self, used_pct: float | None, free_pct: float | None = None) -> None:
        self.used_pct = used_pct
        self.free_pct = free_pct
        self.setAccessibleDescription(
            "unavailable" if used_pct is None else f"{used_pct:.0f} percent used")
        self.update()

    def retint(self) -> None:
        self.update()

    def paintEvent(self, event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        side = min(self.width(), self.height())
        rect = QRectF(11, 11, side - 22, side - 22)

        track = QPen(QColor(T.TRACK), 10)
        track.setCapStyle(Qt.RoundCap)
        p.setPen(track)
        p.drawArc(rect, 90 * 16, -360 * 16)

        tone = storage_tone(self.free_pct)
        if self.used_pct is not None and self.used_pct > 0:
            arc = QPen(QColor(tone), 10)
            arc.setCapStyle(Qt.RoundCap)
            p.setPen(arc)
            p.drawArc(rect, 90 * 16,
                      -int(360 * min(100.0, self.used_pct) / 100.0) * 16)

        value = QFont("Segoe UI")
        value.setPixelSize(theme.scaled(29))
        value.setWeight(QFont.Weight.Bold)
        p.setFont(value)
        p.setPen(QColor(T.TEXT if self.used_pct is not None else T.MUTED))
        p.drawText(rect.adjusted(0, -7, 0, -7), int(Qt.AlignCenter),
                   "—" if self.used_pct is None else f"{self.used_pct:.0f}%")

        cap = QFont("Segoe UI")
        cap.setPixelSize(theme.scaled(9))
        cap.setWeight(QFont.Weight.DemiBold)
        cap.setLetterSpacing(QFont.AbsoluteSpacing, 1.4)
        p.setFont(cap)
        p.setPen(QColor(T.MUTED))
        p.drawText(rect.adjusted(0, 33, 0, 33), int(Qt.AlignCenter), "USED")
        p.end()


class StorageBar(QWidget):
    """Rounded proportional bar.

    `segments` is a list of (label, value, token-attribute) where the value is
    in the same unit as `total` (the page passes 1K blocks). The token attribute
    name is resolved at paint time so the bar follows the active theme.
    """

    def __init__(self, parent: QWidget | None = None, *, height: int = 10) -> None:
        super().__init__(parent)
        self._segments: list[tuple[str, float, str]] = []
        self._total: float | None = None
        self._bar_h = height
        self.setMinimumHeight(height)
        self.setMaximumHeight(height)
        self.setAccessibleName("Storage usage bar")

    def set_segments(self, segments, total: float | None) -> None:
        self._segments = [(str(label), float(value), str(attr))
                          for label, value, attr in (segments or [])
                          if value is not None and value > 0]
        self._total = float(total) if total else None
        if self._segments and self._total:
            bits = [f"{label} {value / self._total * 100:.0f}%"
                    for label, value, _ in self._segments]
        else:
            bits = ["unavailable"]
        self.setAccessibleDescription(", ".join(bits))
        self.update()

    def retint(self) -> None:
        self.update()

    @property
    def segment_labels(self) -> list[str]:
        return [label for label, _, _ in self._segments]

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

        if not self._segments or not self._total:
            p.end()
            return

        p.save()
        p.setClipPath(shape)
        x = 0.0
        for _label, value, attr in self._segments:
            width = w * min(1.0, value / self._total)
            if width <= 0:
                continue
            # `attr` is a token attribute name or an already-resolved colour.
            color = attr if attr.startswith("#") else getattr(T, attr, T.MUTED)
            p.fillRect(QRectF(x, y, width, h), QColor(color))
            x += width
            if x >= w:
                break
        p.restore()

        # Hairline separators keep adjacent tints legible.
        pen = QPen(QColor(T.SURFACE), 1)
        p.setPen(pen)
        x = 0.0
        for _label, value, _attr in self._segments[:-1]:
            x += w * min(1.0, value / self._total)
            if 0 < x < w:
                p.drawLine(int(x), int(y), int(x), int(y + h))
        p.end()
