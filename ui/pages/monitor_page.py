"""Live monitor: real samples only, with pause, recording and CSV export."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QWidget

from ..widgets import (Badge, Card, MetricTile, ResponsiveGrid, Spark, button, fill_table, hbox,
                       label, make_table, scrollable, vbox)

THERMAL_NAMES = {0: "None", 1: "Light", 2: "Moderate", 3: "Severe", 4: "Critical", 5: "Emergency", 6: "Shutdown"}


class MonitorPage(QWidget):
    pause_toggled = Signal(bool)
    record_toggled = Signal(bool)
    export_requested = Signal()
    interval_changed = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._paused = False
        self._recording = False

        content = QWidget()
        root = vbox(margins=(22, 20, 22, 22), spacing=14)

        title_row = hbox(label("Live monitor", "h1"), None,
                         self._interval_combo(), button("Pause", self._toggle_pause, "ghost"))
        self.pause_btn = title_row.itemAt(3).widget()
        self.record_btn = button("Start recording", self._toggle_record)
        self.export_btn = button("Export CSV", self.export_requested.emit, "ghost")
        title_row.addWidget(self.record_btn)
        title_row.addWidget(self.export_btn)
        root.addLayout(title_row)

        self.status = label(
            "Samples arrive from the monitor thread. A paused monitor stops issuing ADB commands.", "note")
        root.addWidget(self.status)

        self.t_cpu = MetricTile("CPU load", "-", "needs two /proc/stat samples")
        self.t_ram = MetricTile("RAM in use", "-", "MemTotal / MemAvailable")
        self.t_psi = MetricTile("Memory pressure", "-", "PSI some/full avg10")
        self.t_batt = MetricTile("Battery", "-", "level / temperature")
        self.t_thermal = MetricTile("Hottest zone", "-", "thermal_zone*")
        self.t_disk = MetricTile("Storage", "-", "df -k /data")
        root.addWidget(ResponsiveGrid((self.t_cpu, self.t_ram, self.t_psi, self.t_batt,
                                       self.t_thermal, self.t_disk), min_column=176))

        self.spark_cpu = Spark("#6ea8ff", n=150, vmax=100.0)
        self.spark_ram = Spark("#a78bfa", n=150, vmax=100.0)
        self.spark_temp = Spark("#fbbf24", n=150, vmax=80.0, autoscale=True)
        chart_card = Card("History (this session)")
        chart_card.add(label("CPU load %", "sub"))
        chart_card.add(self.spark_cpu)
        chart_card.add(label("RAM in use %", "sub"))
        chart_card.add(self.spark_ram)
        chart_card.add(label("Temperature °C", "sub"))
        chart_card.add(self.spark_temp)
        chart_card.add(label("Charts start empty and only grow when real samples arrive.", "note"))
        root.addWidget(chart_card)

        self.t_freq = make_table(["Cluster", "Current MHz", "Max MHz", "Governor"])
        freq_card = Card("CPU frequency policies")
        freq_card.add(self.t_freq)
        freq_card.add(label("Android may restrict cpufreq to the shell user; empty rows mean "
                            "'not readable', not '0 MHz'.", "note"))
        root.addWidget(freq_card)

        self.t_zones = make_table(["Thermal zone", "Temperature °C"])
        self.thermal_badge = Badge("thermal status unknown", "muted")
        zone_card = Card("Thermal zones")
        zone_card.add(self.thermal_badge)
        zone_card.add(self.t_zones)
        root.addWidget(zone_card)

        self.rec_info = label("Not recording.", "note")
        root.addWidget(self.rec_info)
        root.addStretch(1)

        content.setLayout(root)
        outer = vbox()
        outer.addWidget(scrollable(content))
        self.setLayout(outer)

    def _interval_combo(self) -> QComboBox:
        self.interval = QComboBox()
        for text, value in (("1 s", 1.0), ("2 s", 2.0), ("3 s", 3.0), ("5 s", 5.0), ("10 s", 10.0)):
            self.interval.addItem(text, value)
        self.interval.setCurrentIndex(1)
        self.interval.currentIndexChanged.connect(
            lambda i: self.interval_changed.emit(float(self.interval.itemData(i) or 2.0)))
        return self.interval

    # ------------------------------------------------------------- controls
    def _toggle_pause(self):
        self._paused = not self._paused
        self.pause_btn.setText("Resume" if self._paused else "Pause")
        self.pause_toggled.emit(self._paused)
        self.status.setText("Monitoring paused - no ADB polling is issued." if self._paused
                            else "Monitoring resumed.")

    def _toggle_record(self):
        self._recording = not self._recording
        self.record_btn.setText("Stop recording" if self._recording else "Start recording")
        self.record_toggled.emit(self._recording)

    def set_recording(self, active: bool, text: str = ""):
        self._recording = active
        self.record_btn.setText("Stop recording" if active else "Start recording")
        self.rec_info.setText(text or ("Recording samples..." if active else "Not recording."))

    def set_paused(self, paused: bool):
        self._paused = paused
        self.pause_btn.setText("Resume" if paused else "Pause")

    # ---------------------------------------------------------------- data
    def update_live(self, sample: dict):
        if not sample:
            return
        cpu = sample.get("cpu_pct")
        used = sample.get("ram_used_pct")
        self.t_cpu.set_value(f"{cpu:.0f}%" if cpu is not None else None, "single /proc/stat delta")
        self.t_ram.set_value(f"{used:.0f}%" if used is not None else None,
                             f"{sample['ram_avail_mb']:.0f} MB available"
                             if sample.get("ram_avail_mb") is not None else "available RAM unknown")
        psi_s, psi_f = sample.get("psi_some10"), sample.get("psi_full10")
        self.t_psi.set_value(f"{psi_s:.1f}%" if psi_s is not None else None,
                             f"full {psi_f:.1f}%" if psi_f is not None else "PSI not exposed")
        level, temp = sample.get("batt_level"), sample.get("batt_temp")
        self.t_batt.set_value(f"{level}%" if level is not None else None,
                              (f"{temp:.1f} °C · {sample.get('batt_status', '')}" if temp is not None
                               else "temperature not readable"))
        zone = sample.get("zone_max")
        self.t_thermal.set_value(f"{zone:.1f} °C" if zone is not None else None,
                                 f"{len(sample.get('zones') or [])} zone(s) readable")
        disk = sample.get("disk")
        if disk:
            self.t_disk.set_value(f"{disk[2] * 1024 / 1024 ** 3:.1f} GB free",
                                  f"{100 * disk[1] / disk[0]:.0f}% used")
        else:
            self.t_disk.set_value(None, "df output not readable")

        self.spark_cpu.push(cpu)
        self.spark_ram.push(used)
        self.spark_temp.push(zone if zone is not None else temp)

        policies = sample.get("policies") or []
        fill_table(self.t_freq, [
            [p.get("name", "?"),
             (p.get("cur") or 0) // 1000 if p.get("cur") else None,
             (p.get("hw_max") or 0) // 1000 if p.get("hw_max") else None,
             p.get("gov") or "not reported"] for p in policies
        ] or [["not readable", "-", "-", "cpufreq is restricted by Android on this build"]])
        zones = sample.get("zones") or []
        fill_table(self.t_zones, [[n, f"{t:.1f}"] for n, t in zones]
                   or [["thermal_zone*", "not readable"]])
        status = sample.get("thermal_status")
        if status is not None:
            tone = "ok" if status <= 1 else ("warn" if status <= 3 else "bad")
            self.thermal_badge.set_tone(tone, f"thermal status: {THERMAL_NAMES.get(status, status)}")
        else:
            self.thermal_badge.set_tone("muted", "thermal status not reported")

    def clear_history(self):
        self.spark_cpu.clear()
        self.spark_ram.clear()
        self.spark_temp.clear()
