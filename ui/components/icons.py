"""Painted vector icons.

The recovered Figma Make file is a flattened raster, so its real glyphs are not
recoverable. These are consistent 16 px outline shapes drawn from primitives -
they are deliberately not claimed to be the original assets.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen


def _grid(p, x, y, s):
    g = (s - 3) / 2
    for dx in (0, g + 3):
        for dy in (0, g + 3):
            p.drawRoundedRect(QRectF(x + dx, y + dy, g, g), 2, 2)


def _device(p, x, y, s):
    p.drawRoundedRect(QRectF(x + 2.5, y, s - 5, s), 2.5, 2.5)
    p.drawLine(QPointF(x + s / 2 - 2, y + s - 3), QPointF(x + s / 2 + 2, y + s - 3))


def _pulse(p, x, y, s):
    path = QPainterPath(QPointF(x, y + s * 0.55))
    for fx, fy in ((0.28, 0.55), (0.42, 0.18), (0.58, 0.86), (0.72, 0.38), (1.0, 0.55)):
        path.lineTo(x + s * fx, y + s * fy)
    p.drawPath(path)


def _battery(p, x, y, s):
    p.drawRoundedRect(QRectF(x, y + s * 0.28, s - 3, s * 0.44), 2, 2)
    p.drawLine(QPointF(x + s - 1.5, y + s * 0.42), QPointF(x + s - 1.5, y + s * 0.58))
    p.setBrush(p.pen().color())
    p.drawRoundedRect(QRectF(x + 2, y + s * 0.36, (s - 7) * 0.5, s * 0.28), 1, 1)
    p.setBrush(Qt.NoBrush)


def _storage(p, x, y, s):
    p.drawRoundedRect(QRectF(x, y + s * 0.15, s, s * 0.7), 2.5, 2.5)
    p.drawLine(QPointF(x + 3, y + s * 0.42), QPointF(x + s - 3, y + s * 0.42))
    p.drawLine(QPointF(x + 3, y + s * 0.58), QPointF(x + s - 3, y + s * 0.58))


def _memory(p, x, y, s):
    p.drawRoundedRect(QRectF(x + 3, y + 3, s - 6, s - 6), 1.5, 1.5)
    for f in (0.25, 0.5, 0.75):
        p.drawLine(QPointF(x + s * f, y), QPointF(x + s * f, y + 3))
        p.drawLine(QPointF(x + s * f, y + s - 3), QPointF(x + s * f, y + s))


def _wifi(p, x, y, s):
    cx, cy = x + s / 2, y + s - 2
    for rad in (s * 0.26, s * 0.48, s * 0.70):
        p.drawArc(QRectF(cx - rad, cy - rad, rad * 2, rad * 2), 45 * 16, 90 * 16)
    p.setBrush(p.pen().color())
    p.drawEllipse(QPointF(cx, cy), 1.2, 1.2)
    p.setBrush(Qt.NoBrush)


def _apps(p, x, y, s):
    p.setBrush(p.pen().color())
    for fx in (0.24, 0.5, 0.76):
        for fy in (0.24, 0.5, 0.76):
            p.drawEllipse(QPointF(x + s * fx, y + s * fy), 1.3, 1.3)
    p.setBrush(Qt.NoBrush)


def _tools(p, x, y, s):
    p.drawLine(QPointF(x + 3, y + s - 3), QPointF(x + s - 5.5, y + 5.5))
    p.drawEllipse(QPointF(x + s - 4, y + 4), 2.6, 2.6)


def _settings(p, x, y, s):
    cx, cy = x + s / 2, y + s / 2
    p.drawEllipse(QPointF(cx, cy), s * 0.22, s * 0.22)
    for i in range(6):
        a = math.radians(i * 60)
        r0, r1 = s * 0.34, s * 0.46
        p.drawLine(QPointF(cx + math.cos(a) * r0, cy + math.sin(a) * r0),
                   QPointF(cx + math.cos(a) * r1, cy + math.sin(a) * r1))


def _refresh(p, x, y, s):
    p.drawArc(QRectF(x + 2, y + 2, s - 4, s - 4), 40 * 16, 280 * 16)
    p.drawLine(QPointF(x + s - 3.5, y + 3), QPointF(x + s - 3.5, y + 7))


def _shield(p, x, y, s):
    path = QPainterPath(QPointF(x + s / 2, y))
    path.lineTo(x + s - 2, y + 3)
    path.lineTo(x + s - 3, y + s - 4)
    path.lineTo(x + s / 2, y + s)
    path.lineTo(x + 3, y + s - 4)
    path.lineTo(x + 2, y + 3)
    path.closeSubpath()
    p.drawPath(path)


def _report(p, x, y, s):
    p.drawRoundedRect(QRectF(x + 2.5, y + 1, s - 5, s - 2), 2, 2)
    for fy in (0.36, 0.52, 0.68):
        p.drawLine(QPointF(x + 5, y + s * fy), QPointF(x + s - 5, y + s * fy))


_ICONS = {"grid": _grid, "device": _device, "pulse": _pulse, "battery": _battery,
          "storage": _storage, "memory": _memory, "wifi": _wifi, "apps": _apps,
          "tools": _tools, "settings": _settings, "refresh": _refresh,
          "shield": _shield, "report": _report}


def draw_icon(p: QPainter, shape: str, rect: QRectF, color) -> None:
    """Draw `shape` into `rect` with `color` (QColor or '#RRGGBB')."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor(color), 1.4)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    _ICONS.get(shape, _grid)(p, rect.x(), rect.y(), rect.width())
    p.restore()
