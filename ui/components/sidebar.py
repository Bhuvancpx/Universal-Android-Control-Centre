"""Left navigation rail, reconstructed from the recovered dashboard render.

Measured from the 1280x1080 render: 199 px wide, #0C111C surface, 1 px right
border, rows ~31 px tall on a ~35 px pitch, icons 26 px from the rail edge and
labels at ~51 px. The active row is a filled rounded row (#102B49, sampled) with
a 3 px accent indicator and light text.

Destinations that have no page of their own are rendered disabled with an
explanatory tooltip instead of silently opening an unrelated page. Every item is
keyboard reachable (Tab, Up/Down, Enter/Space) and carries an accessible name.
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton,
                               QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from .. import theme
from .. import tokens as T
from .card import Card
from .icons import draw_icon


class NavItem(QWidget):
    """One navigation row: icon, label, hover/active paint, focus, keyboard."""

    activated = Signal(str)

    def __init__(self, key: str, label: str, shape: str, enabled: bool = True,
                 hint: str = "", description: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.key, self.label, self.shape = key, label, shape
        self.enabled = enabled
        self.active = False
        self._hover = False
        self._rail: "Sidebar | None" = None

        self.setFixedHeight(T.NAV_ITEM_H)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.StrongFocus if enabled else Qt.NoFocus)
        self.setCursor(Qt.PointingHandCursor if enabled else Qt.ArrowCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setAccessibleName(label)
        if hint:
            self.setToolTip(hint)
        # Every row explains itself to assistive tech: disabled rows say why they
        # are unavailable, enabled rows describe the page they open.
        self.setAccessibleDescription(hint or description or ("Not built yet" if not enabled else label))

    # -- wiring
    def attach(self, rail: "Sidebar") -> None:
        self._rail = rail

    def handle(self) -> None:
        if self.enabled:
            self.activated.emit(self.key)

    # -- events
    def focusInEvent(self, event):  # noqa: N802
        # Only a keyboard focus gets the visible ring; a mouse click should not.
        self._keyboard_focus = event.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason,
                                                  Qt.ShortcutFocusReason)
        super().focusInEvent(event)
        self.update()

    def enterEvent(self, event):  # noqa: N802
        if self.enabled:
            self._hover = True
            self.update()

    def leaveEvent(self, event):  # noqa: N802
        self._hover = False
        self.update()

    def mouseReleaseEvent(self, event):  # noqa: N802
        if self.enabled and event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.handle()

    def keyPressEvent(self, event):  # noqa: N802
        key = event.key()
        if self.enabled and key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.handle()
            return
        if self.enabled and key in (Qt.Key_Down, Qt.Key_Up) and self._rail is not None:
            self._rail.focus_step(self, 1 if key == Qt.Key_Down else -1)
            return
        super().keyPressEvent(event)

    def set_active(self, active: bool) -> None:
        if self.active != active:
            self.active = active
            self.update()

    # -- paint
    def paintEvent(self, event):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(T.NAV_ROW_INSET_L, 2,
                      self.width() - T.NAV_ROW_INSET_L - T.NAV_ROW_INSET_R,
                      self.height() - 4)

        if self.active and self.enabled:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(T.NAV_ACTIVE))
            p.drawRoundedRect(rect, 7, 7)
            p.setBrush(QColor(T.ACCENT))
            p.drawRoundedRect(QRectF(rect.x(), rect.y() + 6, T.NAV_ACTIVE_BAR, rect.height() - 12), 1.5, 1.5)
        elif self._hover and self.enabled:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(T.rgba(T.HOVER, 0.10)))
            p.drawRoundedRect(rect, 7, 7)

        if self.hasFocus() and self.enabled and getattr(self, "_keyboard_focus", False):
            pen = QPen(QColor(T.HOVER), 1)
            pen.setStyle(Qt.DashLine)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 6, 6)

        if not self.enabled:
            color = QColor(T.MUTED)
            color.setAlpha(120)
        else:
            color = QColor(T.TEXT if self.active else (T.HOVER if self._hover else T.MUTED))

        draw_icon(p, self.shape, QRectF(T.NAV_ICON_X, rect.center().y() - 8, 16, 16),
                  QColor(T.ACCENT) if self.active and self.enabled else color)

        f = QFont("Segoe UI")
        f.setPixelSize(theme.scaled(12))
        f.setWeight(QFont.Weight.DemiBold if self.active and self.enabled else QFont.Weight.Normal)
        p.setFont(f)
        p.setPen(color)
        p.drawText(QRectF(T.NAV_LABEL_X, rect.y(), rect.right() - T.NAV_LABEL_X - 4, rect.height()),
                   int(Qt.AlignVCenter | Qt.AlignLeft), self.label)
        p.end()


class Sidebar(QFrame):
    """Navigation rail with grouped destinations and a pinned device card."""

    navigate = Signal(str)
    adb_clicked = Signal()

    def __init__(self, groups, descriptions: dict | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("side")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedWidth(T.SIDEBAR_W)
        self.items: dict[str, NavItem] = {}
        self.order: list[NavItem] = []
        self._group_labels: list[QLabel] = []
        self.rail_width = T.SIDEBAR_W
        self.row_spacing = 0

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 10)
        outer.setSpacing(0)

        # The rail carries more destinations than the design (the existing pages
        # are listed too), so the nav area scrolls on its own while the device
        # card stays pinned at the bottom.
        self._nav_area = QScrollArea()
        self._nav_area.setWidgetResizable(True)
        self._nav_area.setFrameShape(QFrame.NoFrame)
        self._nav_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._nav_area.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        inner = QWidget()
        nav = QVBoxLayout(inner)
        nav.setContentsMargins(0, 0, 0, 0)
        nav.setSpacing(0)
        self._nav_layout = nav
        nav.addWidget(self._brand())
        for heading, entries in groups:
            label = self._group_label(heading)
            self._group_labels.append(label)
            nav.addWidget(label)
            for key, label, shape, enabled, *rest in entries:
                item = NavItem(key, label, shape, enabled, rest[0] if rest else "",
                               (descriptions or {}).get(key, ""))
                item.activated.connect(self._on_item)
                item.attach(self)
                self.items[key] = item
                self.order.append(item)
                nav.addWidget(item)
        nav.addStretch(1)
        self._nav_area.setWidget(inner)
        outer.addWidget(self._nav_area, 1)

        outer.addWidget(self._device_card())
        outer.addWidget(self._adb_link())
        self.set_active("dashboard")

    # -- construction helpers
    def _brand(self) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(16, 10, 10, 6)
        h.setSpacing(10)

        tile = QLabel("U")
        tile.setFixedSize(T.BRAND_TILE, T.BRAND_TILE)
        tile.setAlignment(Qt.AlignCenter)
        tile.setStyleSheet(f"background: {T.ACCENT}; color: #FFFFFF; border-radius: 10px;"
                           f" font-size: 15px; font-weight: 700;")
        tile.setAccessibleName("UACC logo")

        name = QLabel("UACC")
        name.setStyleSheet(f"color: {T.TEXT}; font-size: 15px; font-weight: 700;")

        sub = QLabel("ANDROID CONTROL CENTER")
        f = sub.font()
        # One step below the group-heading size so the full tagline fits the rail.
        f.setPixelSize(T.TYPE_GROUP - 1)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 0.0)
        sub.setFont(f)
        # Size must come from the style sheet: the app-wide QSS font rule
        # otherwise overrides a QFont set programmatically.
        sub.setStyleSheet(f"color: {T.MUTED}; font-size: {T.TYPE_GROUP - 1}px;")
        # The rail is narrower than this tagline; ignoring the horizontal hint
        # keeps the nav content from becoming wider than the rail (which would
        # let focus scrolling drag the rail sideways).
        sub.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        sub.setMinimumWidth(0)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(1)
        col.addWidget(name)
        col.addWidget(sub)

        h.addWidget(tile)
        h.addLayout(col, 1)
        return w

    def _group_label(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setContentsMargins(18, 5, 0, 2)
        f = label.font()
        f.setPixelSize(T.TYPE_GROUP)
        f.setWeight(QFont.Weight.DemiBold)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 1.4)
        label.setFont(f)
        label.setStyleSheet(f"color: {T.MUTED};")
        label.setAccessibleName(f"{text} section")
        return label

    def _device_card(self) -> QWidget:
        card = Card(padding=(8, 8, 8, 8), spacing=4)
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)

        self.dev_initials = QLabel("--")
        self.dev_initials.setFixedSize(28, 28)
        self.dev_initials.setAlignment(Qt.AlignCenter)
        self.dev_initials.setStyleSheet(f"background: {T.NAV_ACTIVE}; color: {T.TEXT};"
                                        f" border-radius: 8px; font-size: 10px; font-weight: 700;")

        self.dev_name = QLabel("No device")
        self.dev_name.setStyleSheet(f"color: {T.TEXT}; font-size: 12px; font-weight: 600;")
        self.dev_detail = QLabel("Waiting for ADB")
        self.dev_detail.setStyleSheet(f"color: {T.MUTED}; font-size: 10px;")
        self.dev_detail.setWordWrap(True)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        col.addWidget(self.dev_name)
        col.addWidget(self.dev_detail)

        chevron = QLabel("\u203a")
        chevron.setStyleSheet(f"color: {T.MUTED}; font-size: 14px;")

        h.addWidget(self.dev_initials)
        h.addLayout(col, 1)
        h.addWidget(chevron)
        card.add(row)
        card.setAccessibleName("Current device")

        holder = QWidget()
        v = QVBoxLayout(holder)
        v.setContentsMargins(12, 4, 12, 2)
        v.addWidget(card)
        return holder

    def _adb_link(self) -> QPushButton:
        link = QPushButton("Set adb.exe…")
        link.setObjectName("link")
        link.setCursor(Qt.PointingHandCursor)
        link.setAccessibleName("Set adb.exe path")
        link.setToolTip("ADB was not found automatically: choose adb.exe")
        link.setStyleSheet("padding: 4px 18px;")
        link.clicked.connect(self.adb_clicked.emit)
        return link

    # -- public API
    def set_rail_width(self, width) -> None:
        """Resize the rail (Settings > Sidebar width)."""
        try:
            px = int(width)
        except (TypeError, ValueError):
            return
        self.rail_width = max(120, min(300, px))
        self.setFixedWidth(self.rail_width)
        self.updateGeometry()

    def set_row_spacing(self, px) -> None:
        """Space between navigation rows (Settings > Sidebar spacing)."""
        try:
            value = max(0, min(32, int(px)))
        except (TypeError, ValueError):
            return
        self.row_spacing = value
        self._nav_layout.setSpacing(value)
        self._nav_layout.invalidate()

    def retint(self) -> None:
        """Re-scale the painted group headings after a theme/font change."""
        for label in self._group_labels:
            f = label.font()
            f.setPixelSize(theme.scaled(T.TYPE_GROUP))
            label.setFont(f)
        self.update()

    def set_active(self, key: str) -> None:
        for k, item in self.items.items():
            item.set_active(k == key)

    def set_device(self, name: str | None, detail: str) -> None:
        """Show the connected device, or a neutral empty state when None."""
        if name:
            self.dev_name.setText(name)
            self.dev_initials.setText(_initials(name))
            self.dev_detail.setText(detail)
        else:
            self.dev_name.setText("No device")
            self.dev_initials.setText("--")
            self.dev_detail.setText(detail)

    def focus_step(self, item: NavItem, delta: int) -> None:
        """Move keyboard focus to the previous/next enabled item."""
        enabled = [i for i in self.order if i.enabled]
        if item not in enabled:
            return
        i = enabled.index(item) + delta
        if 0 <= i < len(enabled):
            enabled[i].setFocus(Qt.TabFocusReason)
            self._nav_area.ensureWidgetVisible(enabled[i], 0, 8)
            # Vertical scrolling only: the rail must never shift sideways.
            self._nav_area.horizontalScrollBar().setValue(0)
            enabled[i].update()

    def _on_item(self, key: str) -> None:
        item = self.items.get(key)
        if item is None or not item.enabled:
            return
        self.set_active(key)
        self.navigate.emit(key)


def _initials(name: str) -> str:
    words = [w for w in name.replace("-", " ").split() if w]
    return ("".join(w[0] for w in words[:2]) or "--").upper()
