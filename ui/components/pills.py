"""Status pill: the small tinted badge used across the dashboard.

The recovered screen only shows success pills ("Good", "Stable", "Verified ADB
session", "All systems normal"). The other tones exist because real device data
needs them; they are not a redesign of the depicted states.

Tones resolve through the live tokens at apply time, so a pill re-tints itself
when the theme changes (`retint()` is called by ui.theme).
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QSizePolicy, QWidget

from .. import tokens as T

# tone -> token attribute, resolved on every _apply()
TONE_TOKENS = {
    "success": "SUCCESS",
    "danger": "DANGER",
    "warning": "WARNING",
    "info": "INFO",
    "accent": "ACCENT",
    "muted": "MUTED",
}


def tone_color(tone: str) -> str:
    return getattr(T, TONE_TOKENS.get(tone, "MUTED"))


class Pill(QLabel):
    """Small rounded badge: coloured dot + short label."""

    def __init__(self, text: str = "", tone: str = "success", dot: bool = True,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._text = text
        self._tone = tone
        self._dot = dot
        self.setProperty("_uacc_keep_colors", True)   # built from tones, not hexes
        self.setAlignment(Qt.AlignCenter)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self._apply()

    def _apply(self) -> None:
        color = tone_color(self._tone)
        self.setStyleSheet(
            f"color: {color}; background: {T.rgba(color, 0.14)};"
            f" border: 1px solid {T.rgba(color, 0.30)}; border-radius: 9px;"
            f" padding: 2px 9px; font-size: {T.TYPE_CAPTION}px; font-weight: 600;"
        )
        QLabel.setText(self, ("\u25cf " if self._dot else "") + self._text)

    def retint(self) -> None:
        self._apply()

    def set_text(self, text: str) -> None:
        self._text = text
        self._apply()

    def set_tone(self, tone: str) -> None:
        self._tone = tone
        self._apply()

    def text_value(self) -> str:
        return self._text
