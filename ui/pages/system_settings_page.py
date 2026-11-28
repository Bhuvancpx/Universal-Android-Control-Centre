"""System settings inspector: current Android values for everything this app can change.

Read-only by design. Writing happens only in the Optimization center, which backs up the original
value, asks for confirmation and verifies the read-back.
"""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget

from core.tweaks import TWEAKS, UNSUPPORTED, tweak_safety
from ..widgets import Badge, Card, button, fill_table, hbox, label, make_table, scrollable, vbox


class SystemSettingsPage(QWidget):
    refresh_requested = Signal()
    navigate_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        title = label("System settings", "h1")
        sub = label("Android settings this application understands. Values are read from the "
                    "device; nothing is changed on this page.", "note")
        self.state = Badge("not read", "muted")
        self.refresh_btn = button("Read settings", self.refresh_requested.emit, "ghost")
        self.opt_btn = button("Open Optimization center",
                              lambda: self.navigate_requested.emit("optimize"), "primary")
        top = hbox(title, None, self.state, self.refresh_btn, self.opt_btn, spacing=10)

        self.summary = label("Connect a device and read the settings to see their current values.",
                             "note")
        self.table = make_table(["Setting", "Current value", "Recommended", "State"])
        table_card = Card("Managed settings")
        table_card.add(self.summary)
        table_card.add(self.table, 1)

        notes = label(
            "Why some rows say unsupported: the setting needs a newer Android API than the device "
            "reports. Nothing on this page is applied automatically. The Optimization center shows "
            "the exact keys, the expected benefit, the downside, and keeps a per-device backup so "
            "every change can be reverted.", "note")
        notes_card = Card("How changes work")
        notes_card.add(notes)

        content = QWidget()
        lay = vbox(table_card, notes_card, margins=(22, 18, 22, 18), spacing=12)
        lay.setStretch(0, 1)
        content.setLayout(lay)
        outer = vbox(margins=(0, 0, 0, 0))
        outer.addWidget(scrollable(content))
        root = vbox(top, outer, margins=(22, 18, 22, 18), spacing=12)
        root.setStretch(1, 1)
        self.setLayout(root)

    def set_values(self, values: dict | None, sdk_version: int = 0):
        values = values or {}
        if not values:
            self.state.set_tone("warn", "settings not readable")
            self.summary.setText("The device did not return any of the managed settings. "
                                 "Android can restrict the settings provider for the shell user.")
            self.table.setRowCount(0)
            return
        rows = []
        unsupported = 0
        for tweak in TWEAKS:
            state = tweak_safety(tweak, sdk_version or None)
            if state == UNSUPPORTED:
                unsupported += 1
            for ns, key, recommended, default in tweak.settings:
                current = values.get(f"{ns}/{key}")
                if state == UNSUPPORTED:
                    row_state = "needs newer Android"
                elif current == recommended:
                    row_state = "already recommended"
                else:
                    row_state = "change available"
                rows.append([f"{tweak.title}: {ns}/{key}",
                             "unset (null)" if current is None else current,
                             recommended, row_state])
        fill_table(self.table, rows)
        self.state.set_tone("info", f"{len(rows)} settings · API {sdk_version or '?'}")
        self.summary.setText(
            f"{len(rows)} managed settings read from the device"
            + (f" · {unsupported} change(s) need a newer Android version" if unsupported else "")
            + ". Rows marked 'change available' are suggestions, not faults.")
