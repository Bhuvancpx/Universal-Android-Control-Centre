"""Battery page: read-only battery diagnostics from the existing LIVE parser.

Sections
--------
Header        title, description, device-connection indicator, Refresh.
Overview      large charge gauge, status assessment, voltage / temperature /
              current at a glance.
Statistics    every reading the page shows, in one grid.
Condition     temperature safety scale, charging and thermal state, and
              explicit warnings above the safe thresholds.
Information   the raw values behind the readings, in a technical list.

Nothing here is estimated: a missing reading is shown as unavailable, never as
a plausible default, and no battery-health or lifespan figure is invented.
The page runs offscreen, never contacts a device on its own, and is driven by
the live sample the monitor already produces.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QPushButton, QVBoxLayout, QWidget)

from core import parsers as P
from .. import tokens as T
from ..components.battery_parts import BatteryGauge, TemperatureScale, temp_tone
from ..components.card import Card
from ..components.pills import Pill, tone_color
from ..widgets import run_async

# Thresholds are the ones the rest of the app already uses for battery advice.
LEVEL_DANGER, LEVEL_WARNING = 9, 19
TEMP_WARNING, TEMP_DANGER = 40.1, 45.1


def _text(text: str, *, size: int = 12, weight: int | None = None,
          muted: bool = False, wrap: bool = False, mono: bool = False) -> QLabel:
    label = QLabel(text)
    css = [f"color: {T.MUTED if muted else T.TEXT}", f"font-size: {size}px"]
    if weight:
        css.append(f"font-weight: {weight}")
    if mono:
        css.append("font-family: Consolas, 'Cascadia Mono', monospace")
    label.setStyleSheet("; ".join(css) + ";")
    label.setWordWrap(wrap)
    return label


def _section_header(title: str, caption: str = "") -> QWidget:
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(2)
    head = _text(title, size=13, weight=600)
    cap = _text(caption, size=11, muted=True, wrap=True)
    cap.setVisible(bool(caption))
    v.addWidget(head)
    v.addWidget(cap)
    return w


def _divider() -> QFrame:
    line = QFrame()
    line.setFixedWidth(1)
    line.setStyleSheet(f"background: {T.BORDER}; border: none;")
    return line


class BatteryPage(QWidget):
    """Read-only battery information page."""

    refresh_requested = Signal()

    def __init__(self, parent=None, adb=None):
        super().__init__(parent)
        self.setObjectName("page")
        self.sample = {}
        self._adb = adb
        self._running = False
        self._warnings: list[tuple[str, str]] = []
        self._connected = bool(isinstance(getattr(adb, "serial", None), str)
                               and getattr(adb, "serial", None))

        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 14, 22, 18)
        outer.setSpacing(12)

        outer.addWidget(self._header())
        outer.addWidget(self._overview_card())
        outer.addWidget(self._statistics_card())
        outer.addWidget(self._condition_card())
        outer.addWidget(self._information_card())
        outer.addStretch(1)

        self._apply_empty_state()
        self.set_connection(self._connected)

    # ------------------------------------------------------------ header
    def _header(self) -> QWidget:
        # Deliberately not a card: the shell already shows the page title, so
        # this is the page's own heading line with its two actions.
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(2, 0, 2, 0)
        h.setSpacing(12)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        title = _text("Battery status", size=17, weight=700)
        sub = _text(
            "Charge, power state, temperature, voltage and thermal condition "
            "read live from this device. Read-only — nothing is changed.",
            size=12, muted=True, wrap=True)
        col.addWidget(title)
        col.addWidget(sub)

        self._conn_pill = Pill("No device", "muted")
        self._conn_pill.setAccessibleName("Device connection")
        self._refresh_btn = QPushButton("Refresh")
        self._refresh_btn.setObjectName("primary")
        self._refresh_btn.setCursor(Qt.PointingHandCursor)
        self._refresh_btn.setAccessibleName("Refresh battery readings")
        self._refresh_btn.clicked.connect(self._refresh)

        h.addLayout(col, 1)
        h.addWidget(self._conn_pill, 0, Qt.AlignVCenter)
        h.addWidget(self._refresh_btn, 0, Qt.AlignVCenter)
        return row

    # ------------------------------------------------------------ overview
    def _overview_card(self) -> Card:
        card = Card(padding=(18, 16, 18, 16), spacing=12)
        card.add(_section_header(
            "Battery overview",
            "The charge gauge and the three readings that change fastest."))

        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(22)

        self._gauge = BatteryGauge()
        h.addWidget(self._gauge, 0, Qt.AlignVCenter)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(4)
        self._summary_pill = Pill("", "muted")
        self._summary_value = _text("No data", size=15, weight=600, wrap=True)
        self._summary_sub = _text("", size=12, muted=True, wrap=True)
        col.addWidget(self._summary_pill, 0, Qt.AlignLeft)
        col.addWidget(self._summary_value)
        col.addWidget(self._summary_sub)
        col.addStretch(1)
        h.addLayout(col, 1)

        facts = QWidget()
        fh = QHBoxLayout(facts)
        fh.setContentsMargins(0, 0, 0, 0)
        fh.setSpacing(18)
        self._fact_voltage = self._fact(fh, "VOLTAGE")
        fh.addWidget(_divider())
        self._fact_temp = self._fact(fh, "TEMPERATURE")
        fh.addWidget(_divider())
        self._fact_current = self._fact(fh, "CURRENT")
        h.addWidget(facts, 0, Qt.AlignVCenter)

        card.add(row)
        return card

    def _fact(self, layout: QHBoxLayout, caption: str) -> QLabel:
        block = QWidget()
        v = QVBoxLayout(block)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)
        cap = _text(caption, size=9, weight=600, muted=True)
        value = _text("—", size=19, weight=700)
        v.addWidget(cap)
        v.addWidget(value)
        layout.addWidget(block, 0, Qt.AlignVCenter)
        return value

    # ------------------------------------------------------------ statistics
    def _statistics_card(self) -> Card:
        card = Card(padding=(18, 16, 18, 16), spacing=12)
        card.add(_section_header(
            "Battery statistics",
            "Every reading the page uses, grouped in one place."))

        self._rows = _Rows()
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(20)
        grid.setVerticalSpacing(14)
        for i, key in enumerate(("Charge level", "Status", "Temperature",
                                 "Voltage", "Current", "Thermal status")):
            grid.addWidget(self._rows.cell(key), i // 3, i % 3)
        holder = QWidget()
        holder.setLayout(grid)
        card.add(holder)
        return card

    # ------------------------------------------------------------ condition
    def _condition_card(self) -> Card:
        card = Card(padding=(18, 16, 18, 16), spacing=12)
        card.add(_section_header(
            "Battery condition",
            "Temperature is judged against the same safe limits the rest of the "
            "app uses."))

        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(16)

        self._temp_scale = TemperatureScale()
        h.addWidget(self._temp_scale, 1)

        pills = QVBoxLayout()
        pills.setContentsMargins(0, 0, 0, 0)
        pills.setSpacing(6)
        self._charge_pill = Pill("", "muted")
        self._charge_pill.setAccessibleName("Charging state")
        self._thermal_pill = Pill("", "muted")
        self._thermal_pill.setAccessibleName("Thermal state")
        pills.addWidget(self._charge_pill, 0, Qt.AlignRight)
        pills.addWidget(self._thermal_pill, 0, Qt.AlignRight)
        pills.addStretch(1)
        h.addLayout(pills, 0)

        card.add(row)

        self._warn_box = QVBoxLayout()
        self._warn_box.setContentsMargins(0, 0, 0, 0)
        self._warn_box.setSpacing(5)
        card.body.addLayout(self._warn_box)

        self._thermal_status = _text("—", size=12, muted=True, wrap=True)
        self._thermal_zones = _text("—", size=11, muted=True, wrap=True)
        card.add(self._thermal_status)
        card.add(self._thermal_zones)
        return card

    # ------------------------------------------------------------ information
    def _information_card(self) -> Card:
        card = Card(padding=(18, 16, 18, 16), spacing=12)
        card.add(_section_header(
            "Battery information",
            "Raw values as reported by the device. Missing fields stay blank "
            "rather than being estimated."))

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(28)
        grid.setVerticalSpacing(8)
        for i, key in enumerate(("Power source", "Reported level", "Reported voltage",
                                 "Reported current", "Reported temperature",
                                 "Thermal status code", "Hottest zone", "Zones reported")):
            grid.addWidget(self._rows.row(key), i // 2, i % 2)
        holder = QWidget()
        holder.setLayout(grid)
        card.add(holder)
        return card

    # ------------------------------------------------------------ state
    def _set_warnings(self, items: list[tuple[str, str]]) -> None:
        while self._warn_box.count():
            item = self._warn_box.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._warnings = list(items)
        for tone, message in items:
            mark = "●" if tone != "muted" else "○"
            label = QLabel(f"{mark}  {message}")
            label.setWordWrap(True)
            label.setStyleSheet(
                f"color: {tone_color(tone)}; font-size: 11px;")
            label.setAccessibleName(message)
            self._warn_box.addWidget(label)

    def _apply_empty_state(self) -> None:
        """Neutral state: nothing has been read yet."""
        self._gauge.set_level(None)
        self._summary_value.setText("No data")
        self._summary_sub.setText("Connect the device and press Refresh.")
        self._summary_pill.set_tone("muted")
        self._summary_pill.set_text("No device")
        for fact in (self._fact_voltage, self._fact_temp, self._fact_current):
            fact.setText("—")
        self._rows.set_all("—")
        self._thermal_status.setText("—")
        self._thermal_zones.setText("—")
        self._thermal_pill.set_tone("muted")
        self._thermal_pill.set_text("N/A")
        self._charge_pill.set_tone("muted")
        self._charge_pill.set_text("No device")
        self._temp_scale.set_temp(None, "No reading")
        self._set_warnings([("muted", "No battery readings yet — connect the device and refresh.")])

    def clear(self) -> None:
        """Drop every reading (used when the device disconnects)."""
        self.sample = {}
        self._apply_empty_state()
        self.set_connection(False)

    def set_connection(self, connected: bool, detail: str = "") -> None:
        """Update the device-connection indicator in the header."""
        self._connected = bool(connected)
        self._conn_pill.set_tone("success" if connected else "muted")
        self._conn_pill.set_text("Device connected" if connected else "No device")
        self._conn_pill.setToolTip(detail if connected and detail else "No ADB session")

    def set_sample(self, sample: dict):
        """Update the page from a live sample."""
        self.sample = sample or {}
        s = self.sample

        level = s.get("batt_level")
        temp = s.get("batt_temp")
        status = s.get("batt_status")
        voltage = s.get("batt_mv")
        current = s.get("cur_ma")
        thermal = s.get("thermal_status")
        zones = s.get("zones")
        powered = s.get("powered", [])

        level_text = f"{level}%" if level is not None else "—"
        temp_text = f"{temp:.1f} °C" if temp is not None else "—"
        voltage_text = f"{voltage / 1000:.2f} V" if voltage is not None else "—"
        current_text = f"{current:.0f} mA" if current is not None else "—"
        therm_name = P.THERMAL_NAMES.get(thermal, "Unknown") if thermal is not None else None
        thermal_text = f"{therm_name} ({thermal})" if thermal is not None else "—"

        # -- Overview
        self._gauge.set_level(level)
        if level is None and temp is None and not status:
            self._summary_value.setText("Not available")
            self._summary_sub.setText(
                "The device did not expose battery data to the shell user."
            )
            self._summary_pill.set_tone("muted")
            self._summary_pill.set_text("Unavailable")
        else:
            bits = []
            if level is not None:
                bits.append(f"{level}%")
            if temp is not None:
                bits.append(f"{temp:.1f} °C")
            if status:
                bits.append(status)
            self._summary_value.setText(" · ".join(bits) if bits else "—")
            detail_bits = []
            if status:
                detail_bits.append(status)
            if powered:
                detail_bits.append(" · ".join(powered) + " powered")
            if voltage is not None:
                detail_bits.append(f"{voltage / 1000:.2f} V")
            if current is not None:
                detail_bits.append(f"{current:.0f} mA")
            self._summary_sub.setText(" · ".join(detail_bits) if detail_bits else "")
            if level is not None and level <= LEVEL_DANGER:
                self._summary_pill.set_tone("danger")
                self._summary_pill.set_text("Low battery")
            elif level is not None and level <= LEVEL_WARNING:
                self._summary_pill.set_tone("warning")
                self._summary_pill.set_text("Low charge")
            elif temp is not None and temp >= TEMP_DANGER:
                self._summary_pill.set_tone("danger")
                self._summary_pill.set_text("Overheating")
            elif temp is not None and temp >= TEMP_WARNING:
                self._summary_pill.set_tone("warning")
                self._summary_pill.set_text("Warm")
            else:
                self._summary_pill.set_tone("success")
                self._summary_pill.set_text("Normal")

        self._fact_voltage.setText(voltage_text)
        self._fact_voltage.setStyleSheet(
            f"color: {T.TEXT}; font-size: 19px; font-weight: 700;")
        self._fact_temp.setText(temp_text)
        self._fact_temp.setStyleSheet(
            f"color: {temp_tone(temp)}; font-size: 19px; font-weight: 700;")
        self._fact_current.setText(current_text)

        # -- Statistics
        self._rows.set("Charge level", level_text)
        self._rows.set("Status", status or "—")
        self._rows.set("Temperature", temp_text)
        self._rows.set("Voltage", voltage_text)
        self._rows.set("Current", current_text)
        self._rows.set("Thermal status", thermal_text)

        # -- Condition
        self._temp_scale.set_temp(temp, "Temperature not reported")
        if status:
            tone = {"charging": "info", "full": "success"}.get(status.lower(), "muted")
            self._charge_pill.set_tone(tone)
            self._charge_pill.set_text(status)
        else:
            self._charge_pill.set_tone("muted")
            self._charge_pill.set_text("Status unavailable")

        if thermal is not None:
            self._thermal_status.setText(f"Thermal status: {therm_name} ({thermal})")
            if thermal >= 3:
                self._thermal_pill.set_tone("danger")
                self._thermal_pill.set_text("Severe")
            elif thermal >= 2:
                self._thermal_pill.set_tone("warning")
                self._thermal_pill.set_text("Moderate")
            else:
                self._thermal_pill.set_tone("success")
                self._thermal_pill.set_text("Normal")
        else:
            self._thermal_status.setText("Thermal status not readable")
            self._thermal_pill.set_tone("muted")
            self._thermal_pill.set_text("N/A")

        if zones:
            zone_bits = []
            for name, temp_c in sorted(zones, key=lambda z: -z[1])[:5]:
                zone_bits.append(f"{name}: {temp_c:.0f} °C")
            self._thermal_zones.setText("Hottest zones: " + " · ".join(zone_bits))
        else:
            self._thermal_zones.setText("Thermal zones not readable")

        self._set_warnings(self._battery_warnings(level, temp, thermal, therm_name))

        # -- Technical information
        source_bits = []
        if powered:
            source_bits.append(" · ".join(powered) + " powered")
        if level is not None and level >= 100:
            source_bits.append("Full")
        self._rows.set("Power source", " · ".join(source_bits) if source_bits else "—")
        self._rows.set("Reported level", str(level) if level is not None else "—")
        self._rows.set("Reported voltage", f"{voltage} mV" if voltage is not None else "—")
        self._rows.set("Reported current", f"{current:.0f} mA" if current is not None else "—")
        self._rows.set("Reported temperature", f"{temp:.1f} °C" if temp is not None else "—")
        self._rows.set("Thermal status code", thermal_text)
        hottest = max(zones, key=lambda z: z[1]) if zones else None
        self._rows.set("Hottest zone",
                       f"{hottest[0]} {hottest[1]:.0f} °C" if hottest else "—")
        self._rows.set("Zones reported", str(len(zones)) if zones else "—")

    def _battery_warnings(self, level, temp, thermal, therm_name) -> list[tuple[str, str]]:
        """Warnings above the safe thresholds, plus explicit unavailable notes."""
        warnings: list[tuple[str, str]] = []
        notes: list[tuple[str, str]] = []

        if level is None:
            notes.append(("muted", "Charge level was not reported by this build."))
        elif level <= LEVEL_DANGER:
            warnings.append(("danger", f"Charge level is critically low ({level}%). Charge the device."))
        elif level <= LEVEL_WARNING:
            warnings.append(("warning", f"Charge level is low ({level}%). Consider charging."))

        if temp is None:
            notes.append(("muted", "Battery temperature was not reported by this build."))
        elif temp >= TEMP_DANGER:
            warnings.append(("danger", f"Battery temperature is critically high ({temp:.1f} °C)."))
        elif temp >= TEMP_WARNING:
            warnings.append(("warning", f"Battery temperature is elevated ({temp:.1f} °C)."))

        if thermal is None:
            notes.append(("muted", "Thermal status was not reported by this build."))
        elif thermal >= 4:
            warnings.append(("danger", f"Thermal emergency reported ({therm_name})."))
        elif thermal >= 3:
            warnings.append(("danger", f"Thermal throttling is active ({therm_name})."))
        elif thermal == 2:
            warnings.append(("warning", f"Device is running warm ({therm_name})."))

        if warnings:
            return warnings + notes
        if notes:
            return notes
        return [("success", "All reported readings are within their safe range.")]

    def _refresh(self):
        if self._running:
            return
        self._running = True
        self._refresh_btn.setEnabled(False)
        self._refresh_btn.setText("Refreshing…")

        def done(res, err):
            self._running = False
            self._refresh_btn.setEnabled(True)
            self._refresh_btn.setText("Refresh")
            if err:
                self._summary_sub.setText(f"Refresh failed: {err}")
                return
            if res is None:
                self._apply_empty_state()
                return
            self.set_sample(res)

        run_async(lambda: self._fetch_sample(), done)

    def _fetch_sample(self):
        """Fetch a fresh live sample using the shared ADB instance."""
        from core.adb import Adb
        adb = self._adb
        if adb is None:
            adb = Adb()
        if not adb.path or not adb.serial:
            return None
        try:
            r = adb.sh(P.LIVE, check=False)
            sample, _ = P.parse_live(r.out, None)
            return sample
        except Exception:
            return None


class _Rows:
    """Registry of reading labels used by the Statistics and Information cards.

    `cell()` builds a caption + large value block, `row()` a compact technical
    key/value line. Both register their value label under the same key, so a
    caller (and the tests) can update a reading without knowing where it sits.
    """

    def __init__(self):
        self._values: dict[str, QLabel] = {}

    def cell(self, label: str) -> QWidget:
        block = QWidget()
        v = QVBoxLayout(block)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)
        cap = _text(label, size=10, weight=600, muted=True)
        value = _text("—", size=17, weight=600, wrap=True)
        v.addWidget(cap)
        v.addWidget(value)
        self._values[label] = value
        return block

    def row(self, label: str) -> QWidget:
        line = QWidget()
        h = QHBoxLayout(line)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(10)
        key = _text(label, size=11, muted=True)
        value = _text("—", size=11, mono=True)
        value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        h.addWidget(key)
        h.addStretch(1)
        h.addWidget(value)
        self._values[label] = value
        return line

    def set(self, label: str, value: str) -> None:
        widget = self._values.get(label)
        if widget is not None:
            widget.setText(value)

    def set_all(self, value: str) -> None:
        for widget in self._values.values():
            widget.setText(value)
