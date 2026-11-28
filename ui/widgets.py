"""Reusable UI building blocks: cards, metric tiles, badges, tables, sparklines and the
background-job runner. Kept free of ADB/diagnostics logic so pages stay small."""
from __future__ import annotations

import logging
from collections import deque

from PySide6.QtCore import QObject, QPointF, QRunnable, QSize, QThreadPool, Qt, Signal, Slot
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import theme

log = logging.getLogger("rac.ui")

TONE = {"ok": theme.OK, "warn": theme.WARN, "bad": theme.BAD, "info": theme.INFO, "muted": theme.MUTED}


class Card(QFrame):
    """Rounded panel with an uppercase caption; `body` is where content goes."""

    def __init__(self, title: str = "", parent=None, spacing: int = 8):
        super().__init__(parent)
        self.setObjectName("card")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(spacing)
        self.caption = None
        if title:
            self.caption = QLabel(title.upper())
            self.caption.setObjectName("cardTitle")
            outer.addWidget(self.caption)
        self.body = outer

    def add(self, widget, stretch: int = 0):
        """Add a widget or a layout to the card body."""
        if isinstance(widget, QLayout):
            self.body.addLayout(widget, stretch)
        else:
            self.body.addWidget(widget, stretch)
        return widget

    def add_layout(self, layout, stretch: int = 0):
        self.body.addLayout(layout, stretch)
        return layout

    def add_stretch(self):
        self.body.addStretch(1)


class Badge(QLabel):
    """Small status pill; long values are elided to the space available, never widening a card."""

    MAX_WIDTH = 260

    def __init__(self, text: str = "", tone: str = "info", parent=None):
        super().__init__(parent)
        self.setObjectName("badge")
        self._full = ""
        self.setMinimumWidth(0)
        self.setMaximumWidth(self.MAX_WIDTH)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.set_tone(tone, text)

    def full_text(self) -> str:
        return self._full

    def set_tone(self, tone: str, text: str | None = None):
        color = TONE.get(tone, theme.INFO)
        if text is not None:
            self._full = " ".join(str(text).split())
            self.setToolTip(self._full)
        self.setStyleSheet(
            f"#badge {{ color:{color}; border:1px solid {color}55; background:{color}18;"
            f" border-radius:6px; padding:3px 8px; font-weight:600; font-size:11px; }}"
        )
        self._fit()

    def _fit(self):
        width = self.width() if self.width() > 0 else self.MAX_WIDTH
        available = max(24, min(width, self.MAX_WIDTH) - 16)
        shown = self.fontMetrics().elidedText(self._full, Qt.ElideRight, available)
        if shown != self.text():
            self.setText(shown)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def sizeHint(self) -> QSize:
        width = min(self.fontMetrics().horizontalAdvance(self._full) + 18, self.MAX_WIDTH)
        return QSize(width, super().sizeHint().height())

    def minimumSizeHint(self) -> QSize:
        return QSize(0, super().minimumSizeHint().height())


def short(text: str, limit: int = 32) -> str:
    """Single-line safe text: collapse whitespace and elide instead of widening a card."""
    flat = " ".join((text or "").split())
    return flat if len(flat) <= limit else flat[: max(1, limit - 1)].rstrip() + "…"


