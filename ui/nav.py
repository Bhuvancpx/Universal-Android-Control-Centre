"""Sidebar navigation: one list, grouped by section, with non-selectable section headers."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

SECTIONS: list[tuple[str, list[tuple[str, str]]]] = [
    ("OVERVIEW", [("dashboard", "Dashboard")]),
    ("DIAGNOSTICS", [
        ("diagnostics", "Diagnostic intelligence"),
        ("intelligence", "Device intelligence"),
        ("hardware", "Hardware"),
        ("battery", "Battery"),
        ("memory", "Memory"),
        ("storage", "Storage"),
        ("thermal", "Thermal"),
        ("network", "Network"),
        ("bluetooth", "Bluetooth"),
        ("audio", "Audio"),
    ]),
    ("MANAGEMENT", [
        ("apps", "App manager"),
        ("system_settings", "System settings"),
        ("console", "ADB tools"),
    ]),
    ("PERFORMANCE", [
        ("monitor", "Live monitor"),
        ("optimize", "Optimization center"),
    ]),
    ("DATA", [
        ("history", "Diagnostic history"),
        ("reports", "Reports"),
    ]),
    ("SYSTEM", [
        ("settings", "Settings"),
        ("about", "About"),
    ]),
]


class Sidebar(QWidget):
    """Emits the page key, never a row index, so headers cannot become pages."""

    page_selected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("side")
        self.setFixedWidth(236)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        brand = QLabel("ANDROID CONTROL CENTER")
        brand.setObjectName("brand")
        sub = QLabel("RedmiA5 · diagnostic suite")
        sub.setObjectName("brandSub")
        lay.addWidget(brand)
        lay.addWidget(sub)

        self.list = QListWidget()
        self.list.setObjectName("nav")
        self.list.setUniformItemSizes(False)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._keys: dict[int, str | None] = {}
        self._rows: dict[str, int] = {}
        for section, items in SECTIONS:
            header = QListWidgetItem(section)
            header.setFlags(Qt.NoItemFlags)
            header.setSizeHint(header.sizeHint().expandedTo(header.sizeHint()))
            self.list.addItem(header)
            self._keys[self.list.count() - 1] = None
            for key, title in items:
                item = QListWidgetItem(title)
                item.setData(Qt.UserRole, key)
                self.list.addItem(item)
                self._keys[self.list.count() - 1] = key
                self._rows[key] = self.list.count() - 1
        self.list.currentRowChanged.connect(self._changed)
        lay.addWidget(self.list, 1)

        foot = QLabel("No root · local data only")
        foot.setObjectName("sideFoot")
        lay.addWidget(foot)

    def _changed(self, row: int):
        key = self._keys.get(row)
        if key:
            self.page_selected.emit(key)

    def select(self, key: str):
        row = self._rows.get(key)
        if row is None:
            return
        self.list.blockSignals(True)
        self.list.setCurrentRow(row)
        self.list.blockSignals(False)

    def current_key(self) -> str | None:
        return self._keys.get(self.list.currentRow())

    def keys(self) -> list[str]:
        return list(self._rows)

    def select_first(self):
        first = next(iter(self._rows), None)
        if first:
            self.select(first)
