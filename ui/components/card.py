"""Surface card: the one building block every dashboard block sits in.

Geometry from the recovered design: #111827 surface, 1 px border, 12 px radius.
Qt does not clip children to a stylesheet border-radius, so children stay inside
the layout margins instead of relying on clipping.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from .. import tokens as T


class Card(QFrame):
    """A rounded surface panel with a padded vertical body layout."""

    def __init__(self, parent: QWidget | None = None, *, padding: tuple[int, int, int, int] = (18, 16, 18, 16),
                 spacing: int = 10, radius: int = T.CARD_RADIUS) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(
            f"QFrame#card {{ background: {T.SURFACE}; border: 1px solid {T.BORDER};"
            f" border-radius: {radius}px; }}"
        )
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(*padding)
        self.body.setSpacing(spacing)

    def add(self, widget: QWidget, stretch: int = 0) -> QWidget:
        self.body.addWidget(widget, stretch)
        return widget

    def add_row(self, *widgets: QWidget, stretch: int = 0) -> QWidget:
        """Left-aligned horizontal row of widgets (trailing stretch)."""
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        for w in widgets:
            h.addWidget(w)
        h.addStretch(1)
        self.body.addWidget(row, stretch)
        return row
