"""Dashboard: device header, honest health indicators, hardware, live data and quick actions.

Every number shown here comes from a device read or from the last diagnostic run. Missing data
is displayed as "not readable" and never replaced by a plausible-looking placeholder.
"""
from __future__ import annotations

import time

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QGridLayout, QWidget

from core.diagnostics import FindingSeverity
from core.parsers import gpu_details
from .. import theme
from ..widgets import (Badge, Card, Divider, MetricTile, ResponsiveGrid, ScoreCard, button, hbox,
                       label, scrollable, short, vbox)

QUICK_ACTIONS = [
    ("Run diagnostics", "diagnostics"),
    ("Device information", "hardware"),
    ("App manager", "apps"),
    ("Performance monitor", "monitor"),
    ("Optimization center", "optimize"),
    ("Reports", "reports"),
]

ISSUE_LEVELS = (FindingSeverity.CRITICAL, FindingSeverity.HIGH,
                FindingSeverity.MEDIUM, FindingSeverity.LOW)


class DashboardPage(QWidget):
    refresh_requested = Signal()
    diagnostics_requested = Signal()
    monitor_toggle_requested = Signal(bool)
    report_requested = Signal()
    navigate_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._monitoring_active = False
        self._device = None
        self._last_update: float | None = None

        content = QWidget()
        root = vbox(margins=(22, 18, 22, 22), spacing=14)

        # ---------------------------------------------------------- device header
        self.title = label("No device connected", "h1")
        self.subtitle = label("Connect a phone over USB or Wireless ADB to begin.", "sub")
        self.meta = label("", "faint")
        self.conn_badge = Badge("Disconnected", "warn")
        self.adb_badge = Badge("ADB unknown", "muted")
        self.adapter_badge = Badge("No adapter", "muted")
        self.refresh_btn = button("Refresh", self.refresh_requested.emit, "ghost",
                                  "Re-read device properties and one live sample.")
        self.diag_btn = button("Run diagnostics", self.diagnostics_requested.emit, "primary",
                               "Read-only: properties, one live sample and capability probes.")

        left = vbox(self.title, self.subtitle, self.meta,
                    hbox(self.conn_badge, self.adb_badge, self.adapter_badge, None, spacing=6),
                    spacing=5)
        self.report_btn = button("Generate report", self.report_requested.emit, "ghost")
        right = vbox(hbox(self.refresh_btn, self.diag_btn, spacing=8),
                     hbox(self.report_btn, None), spacing=8)
        hero = Card()
        hero.add(hbox(left, None, right, spacing=14))
        root.addWidget(hero)

        # ---------------------------------------------------------- health indicators
        self.t_health = ScoreCard(
            "Device health", "not run", "No diagnostics yet",
            hint="Weighted severity of the findings that were actually measured. Restricted or "
                 "unavailable metrics are never treated as healthy, so missing evidence can only "
                 "hold this number back - it can never raise it.")
        self.t_coverage = ScoreCard(
            "Diagnostic coverage", "-", "no probes have run yet", "%",
            hint="Share of capability probes that returned usable data. Restricted, failed and "
                 "not-assessed probes count as not assessed, never as verified.")
        self.t_confidence = ScoreCard(
            "Confidence", "-", "no evidence collected yet", "%",
            hint="How strongly the evidence supports the findings (verified > reported > "
                 "estimated). This measures evidence quality, not device health.")
        self.t_issues = ScoreCard(
            "Issues detected", "-", "critical / high / medium / low",
            hint="Findings that need attention in the last run. Informational findings are listed "
                 "on the diagnostics page but are not counted here.")
        root.addWidget(ResponsiveGrid((self.t_health, self.t_coverage, self.t_confidence,
                                       self.t_issues), min_column=156))
        explain = Card("How to read these numbers")
        explain.add(label(
            "Device health is a 0-100 score built only from problems that were measured; a metric "
            "Android denies the shell user is not scored as healthy, it is left out.", "note"))
        explain.add(label(
            "Diagnostic coverage is the share of capability probes that returned usable data. "
            "Restricted and failed probes are reported as not assessed, so a low coverage means "
            "fewer conclusions are supported - not that the device is faulty.", "note"))
        explain.add(label(
            "Confidence describes how verifiable the evidence is (verified, reported or estimated). "
            "It is independent of the health score, and none of the three numbers is adjusted to "
            "look better or worse.", "note"))
        root.addWidget(explain)

        # ---------------------------------------------------------- hardware
        self.hw_cpu = MetricTile("CPU", "not readable", "cores and ABI")
        self.hw_gpu = MetricTile("GPU", "not readable", "renderer when exposed")
        self.hw_ram = MetricTile("RAM", "not readable", "physical memory")
        self.hw_storage = MetricTile("Storage", "not readable", "data partition")
        self.hw_battery = MetricTile("Battery", "not readable", "level and temperature")
        hw_card = Card("Hardware overview")
        hw_card.add(ResponsiveGrid((self.hw_cpu, self.hw_gpu, self.hw_ram,
                                    self.hw_storage, self.hw_battery), min_column=168))
        root.addWidget(hw_card)

        # ---------------------------------------------------------- live data
        self.live_badge = Badge("monitoring off", "muted")
        self.live_note = label("No live sample yet. Start monitoring or press Refresh.", "note")
        self.monitor_btn = button("Pause monitoring", self._toggle_monitor, "ghost",
                                  "Pause only stops polling; the last sample stays visible.")
        live_head = hbox(label("Live monitoring", "h2"), self.live_badge, self.live_note,
                         None, self.monitor_btn, spacing=8)
        self.t_cpu = MetricTile("CPU load", "not readable", "single /proc/stat delta")
        self.t_ram = MetricTile("RAM in use", "not readable", "waiting for a live sample")
        self.t_battery = MetricTile("Battery", "not readable", "level and charge state")
        self.t_thermal = MetricTile("Temperature", "not readable", "battery / thermal zones")
        self.t_storage = MetricTile("Storage free", "not readable", "df -k /data")
        self.live_detail = label("", "faint")
        live_card = Card()
        live_card.add(live_head)
        live_card.add(Divider())
        live_card.add(ResponsiveGrid((self.t_cpu, self.t_ram, self.t_battery,
                                      self.t_thermal, self.t_storage), min_column=168))
        live_card.add(self.live_detail)
        root.addWidget(live_card)

        # ---------------------------------------------------------- quick actions
        quick_card = Card("Quick actions")
        quick_grid = QGridLayout()
        quick_grid.setSpacing(8)
        for i, (text, key) in enumerate(QUICK_ACTIONS):
            btn = button(text, lambda _=False, k=key: self.navigate_requested.emit(k), "quickAction")
            quick_grid.addWidget(btn, i // 3, i % 3)
        for col in range(3):
            quick_grid.setColumnStretch(col, 1)
        quick_card.add_layout(quick_grid)
        root.addWidget(quick_card)

        # ---------------------------------------------------------- insights
        self.intel_badge = Badge("no analysis", "muted")
        self.intel_summary = label(
            "Run diagnostics to derive insights from the device profile, capabilities, findings "
            "and correlations.", "note")
        intel_card = Card("Device insights")
        intel_card.add(hbox(self.intel_badge, None, spacing=8))
        intel_card.add(self.intel_summary)
        root.addWidget(intel_card)

        # ---------------------------------------------------------- warnings
        self.warnings = label("No warnings. Diagnostics have not been run yet.", "note")
        warn_card = Card("Warnings and important findings")
        warn_card.add(self.warnings)
        root.addWidget(warn_card)

        root.addStretch(1)
        content.setLayout(root)
        outer = vbox(margins=(0, 0, 0, 0))
        outer.addWidget(scrollable(content))
        self.setLayout(outer)

    # ---------------------------------------------------------------- helpers
    def _toggle_monitor(self):
        self._monitoring_active = not self._monitoring_active
        self.monitor_toggle_requested.emit(self._monitoring_active)
        self.set_monitoring(self._monitoring_active)

    def set_monitoring(self, active: bool):
        self._monitoring_active = active
        self.monitor_btn.setText("Pause monitoring" if active else "Resume monitoring")
        self.live_badge.set_tone("ok" if active else "muted",
                                 "LIVE" if active else "monitoring off")
        self._refresh_live_note()

    def _refresh_live_note(self):
        if self._last_update is None:
            self.live_note.setText("No live sample yet. Start monitoring or press Refresh.")
            return
        stamp = time.strftime("%H:%M:%S", time.localtime(self._last_update))
        if self._monitoring_active:
            self.live_note.setText(f"Values are live · last sample {stamp}")
        else:
            self.live_note.setText(f"Monitoring paused · showing the last recorded sample ({stamp})")

    def set_adb_status(self, ok: bool, text: str):
        self.adb_badge.set_tone("ok" if ok else "warn", text)

    def set_connection(self, level: str, text: str):
        self.conn_badge.set_tone(level, text)

    # ---------------------------------------------------------------- data
    def update_device(self, info, adapter_badge: str = "", parsed: dict | None = None):
        self._device = info
        if info is None:
            self.title.setText("No device connected")
            self.subtitle.setText("Connect a phone over USB or Wireless ADB to begin.")
            self.meta.setText("")
            self.adapter_badge.set_tone("muted", "No adapter")
            return
        self.title.setText(info.display_title)
        vendor = getattr(info, "manufacturer", "") or ""
        model = getattr(info, "model", "") or ""
        self.subtitle.setText(" · ".join(p for p in (vendor, model.replace("_", " "),
                                                      info.android_version_display) if p))
        self.meta.setText(" · ".join(p for p in (
            f"serial {info.serial}" if info.serial else "",
            f"build {info.build_id}" if info.build_id else "",
            f"codename {getattr(info, 'codename', '')}" if getattr(info, "codename", "") else "",
        ) if p))
        self.adapter_badge.set_tone("info", adapter_badge or "Generic Android")

        cores = getattr(info, "cpu_cores", 0) or 0
        abi = getattr(info, "cpu_architecture", "") or ""
        self.hw_cpu.set_value(f"{cores} cores" if cores else None, abi or "ABI not reported")
        self.hw_cpu.set_tooltip(f"{cores} logical cores · {abi or 'ABI not reported'}")
        gpu = gpu_details(getattr(info, "gpu_renderer", "") or "")
        if gpu["available"]:
            self.hw_gpu.set_value(short(gpu["summary"] or gpu["vendor"], 26),
                                  short(gpu["detail"], 46) if gpu["detail"] else
                                  "reported by SurfaceFlinger")
            self.hw_gpu.set_tooltip("Renderer reported by dumpsys SurfaceFlinger\n"
                                    f"{gpu['raw']}")
        else:
            self.hw_gpu.set_value(None, "not exposed to the shell user")
            self.hw_gpu.set_tooltip("SurfaceFlinger renderer is not readable for the shell user "
                                    "on this Android build.")
        storage = getattr(info, "total_storage_bytes", 0) or 0
        self.hw_storage.set_value(f"{storage / 1024 ** 3:.0f} GB" if storage else None,
                                  "data partition")

    def update_live(self, sample: dict):
        if not sample:
            return
        self._last_update = time.time()
        self._refresh_live_note()

        used = sample.get("ram_used_pct")
        avail = sample.get("ram_avail_mb")
        total = sample.get("ram_total")
        self.t_ram.set_value(f"{used:.0f}%" if used is not None else None,
                             (f"{avail:.0f} MB available" if avail is not None else
                              "available RAM not readable"))
        if total:
            self.hw_ram.set_value(f"{total / 1024 ** 2:.1f} GB",
                                  f"{used:.0f}% in use right now" if used is not None else "total RAM")

        disk = sample.get("disk")
        if disk:
            total_gb = disk[0] * 1024 / 1024 ** 3
            free_gb = disk[2] * 1024 / 1024 ** 3
            self.t_storage.set_value(f"{free_gb:.1f} GB",
                                     f"free of {total_gb:.0f} GB · {100 * disk[1] / disk[0]:.0f}% used")
            if not (getattr(self._device, "total_storage_bytes", 0) or 0):
                self.hw_storage.set_value(f"{total_gb:.0f} GB", "data partition")
        else:
            self.t_storage.set_value(None, "df output not readable")

        level = sample.get("batt_level")
        status = sample.get("batt_status") or ""
        cur = sample.get("cur_ma")
        self.t_battery.set_value(f"{level}%" if level is not None else None,
                                 " · ".join(p for p in (status, f"{cur:.0f} mA" if cur is not None else "") if p)
                                 or "charge state not reported")
        self.hw_battery.set_value(f"{level}%" if level is not None else None,
                                  f"{status or 'state unknown'}"
                                  + (f" · {sample['batt_temp']:.1f} °C" if sample.get("batt_temp") is not None else ""))

        cpu = sample.get("cpu_pct")
        self.t_cpu.set_value(f"{cpu:.0f}%" if cpu is not None else None,
                             "one /proc/stat delta" if cpu is not None else "needs a second sample")

        zone, temp = sample.get("zone_max"), sample.get("batt_temp")
        values = [v for v in (zone, temp) if v is not None]
        self.t_thermal.set_value(f"{max(values):.0f} °C" if values else None,
                                 " · ".join(p for p in (
                                     f"zone {zone:.1f} °C" if zone is not None else "",
                                     f"battery {temp:.1f} °C" if temp is not None else "") if p)
                                 or "thermal sensors not readable")

        psi = sample.get("psi_some10")
        bits = []
        if psi is not None:
            bits.append(f"memory pressure {psi:.1f}%")
        if sample.get("thermal_status") is not None:
            bits.append(f"thermal status {sample['thermal_status']}")
        self.live_detail.setText(" · ".join(bits) if bits else
                                 "Memory pressure and thermal status are not exposed on this build.")

    def update_diagnostics(self, result, health):
        if result is None:
            self.t_health.set_value("not run", "Run diagnostics to measure this device.", tone="muted")
            self.t_coverage.set_value(None, "no probes ran - nothing was assessed")
            self.t_confidence.set_value(None, "no evidence collected yet")
            self.t_issues.set_value("-", "run diagnostics first", tone="muted")
            return
        status = health.status.name.lower() if health else "unknown"
        score = getattr(health, "score", None)
        self.t_health.set_value(score if score is not None else status.upper(),
                                f"{status.upper()}" + ("" if score is not None else
                                                       " · not scorable from the evidence"),
                                tone=theme.HEALTH_TONE.get(status, "muted"),
                                suffix="/100" if score is not None else "")

        coverage = getattr(health, "coverage", None)
        conf = getattr(health, "confidence", None)
        detail = (getattr(health, "coverage_detail", {}) or {})
        if coverage is not None:
            self.t_coverage.set_value(
                coverage, f"{detail.get('restricted', 0)} restricted · "
                          f"{detail.get('failed', 0)} failed · {detail.get('unknown', 0)} not assessed",
                tone="ok" if coverage >= 80 else "warn" if coverage >= 50 else "bad")
            self.t_coverage.setToolTip(
                f"{coverage}% of capability probes returned usable data. "
                f"{detail.get('verified', 0)} verified, {detail.get('reported', 0)} reported, "
                f"{detail.get('estimated', 0)} estimated. Restricted and failed probes are not "
                "counted as assessed.")
        else:
            self.t_coverage.set_value(None, "no probes ran - nothing was assessed")
        if conf is not None:
            self.t_confidence.set_value(conf, "verified and reported evidence only",
                                        tone="ok" if conf >= 85 else "warn" if conf >= 60 else "bad")
        else:
            self.t_confidence.set_value(None, "no evidence collected")

        counts = {sev: len(result.get_findings_by_severity(sev)) for sev in ISSUE_LEVELS}
        total = sum(counts.values())
        tone = "bad" if counts[FindingSeverity.CRITICAL] else \
               "warn" if (counts[FindingSeverity.HIGH] or counts[FindingSeverity.MEDIUM]) else \
               "ok" if not total else "info"
        self.t_issues.set_value(total,
                                " · ".join(f"{sev.name.lower()} {n}" for sev, n in counts.items() if n)
                                or "no actionable findings",
                                tone=tone)

        problems = [f for findings in result.findings.values() for f in findings
                    if f.severity in (FindingSeverity.CRITICAL, FindingSeverity.HIGH,
                                      FindingSeverity.MEDIUM)]
        if problems:
            self.warnings.setText("\n".join(
                f"[{f.severity.name}] {f.detected_condition}" for f in problems[:6]))
        else:
            self.warnings.setText("No critical, high or medium findings in the last run.")
        self.live_note.setToolTip(f"Last diagnostics: {result.timestamp.strftime('%Y-%m-%d %H:%M:%S')}"
                                  if result.timestamp else "")

    def update_intelligence(self, intelligence):
        """Show the aggregate insight/capability summary for the last analysis."""
        if intelligence is None:
            self.intel_badge.set_tone("muted", "no analysis")
            self.intel_summary.setText(
                "Run diagnostics to derive insights from the device profile, capabilities, "
                "findings and correlations.")
            return
        insights = getattr(intelligence, "insights", None)
        caps = getattr(intelligence, "capabilities", None)
        profile = getattr(intelligence, "profile", None)
        count = len(insights.insights) if insights else 0
        high = insights.high_priority if insights else 0
        tone = "bad" if high else "info" if count else "ok"
        self.intel_badge.set_tone(tone, f"{count} insight{'s' if count != 1 else ''}"
                                        + (f" · {high} high priority" if high else ""))
        lines: list[str] = []
        if insights and insights.insights:
            lines.extend(f"[{i.priority}] {i.title}" for i in insights.insights[:3])
        if caps is not None:
            lines.append(f"Capabilities: {caps.supported} supported, {caps.partial} partial, "
                         f"{caps.blocked} blocked of {len(caps.records)} known.")
        if profile is not None:
            lines.append(f"Profile coverage: {profile.coverage_pct}% "
                         f"({profile.known_count}/{len(profile.fields)} fields).")
        self.intel_summary.setText("\n".join(lines) or "No insight could be derived from this session.")

    def set_warning(self, text: str):
        self.warnings.setText(text)
