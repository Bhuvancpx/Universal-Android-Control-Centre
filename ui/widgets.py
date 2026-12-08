from __future__ import annotations
import logging
from collections import deque
from PySide6.QtCore import QObject, QPointF, QRunnable, QThreadPool, Signal, Slot, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractItemView, QTableWidget, QTableWidgetItem, QWidget

log = logging.getLogger("rac.ui")


class Spark(QWidget):
    def __init__(self, color="#6ea8ff", n=120, vmax=100.0, autoscale=False):
        super().__init__()
        self.setMinimumHeight(44)
        self.d, self.c, self.vmax, self.auto = deque(maxlen=n), QColor(color), vmax, autoscale

    def push(self, v):
        # A missing reading stays missing: it breaks the line into segments
        # instead of drawing a false 0 %.
        self.d.append(None if v is None else v)
        self.update()

    def clear(self):
        self.d.clear()
        self.update()

    def retint(self):
        """Follow the active palette when the theme changes."""
        from . import theme
        self.c = QColor(theme.translate(self.c.name()))
        self.update()

    def paintEvent(self, _):
        values = [v for v in self.d if v is not None]
        if not values:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        vmax = max(self.vmax, max(values)) if self.auto else self.vmax
        step = w / max(1, self.d.maxlen - 1)
        n = len(self.d)
        def pt(i, v):
            return QPointF(w - (n - 1 - i) * step, h - 2 - (min(v, vmax) / vmax) * (h - 4))
        p.setPen(QPen(self.c, 2))
        runs, run = [], []
        for i, v in enumerate(self.d):
            if v is None:
                runs.append(run)
                run = []
            else:
                run.append(pt(i, v))
        runs.append(run)
        for seg in runs:
            if len(seg) > 1:
                p.drawPolyline(seg)
            elif seg:
                p.drawPoint(seg[0])


def make_table(headers):
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().setVisible(False)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setAlternatingRowColors(True)
    t.horizontalHeader().setStretchLastSection(True)
    return t


def fill_table(t, rows, colors=None):
    t.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            it = QTableWidgetItem(str(v))
            if colors and colors.get((r, c)):
                it.setForeground(QColor(colors[(r, c)]))
            t.setItem(r, c, it)
    t.resizeColumnsToContents()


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