class ResponsiveGrid(QWidget):
    """Card grid that reflows into as many columns as the available width allows.

    A fixed row of five cards forces a horizontal scrollbar on smaller windows (and on 1080p at
    125% scaling). This container keeps a sensible minimum column width, balances the rows and
    re-lays the cards out whenever the window is resized, so nothing is clipped.
    """

    def __init__(self, widgets, min_column: int = 176, spacing: int = 10, max_columns: int | None = None,
                 vertical: QSizePolicy.Policy | None = None, parent=None):
        super().__init__(parent)
        self._items = list(widgets)
        self._min_column = max(120, int(min_column))
        self._spacing = int(spacing)
        self._max_columns = max_columns
        self._columns = 0
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(spacing)
        for item in self._items:
            item.setSizePolicy(QSizePolicy.Expanding, vertical or QSizePolicy.Expanding)
            item.setMinimumWidth(0)
        self._apply(self._best_columns(self.width()))

    def _best_columns(self, width: int) -> int:
        count = max(1, len(self._items))
        if width <= 0:
            return min(count, self._max_columns or count)
        fit = max(1, (width + self._spacing) // (self._min_column + self._spacing))
        columns = min(count, fit, self._max_columns or count)
        rows = -(-count // columns)
        return max(1, -(-count // rows))          # balance rows instead of filling the first

    def _apply(self, columns: int):
        if columns == self._columns and self._grid.count() == len(self._items):
            return
        self._columns = columns
        while self._grid.count():
            self._grid.takeAt(0)
        for i, item in enumerate(self._items):
            self._grid.addWidget(item, i // columns, i % columns)
        for column in range(self._grid.columnCount()):
            self._grid.setColumnStretch(column, 1 if column < columns else 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply(self._best_columns(event.size().width()))

    def minimumSizeHint(self) -> QSize:
        """Advertise one column so the page can shrink; the real layout follows the width."""
        hint = super().minimumSizeHint()
        return QSize(min(hint.width(), self._min_column), hint.height())

    def columns(self) -> int:
        return self._columns


class ResponsiveSplitter(QSplitter):
    """Two-panel splitter that stacks the panels when the window is too narrow.

    At 980px the table panel of a horizontal split is only ~390px wide, so several columns
    collapse into a scrollbar. Stacking keeps every column readable on small screens and returns
    to side-by-side as soon as there is room.
    """

    def __init__(self, sizes=(640, 420), threshold: int = 880, parent=None):
        super().__init__(Qt.Horizontal, parent)
        self._preferred = list(sizes)
        self._threshold = int(threshold)
        self.setChildrenCollapsible(False)
        self.setHandleWidth(8)
        self.setSizes(self._preferred)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = event.size().width()
        if width <= 0:
            return
        wanted = Qt.Vertical if width < self._threshold else Qt.Horizontal
        if wanted == self.orientation():
            return
        self.setOrientation(wanted)
        if wanted == Qt.Vertical:
            self.setSizes([320] * self.count())
        else:
            self.setSizes(self._preferred)


class MetricTile(QFrame):
    """Single measured value. Shows 'not readable' instead of a placeholder number."""

    def __init__(self, title: str, value: str = "-", sub: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.setMinimumWidth(0)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(2)
        self.title = QLabel(title.upper())
        self.title.setObjectName("cardTitle")
        self.value = QLabel(value)
        self.value.setObjectName("big")
        self.sub = QLabel(sub)
        self.sub.setObjectName("sub")
        self.sub.setWordWrap(True)
        lay.addWidget(self.title)
        lay.addWidget(self.value)
        lay.addWidget(self.sub)

    def set_tooltip(self, text: str):
        for widget in (self, self.value, self.sub):
            widget.setToolTip(text or "")

    def set_value(self, value, sub: str | None = None):
        if value is None or value == "":
            text, tone = "not readable", theme.MUTED
        else:
            text, tone = str(value), "#ffffff"
        self.value.setText(text)
        self.value.setStyleSheet(f"#big {{ color:{tone}; font-size:24px; font-weight:700; }}")
        if sub is not None:
            self.sub.setText(sub)
        self.set_tooltip("\n".join(p for p in (text, self.sub.text()) if p))


class ScoreCard(QFrame):
    """Headline number with its meaning. Never shows a percentage as "health" unless asked."""

    def __init__(self, title: str, value: str = "-", note: str = "", suffix: str = "",
                 hint: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("scoreCard")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.setMinimumWidth(0)
        self.setMinimumHeight(112)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(13, 11, 13, 11)
        lay.setSpacing(3)
        head = QHBoxLayout()
        head.setSpacing(4)
        self.title = QLabel(title.upper())
        self.title.setObjectName("cardTitle")
        self.value = QLabel(value)
        self.value.setObjectName("scoreValue")
        self.suffix = QLabel(suffix)
        self.suffix.setObjectName("scoreSuffix")
        self.suffix.setVisible(bool(suffix))
        head.addWidget(self.title)
        head.addStretch(1)
        row = QHBoxLayout()
        row.setSpacing(2)
        row.addWidget(self.value)
        row.addWidget(self.suffix, 0, Qt.AlignBottom)
        row.addStretch(1)
        self.note = QLabel(note)
        self.note.setObjectName("scoreNote")
        self.note.setWordWrap(True)
        lay.addLayout(head)
        lay.addLayout(row)
        lay.addWidget(self.note)
        if hint:
            self.setToolTip(hint)

    def set_value(self, value, note: str | None = None, tone: str | None = None,
                  suffix: str | None = None):
        text = "N/A" if value is None else str(value)
        color = TONE.get(tone or "", theme.TEXT)
        self.value.setText(text)
        self.value.setStyleSheet(f"#scoreValue {{ font-size:30px; font-weight:800; color:{color}; }}")
        if suffix is not None:
            self.suffix.setText(suffix)
            self.suffix.setVisible(bool(suffix))
        if note is not None:
            self.note.setText(note)


class Divider(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("divider")
        self.setFixedHeight(1)


class Collapsible(QWidget):
    """Disclosure section for technical evidence; collapsed by default."""

    def __init__(self, title: str = "Technical evidence", parent=None):
        super().__init__(parent)
        self._open = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.toggle = QToolButton()
        self.toggle.setObjectName("link")
        self.toggle.setCursor(Qt.PointingHandCursor)
        self.toggle.clicked.connect(self._flip)
        self.body = QLabel("")
        self.body.setObjectName("mono")
        self.body.setWordWrap(True)
        self.body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.body.setVisible(False)
        lay.addWidget(self.toggle)
        lay.addWidget(self.body)
        self.set_open(False)

    def _flip(self):
        self.set_open(not self._open)

    def set_open(self, open_: bool):
        self._open = bool(open_)
        self.toggle.setText(("Hide" if self._open else "Show") + " technical evidence (raw probe output)")
        self.body.setVisible(self._open)

    def set_text(self, text: str):
        self.body.setText(text or "no raw output stored")


class Spark(QWidget):
    """Small live line chart. It only draws values that were actually pushed into it."""

    def __init__(self, color="#6ea8ff", n=120, vmax=100.0, autoscale=False):
        super().__init__()
        self.setMinimumHeight(44)
        self.d, self.c, self.vmax, self.auto = deque(maxlen=n), QColor(color), vmax, autoscale

    def push(self, v):
        if v is not None:
            self.d.append(float(v))
        self.update()

    def clear(self):
        self.d.clear()
        self.update()

    def paintEvent(self, _):
        if len(self.d) < 2:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        vmax = max(self.vmax, max(self.d)) if self.auto else self.vmax
        step = w / (self.d.maxlen - 1) if self.d.maxlen > 1 else w
        n = len(self.d)
        pts = [QPointF(w - (n - 1 - i) * step, h - 2 - (min(v, vmax) / vmax) * (h - 4))
               for i, v in enumerate(self.d)]
        p.setPen(QPen(QColor("#1f2433"), 1))
        p.drawLine(0, h - 1, w, h - 1)
        p.setPen(QPen(self.c, 2))
        p.drawPolyline(pts)


def make_table(headers):
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().setVisible(False)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    t.setAlternatingRowColors(True)
    t.horizontalHeader().setStretchLastSection(True)
    t.setWordWrap(False)
    return t


def fit_table(t, stretch_col: int | None = None):
    """Size columns to their content but keep one column flexible, so no horizontal scroll.

    The chosen stretch column is remembered so `fill_table` can restore it after measuring the
    other columns; without that, the measurement step would leave the table wider than its card.
    """
    from PySide6.QtWidgets import QHeaderView

    header = t.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeToContents)
    if stretch_col is not None and 0 <= stretch_col < t.columnCount():
        header.setStretchLastSection(False)          # two stretch sections would overflow
        header.setSectionResizeMode(stretch_col, QHeaderView.Stretch)
        t.setProperty("stretchColumn", int(stretch_col))
    else:
        header.setStretchLastSection(True)
        t.setProperty("stretchColumn", None)


def fill_table(t, rows, colors=None):
    t.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            text = "not readable" if v is None else str(v)
            it = QTableWidgetItem(text)
            if len(text) > 28:
                it.setToolTip(text)        # full value stays available without widening the page
            if colors and colors.get((r, c)):
                it.setForeground(QColor(colors[(r, c)]))
            t.setItem(r, c, it)
    t.setTextElideMode(Qt.ElideRight)
    t.resizeColumnsToContents()
    stretch = t.property("stretchColumn")
    if stretch is not None:
        from PySide6.QtWidgets import QHeaderView
        header = t.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(int(stretch), QHeaderView.Stretch)


def hbox(*items, spacing: int = 10, margins=(0, 0, 0, 0)):
    lay = QHBoxLayout()
    lay.setSpacing(spacing)
    lay.setContentsMargins(*margins)
    for item in items:
        if item is None:
            lay.addStretch(1)
        elif isinstance(item, QWidget):
            lay.addWidget(item)
        else:
            lay.addLayout(item)
    return lay


def vbox(*items, spacing: int = 10, margins=(0, 0, 0, 0)):
    lay = QVBoxLayout()
    lay.setSpacing(spacing)
    lay.setContentsMargins(*margins)
    for item in items:
        if item is None:
            lay.addStretch(1)
        elif isinstance(item, QWidget):
            lay.addWidget(item)
        else:
            lay.addLayout(item)
    return lay


def button(text: str, slot=None, style: str = "", tooltip: str = "") -> QPushButton:
    b = QPushButton(text)
    if style:
        b.setObjectName(style)
    if slot is not None:
        b.clicked.connect(slot)
    if tooltip:
        b.setToolTip(tooltip)
    return b


def label(text: str = "", obj: str = "") -> QLabel:
    w = QLabel(text)
    if obj:
        w.setObjectName(obj)
    w.setWordWrap(True)
    return w


def clear_layout(layout):
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is not None:
            w.setParent(None)
            w.deleteLater()
        elif item.layout() is not None:
            clear_layout(item.layout())


def scrollable(widget: QWidget) -> QScrollArea:
    """Vertical-only page scroller: pages reflow instead of asking for a horizontal scrollbar."""
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setWidget(widget)
    area.setFrameShape(QFrame.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    area.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
    return area


class _Bridge(QObject):
    done = Signal(object, object, object)

    def __init__(self):
        super().__init__()
        self.done.connect(self._on)

    @Slot(object, object, object)
    def _on(self, cb, res, err):
        try:
            cb(res, err)
        except Exception:
            log.exception("UI callback failed")


_bridge = None


class _Job(QRunnable):
    def __init__(self, fn, cb, bridge):
        super().__init__()
        self.fn, self.cb, self.bridge = fn, cb, bridge

    def run(self):
        res = err = None
        try:
            res = self.fn()
        except Exception as e:  # reported to the UI and the log, never swallowed
            log.exception("background job failed")
            err = e
        self.bridge.done.emit(self.cb, res, err)


def run_async(fn, cb):
    """Run fn() in the thread pool, call cb(result, error) on the GUI thread."""
    global _bridge
    if _bridge is None:
        _bridge = _Bridge()
    QThreadPool.globalInstance().start(_Job(fn, cb, _bridge))
