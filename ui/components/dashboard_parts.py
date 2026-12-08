"""Dashboard building blocks used by ui/pages/dashboard.py.

Sizes follow the recovered render: metric cards ~239-247 x 120, health card
582 x 167, CPU/network cards 369 wide. All numeric values are placeholders
("—") until real device data arrives.
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QProgressBar,
                               QSizePolicy, QVBoxLayout, QWidget)

from .. import tokens as T
from .card import Card
from .icons import draw_icon
from .pills import Pill


class IconTile(QWidget):
    """Rounded tinted square with a painted outline icon."""

    def __init__(self, shape: str, tone: str = T.ACCENT, size: int = 28,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.shape, self.tone = shape, tone
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def set_tone(self, tone: str) -> None:
        self.tone = tone
        self.update()

    def retint(self) -> None:
        from .. import theme
        self.tone = theme.translate(self.tone)
        self.update()

    def paintEvent(self, event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(T.rgba(self.tone, 0.14)))
        p.drawRoundedRect(QRectF(self.rect()), 8, 8)
        draw_icon(p, self.shape, QRectF(self.rect()).adjusted(6, 6, -6, -6), QColor(self.tone))
        p.end()


class Meter(QProgressBar):
    """Thin rounded meter; colour follows the metric tone."""

    def __init__(self, tone: str = T.ACCENT, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setRange(0, 100)
        self.setValue(0)
        self.setTextVisible(False)
        self.setFixedHeight(6)
        self.apply_tone(tone)

    def apply_tone(self, tone: str) -> None:
        self.setStyleSheet(
            f"QProgressBar {{ background: {T.TRACK}; border: none; border-radius: 3px; }}"
            f"QProgressBar::chunk {{ background: {tone}; border-radius: 3px; }}"
        )

    def set_reading(self, pct: float | None) -> None:
        if pct is None:
            self.setValue(0)
            return
        self.setValue(max(0, min(100, int(round(pct)))))


class MetricCard(Card):
    """Uppercase label + optional badge, big value, meter and footer."""

    def __init__(self, label: str, shape: str, tone: str = T.ACCENT,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent, padding=(16, 14, 16, 14), spacing=8)
        self.setMinimumHeight(T.METRIC_CARD_H)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.base_tone = tone
        self.tone = tone

        head = QWidget()
        hh = QHBoxLayout(head)
        hh.setContentsMargins(0, 0, 0, 0)
        hh.setSpacing(8)

        self.tile = IconTile(shape, tone, 26)
        self.label = QLabel(label)
        f = self.label.font()
        f.setPixelSize(T.TYPE_CAPTION)
        f.setWeight(QFont.Weight.DemiBold)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 0.8)
        self.label.setFont(f)
        self.label.setStyleSheet(f"color: {T.MUTED};")

        self.badge = Pill("", "success")
        self.badge.setVisible(False)

        hh.addWidget(self.tile)
        hh.addWidget(self.label)
        hh.addStretch(1)
        hh.addWidget(self.badge)
        self.add(head)

        self.value = QLabel("—")
        self.value.setStyleSheet(f"color: {T.TEXT}; font-size: {T.TYPE_METRIC}px; font-weight: 700;")
        self.add(self.value)

        self.meter = Meter(tone)
        self.add(self.meter)

        self.footer = QLabel("—")
        self.footer.setStyleSheet(f"color: {T.MUTED}; font-size: {T.TYPE_CAPTION}px;")
        self.footer.setWordWrap(True)
        self.add(self.footer)

    def _set_tone(self, tone: str) -> None:
        if tone != self.tone:
            self.tone = tone
            self.tile.set_tone(tone)
            self.meter.apply_tone(tone)

    def retint(self) -> None:
        from .. import theme
        self.base_tone = theme.translate(self.base_tone)
        self.tone = theme.translate(self.tone)
        self.tile.set_tone(self.tone)
        self.meter.apply_tone(self.tone)

    def set_reading(self, value: str, pct: float | None, footer: str,
                    tone: str | None = None, badge: tuple[str, str] | None = None) -> None:
        self.value.setText(value)
        # No reading means no meter: an empty track under an em dash read as a
        # second, duplicate bar. The track only appears with a real percentage.
        self.meter.set_reading(pct)
        self.meter.setVisible(pct is not None)
        self.footer.setText(footer)
        # tone=None restores the card's own accent, so a disconnect cannot leave
        # a stale green/warning colour behind.
        self._set_tone(tone or self.base_tone)
        if badge and badge[0]:
            self.badge.set_tone(badge[1])
            self.badge.set_text(badge[0])
            self.badge.setVisible(True)
        else:
            self.badge.setVisible(False)

    def reset(self, footer: str = "No device data") -> None:
        """Back to the empty state: value, meter, badge and colour."""
        self.set_reading("—", None, footer)


class CheckRow(QWidget):
    """One health check line: label on the left, toned value on the right."""

    def __init__(self, label: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        self.label = QLabel(label)
        self.label.setStyleSheet(f"color: {T.MUTED}; font-size: 12px;")
        self.value = QLabel("—")
        self.value.setStyleSheet(f"color: {T.MUTED}; font-size: 12px; font-weight: 600;")
        self.value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        h.addWidget(self.label)
        h.addStretch(1)
        h.addWidget(self.value)

    def set_value(self, text: str, tone: str = T.MUTED) -> None:
        self.value.setText(text)
        self.value.setStyleSheet(f"color: {tone}; font-size: 12px; font-weight: 600;")


class HealthRing(QWidget):
    """Arc gauge with the score in the middle and a SCORE caption."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.score: int | None = None
        self.setFixedSize(104, 104)
        self.setAccessibleName("Device health score")

    def set_score(self, score: int | None) -> None:
        self.score = score
        self.setAccessibleDescription("unavailable" if score is None else f"{score} out of 100")
        self.update()

    def paintEvent(self, event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        side = min(self.width(), self.height())
        rect = QRectF(8, 8, side - 16, side - 16)
        track = QPen(QColor(T.TRACK), 6)
        track.setCapStyle(Qt.RoundCap)
        p.setPen(track)
        p.drawArc(rect, 90 * 16, -360 * 16)

        if self.score is None:
            color = T.MUTED
        elif self.score >= 80:
            color = T.SUCCESS
        elif self.score >= 60:
            color = T.WARNING
        else:
            color = T.DANGER
        arc = QPen(QColor(color), 6)
        arc.setCapStyle(Qt.RoundCap)
        p.setPen(arc)
        if self.score:
            p.drawArc(rect, 90 * 16, -int(360 * min(100, self.score) / 100) * 16)

        p.setPen(QColor(T.TEXT))
        f = QFont("Segoe UI")
        f.setPixelSize(24)
        f.setWeight(QFont.Weight.Bold)
        p.setFont(f)
        p.drawText(rect.adjusted(0, -2, 0, -2), int(Qt.AlignCenter), "—" if self.score is None else str(self.score))

        cap = QFont("Segoe UI")
        cap.setPixelSize(8)
        cap.setLetterSpacing(QFont.AbsoluteSpacing, 1.2)
        p.setFont(cap)
        p.setPen(QColor(T.MUTED))
        p.drawText(rect.adjusted(0, 26, 0, 26), int(Qt.AlignCenter), "SCORE")
        p.end()


class ActionTile(QFrame):
    """Clickable quick action: tinted icon square, title, sub-line, chevron."""

    clicked = Signal(str)

    def __init__(self, key: str, title: str, subtitle: str, shape: str,
                 tone: str = T.ACCENT, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.key = key
        self.setObjectName("actionTile")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(title)
        self.setAccessibleDescription(subtitle)
        self.setToolTip(subtitle)
        self.setMinimumHeight(52)

        h = QHBoxLayout(self)
        h.setContentsMargins(10, 8, 10, 8)
        h.setSpacing(10)
        h.addWidget(IconTile(shape, tone, 30))

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        name = QLabel(title)
        name.setStyleSheet(f"color: {T.TEXT}; font-size: 12px; font-weight: 600;")
        name.setWordWrap(True)
        sub = QLabel(subtitle)
        sub.setStyleSheet(f"color: {T.MUTED}; font-size: 10px;")
        sub.setWordWrap(True)
        col.addWidget(name)
        col.addWidget(sub)

        chevron = QLabel("\u203a")
        chevron.setStyleSheet(f"color: {T.MUTED}; font-size: 14px;")

        h.addLayout(col, 1)
        h.addWidget(chevron)

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.key)

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.clicked.emit(self.key)
            return
        super().keyPressEvent(event)


class ActivityRow(QWidget):
    """One recent-activity line: icon, title, detail, right-aligned time."""

    def __init__(self, shape: str, tone: str, title: str, detail: str, when: str,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 2, 0, 2)
        h.setSpacing(10)
        h.addWidget(IconTile(shape, tone, 24))

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        self.title = QLabel(title)
        self.title.setStyleSheet(f"color: {T.TEXT}; font-size: 12px;")
        self.title.setWordWrap(True)
        self.detail = QLabel(detail)
        self.detail.setStyleSheet(f"color: {T.MUTED}; font-size: 10px;")
        self.detail.setWordWrap(True)
        col.addWidget(self.title)
        col.addWidget(self.detail)

        self.when = QLabel(when)
        self.when.setStyleSheet(f"color: {T.MUTED}; font-size: 10px;")
        self.when.setAlignment(Qt.AlignRight | Qt.AlignTop)

        h.addLayout(col, 1)
        h.addWidget(self.when)
