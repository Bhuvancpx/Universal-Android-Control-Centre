"""Painted widgets for the Battery page.

Both widgets read the live design tokens at paint time, so a theme or accent
change repaints them without rebuilding the page (`retint()` is called by
ui.theme for every live window).

Neither widget invents data: a missing reading renders as an empty track/gauge,
never as a plausible-looking number.
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QWidget

from .. import theme
from .. import tokens as T

# Same thresholds the rest of the app uses (core.health / the page's status pill)
LEVEL_DANGER, LEVEL_WARNING = 9, 19        # % at or below
TEMP_WARNING, TEMP_DANGER = 40.1, 45.1     # deg C at or above
SCALE_MIN, SCALE_MAX = 0.0, 60.0


def level_tone(level: int | None) -> str:
    if level is None:
        return T.MUTED
    if level <= LEVEL_DANGER:
        return T.DANGER
    if level <= LEVEL_WARNING:
        return T.WARNING
    return T.SUCCESS


def temp_tone(temp: float | None) -> str:
    if temp is None:
        return T.MUTED
    if temp >= TEMP_DANGER:
        return T.DANGER
    if temp >= TEMP_WARNING:
        return T.WARNING
    return T.SUCCESS


class BatteryGauge(QWidget):
    """Large charge gauge: an arc, the percentage and a short caption.

    The arc and the number are the same reading; there is no second scale and
    no estimated health/score.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.level: int | None = None
        self.setFixedSize(146, 146)
        self.setAccessibleName("Battery charge level")

    def set_level(self, level: int | None) -> None:
        self.level = level
        self.setAccessibleDescription(
            "unavailable" if level is None else f"{level} percent")
        self.update()

    def retint(self) -> None:
        self.update()

    def paintEvent(self, event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        side = min(self.width(), self.height())
        rect = QRectF(11, 11, side - 22, side - 22)

        track = QPen(QColor(T.TRACK), 9)
        track.setCapStyle(Qt.RoundCap)
        p.setPen(track)
        p.drawArc(rect, 90 * 16, -360 * 16)

        tone = level_tone(self.level)
        if self.level is not None and self.level > 0:
            arc = QPen(QColor(tone), 9)
            arc.setCapStyle(Qt.RoundCap)
            p.setPen(arc)
            p.drawArc(rect, 90 * 16, -int(360 * min(100, self.level) / 100) * 16)

        value = QFont("Segoe UI")
        value.setPixelSize(theme.scaled(30))
        value.setWeight(QFont.Weight.Bold)
        p.setFont(value)
        p.setPen(QColor(T.TEXT if self.level is not None else T.MUTED))
        p.drawText(rect.adjusted(0, -8, 0, -8), int(Qt.AlignCenter),
                   "—" if self.level is None else f"{self.level}%")

        cap = QFont("Segoe UI")
        cap.setPixelSize(theme.scaled(9))
        cap.setWeight(QFont.Weight.DemiBold)
        cap.setLetterSpacing(QFont.AbsoluteSpacing, 1.4)
        p.setFont(cap)
        p.setPen(QColor(T.MUTED))
        p.drawText(rect.adjusted(0, 34, 0, 34), int(Qt.AlignCenter), "CHARGE")
        p.end()


class TemperatureScale(QWidget):
    """Horizontal safety scale: safe / warm / hot bands with the live marker.

    A missing temperature leaves the band empty and says so; it is not drawn at
    a default position.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.temp: float | None = None
        self._message = "Temperature not reported"
        self.setMinimumHeight(58)
        self.setAccessibleName("Battery temperature scale")

    def set_temp(self, temp: float | None, message: str | None = None) -> None:
        self.temp = temp
        if message:
            self._message = message
        self.setAccessibleDescription(
            "unavailable" if temp is None else f"{temp:.1f} degrees Celsius")
        self.update()

    def retint(self) -> None:
        self.update()

    def paintEvent(self, event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = max(80, self.width())
        y, h = 16.0, 8.0
        span = SCALE_MAX - SCALE_MIN

        def x_of(value: float) -> float:
            return 1 + (w - 2) * (max(SCALE_MIN, min(SCALE_MAX, value)) - SCALE_MIN) / span

        def tint(color: str, alpha: float) -> QColor:
            # QColor does not parse CSS rgba() strings; set the alpha directly.
            c = QColor(color)
            c.setAlphaF(alpha)
            return c

        p.setPen(Qt.NoPen)
        p.setBrush(QColor(T.TRACK))
        p.drawRoundedRect(QRectF(1, y, w - 2, h), 4, 4)

        bands = ((SCALE_MIN, 40.0, T.SUCCESS), (40.0, 45.0, T.WARNING), (45.0, SCALE_MAX, T.DANGER))
        for lo, hi, tone in bands:
            p.setBrush(tint(tone, 0.35))
            p.drawRect(QRectF(x_of(lo), y, x_of(hi) - x_of(lo), h))

        tick = QPen(tint(T.TEXT, 0.45), 1)
        p.setPen(tick)
        for limit in (40.0, 45.0):
            x = x_of(limit)
            p.drawLine(int(x), int(y - 3), int(x), int(y + h + 3))

        tone = temp_tone(self.temp)
        if self.temp is not None:
            x = x_of(self.temp)
            p.setPen(QPen(QColor(tone), 2))
            p.drawLine(int(x), int(y - 8), int(x), int(y + h + 8))
            p.setBrush(QColor(tone))
            p.setPen(Qt.NoPen)
            p.drawEllipse(QRectF(x - 4, y + h / 2 - 4, 8, 8))
        else:
            f = QFont("Segoe UI")
            f.setPixelSize(theme.scaled(10))
            p.setFont(f)
            p.setPen(QColor(T.MUTED))
            p.drawText(QRectF(0, y - 4, w, h + 8), int(Qt.AlignCenter), self._message)

        small = QFont("Segoe UI")
        small.setPixelSize(theme.scaled(9))
        p.setFont(small)
        p.setPen(QColor(T.MUTED))
        p.drawText(QRectF(0, y + h + 12, 60, 14), int(Qt.AlignLeft | Qt.AlignVCenter), "0 °C")
        p.drawText(QRectF(w - 70, y + h + 12, 70, 14),
                   int(Qt.AlignRight | Qt.AlignVCenter), "60 °C")
        p.drawText(QRectF(0, y + h + 12, w, 14), int(Qt.AlignCenter),
                   "safe ≤ 40 · warm 40–45 · hot > 45 °C")
        p.end()
