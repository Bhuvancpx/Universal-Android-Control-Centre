"""The recovered Figma dashboard, reconstructed in PySide6.

Structure and proportions follow the 1280x1080 render: 63 px header (owned by
the shell), readiness banner, four metric cards, health card beside CPU/network
cards, then quick actions beside recent activity.

Every number comes from the monitor's live sample, the static device info or the
action history. Anything not measured is shown as an em dash - the Figma sample
values (92 score, 38 ms, 87 %) are never used as data.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QGridLayout, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout, QWidget)

from .. import tokens as T
from ..components.card import Card
from ..components.dashboard_parts import (ActionTile, ActivityRow, CheckRow,
                                          HealthRing, IconTile, MetricCard)
from ..components.pills import Pill
from ..widgets import Spark
from core import health as H
from core import parsers as P

GB = 1024.0 * 1024.0          # df -k / meminfo kB -> GB
MB = 1024.0

# health check state -> dashboard tone
STATE_TONES = {H.PASS: T.SUCCESS, H.WARN: T.WARNING, H.FAIL: T.DANGER, H.UNAVAILABLE: T.MUTED}

# Dashboard layout presets (Settings > Dashboard layout). "balanced" is the
# recovered Figma geometry; the other two scale the same structure so the
# difference is visible without changing any card's content or binding.
PRESETS = {
    "compact": {"pad_l": 20, "pad_t": 12, "pad_r": 20, "pad_b": 14, "gap": 10,
                "gutter": 12, "banner": 70, "metric": 124, "health": 180,
                "cpu": 88, "network": 76},
    "balanced": {"pad_l": T.CONTENT_PAD_L, "pad_t": T.CONTENT_PAD_T,
                 "pad_r": T.CONTENT_PAD_R, "pad_b": 24, "gap": T.CONTENT_GAP,
                 "gutter": T.GUTTER, "banner": T.BANNER_H, "metric": T.METRIC_CARD_H,
                 "health": T.HEALTH_H, "cpu": 96, "network": 84},
    # Wide keeps the balanced vertical rhythm (so it still fits the 778 px
    # frame) and widens the margins/gutters instead of growing taller.
    "wide": {"pad_l": 46, "pad_t": 14, "pad_r": 46, "pad_b": 18, "gap": 14,
             "gutter": 36, "banner": 74, "metric": 136, "health": 186,
             "cpu": 92, "network": 80},
}
DASHBOARD_CARD_KEYS = ("battery", "memory", "storage", "connection", "health",
                       "cpu", "network", "quick_actions", "recent_activity")


class DashboardPage(QWidget):
    refresh_requested = Signal()
    settings_requested = Signal()
    action = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("page")
        self.sample: dict = {}
        self.info: dict = {}
        self.serial: str | None = None
        self.connected = False

        self.preset = "balanced"
        self.hidden: set[str] = set()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(T.CONTENT_PAD_L, T.CONTENT_PAD_T, T.CONTENT_PAD_R, 24)
        outer.setSpacing(T.CONTENT_GAP)
        self._outer = outer
        self.banner_card = self._banner()
        outer.addWidget(self.banner_card)
        self._metrics_row = self._metrics()
        self._metrics_layout = self._metrics_row.layout()
        outer.addWidget(self._metrics_row)
        self._middle_row = self._middle()
        self._middle_layout = self._middle_row.layout()
        outer.addWidget(self._middle_row)
        # The bottom row absorbs the height the window has left over, so the
        # dashboard ends at its own padding instead of leaving a dead band at
        # the foot of the frame (measured 78 px before this change).
        self._bottom_row = self._bottom()
        self._bottom_layout = self._bottom_row.layout()
        outer.addWidget(self._bottom_row, 1)
        self.apply_preset("balanced")
        self.apply_visibility(set())

    # ------------------------------------------------------------ banner
    def _banner(self) -> Card:
        card = Card(padding=(18, 12, 18, 12), spacing=4)
        card.setFixedHeight(T.BANNER_H)
        h = QHBoxLayout()
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(14)

        tile = IconTile("device", T.ACCENT, 44)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(1)
        self.banner_title = QLabel("No device connected")
        self.banner_title.setStyleSheet(f"color: {T.TEXT}; font-size: 18px; font-weight: 700;")
        self.banner_title.setWordWrap(True)
        self.banner_meta = QLabel("Connect the phone with USB debugging enabled")
        self.banner_meta.setStyleSheet(f"color: {T.MUTED}; font-size: 11px;")
        self.banner_meta.setWordWrap(True)
        col.addWidget(self.banner_title)
        col.addWidget(self.banner_meta)

        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(2)
        right.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.adb_pill = Pill("No ADB session", "muted")
        self.serial_label = QLabel("SERIAL —")
        self.serial_label.setStyleSheet(f"color: {T.MUTED}; font-size: 9px; font-weight: 600;")
        self.serial_label.setAlignment(Qt.AlignRight)
        right.addWidget(self.adb_pill, 0, Qt.AlignRight)
        right.addWidget(self.serial_label, 0, Qt.AlignRight)

        h.addWidget(tile)
        h.addLayout(col, 1)
        h.addLayout(right)
        card.body.addLayout(h)
        return card

    # ----------------------------------------------------------- metrics
    def _metrics(self) -> QWidget:
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(10)
        self.card_battery = MetricCard("BATTERY", "battery", T.SUCCESS)
        self.card_memory = MetricCard("MEMORY", "memory", T.INFO)
        self.card_storage = MetricCard("STORAGE", "storage", T.ACCENT)
        # Muted base tone: the card is green only while a session is verified.
        self.card_link = MetricCard("CONNECTION", "device", T.MUTED)
        for c in (self.card_battery, self.card_memory, self.card_storage, self.card_link):
            h.addWidget(c, 1)
        return row

    # ------------------------------------------------------------ middle
    def _middle(self) -> QWidget:
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(T.GUTTER)

        self.health_card = self._health_card()
        h.addWidget(self.health_card, 60)

        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(13)
        self.cpu_card = self._cpu_card()
        self.network_card = self._network_card()
        right.addWidget(self.cpu_card)
        right.addWidget(self.network_card)
        holder = QWidget()
        holder.setLayout(right)
        self._right_col = holder
        h.addWidget(holder, 40)
        return row

    def _health_card(self) -> Card:
        card = Card(padding=(18, 14, 18, 12), spacing=10)
        card.setMinimumHeight(T.HEALTH_H)

        head = QWidget()
        hh = QHBoxLayout(head)
        hh.setContentsMargins(0, 0, 0, 0)
        title = QLabel("Device health overview")
        title.setStyleSheet(f"color: {T.TEXT}; font-size: 13px; font-weight: 600;")
        self.health_pill = Pill("Waiting for data", "muted")
        hh.addWidget(title)
        hh.addStretch(1)
        hh.addWidget(self.health_pill)
        card.add(head)

        body = QWidget()
        bh = QHBoxLayout(body)
        bh.setContentsMargins(0, 0, 0, 0)
        bh.setSpacing(18)
        self.ring = HealthRing()
        bh.addWidget(self.ring, 0, Qt.AlignVCenter)

        checks = QVBoxLayout()
        checks.setContentsMargins(0, 0, 0, 0)
        checks.setSpacing(4)
        self.check_rows = {}
        for key, label in (("battery", "Battery level & temp"), ("thermal", "Thermal state"),
                           ("memory", "Memory pressure"), ("storage", "Storage condition"),
                           ("link", "ADB session")):
            r = CheckRow(label)
            self.check_rows[key] = r
            checks.addWidget(r)
        bh.addLayout(checks, 1)
        card.add(body)

        self.health_footer = QLabel("Waiting for the first device sample")
        self.health_footer.setStyleSheet(f"color: {T.MUTED}; font-size: 10px;")
        self.health_footer.setWordWrap(True)
        card.add(self.health_footer)
        return card

    def _cpu_card(self) -> Card:
        card = Card(padding=(16, 12, 16, 10), spacing=4)
        card.setMinimumHeight(96)

        head = QLabel("CPU ACTIVITY")
        f = head.font()
        f.setPixelSize(T.TYPE_CAPTION)
        f.setWeight(QFont.Weight.DemiBold)
        head.setFont(f)
        head.setStyleSheet(f"color: {T.MUTED};")
        card.add(head)

        body = QWidget()
        bh = QHBoxLayout(body)
        bh.setContentsMargins(0, 0, 0, 0)
        bh.setSpacing(12)

        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(0)
        self.cpu_value = QLabel("—")
        self.cpu_value.setStyleSheet(f"color: {T.TEXT}; font-size: {T.TYPE_METRIC}px; font-weight: 700;")
        self.cpu_sub = QLabel("Waiting for a sample")
        self.cpu_sub.setStyleSheet(f"color: {T.MUTED}; font-size: 10px;")
        self.cpu_sub.setWordWrap(True)
        left.addWidget(self.cpu_value)
        left.addWidget(self.cpu_sub)

        self.spark = Spark(T.ACCENT, n=90, vmax=100.0)
        self.spark.setMinimumHeight(46)

        bh.addLayout(left, 0)
        bh.addWidget(self.spark, 1)
        card.add(body)
        return card

    def _network_card(self) -> Card:
        card = Card(padding=(16, 10, 16, 10), spacing=2)
        card.setMinimumHeight(84)

        h = QHBoxLayout()
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(10)
        self.net_tile = IconTile("device", T.MUTED, 28)
        h.addWidget(self.net_tile)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        # This card reports the ADB session only. Nothing here measures the
        # network, so it is not called NETWORK STATUS and claims no quality.
        label = QLabel("ADB SESSION")
        f = label.font()
        f.setPixelSize(T.TYPE_CAPTION)
        f.setWeight(QFont.Weight.DemiBold)
        label.setFont(f)
        label.setStyleSheet(f"color: {T.MUTED};")
        self.net_value = QLabel("—")
        self.net_value.setStyleSheet(f"color: {T.TEXT}; font-size: 13px; font-weight: 600;")
        self.net_value.setWordWrap(True)
        self.net_sub = QLabel("Transport only · Wi-Fi is not measured")
        self.net_sub.setStyleSheet(f"color: {T.MUTED}; font-size: 10px;")
        self.net_sub.setWordWrap(True)
        col.addWidget(label)
        col.addWidget(self.net_value)
        col.addWidget(self.net_sub)

        self.net_pill = Pill("Unknown", "muted")
        h.addLayout(col, 1)
        h.addWidget(self.net_pill, 0, Qt.AlignTop)
        card.body.addLayout(h)
        return card

    # ------------------------------------------------------------ bottom
    def _bottom(self) -> QWidget:
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(T.GUTTER)

        quick = Card(padding=(16, 12, 16, 12), spacing=8)
        self.quick_card = quick
        title = QLabel("Quick actions")
        title.setStyleSheet(f"color: {T.TEXT}; font-size: 13px; font-weight: 600;")
        quick.add(title)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)
        tiles = (("diagnostics", "Run diagnostics", "Capability probe", "pulse", T.INFO),
                 ("refresh", "Refresh metrics", "Update live readings", "refresh", T.SUCCESS),
                 ("report", "Device report", "Report tools", "report", T.ACCENT),
                 ("tools", "System tools", "Optimise tools", "tools", T.WARNING))
        for i, (key, t, sub, shape, tone) in enumerate(tiles):
            tile = ActionTile(key, t, sub, shape, tone)
            tile.clicked.connect(self.action.emit)
            grid.addWidget(tile, i // 2, i % 2)
        quick.body.addLayout(grid)
        # Keep the tiles at their natural height while the card fills the row.
        quick.body.addStretch(1)
        h.addWidget(quick, 42)

        activity = Card(padding=(16, 12, 16, 10), spacing=6)
        self.activity_card = activity
        head = QWidget()
        hh = QHBoxLayout(head)
        hh.setContentsMargins(0, 0, 0, 0)
        at = QLabel("Recent diagnostic activity")
        at.setStyleSheet(f"color: {T.TEXT}; font-size: 13px; font-weight: 600;")
        view_all = QPushButton("View all")
        view_all.setCursor(Qt.PointingHandCursor)
        view_all.setAccessibleName("View all activity")
        view_all.clicked.connect(lambda: self.action.emit("safety"))
        hh.addWidget(at)
        hh.addStretch(1)
        hh.addWidget(view_all)
        activity.add(head)

        self.activity_box = QVBoxLayout()
        self.activity_box.setContentsMargins(0, 0, 0, 0)
        self.activity_box.setSpacing(6)
        activity.body.addLayout(self.activity_box)
        self._empty_activity()
        activity.body.addStretch(1)
        h.addWidget(activity, 58)
        return row

    def _empty_activity(self) -> None:
        label = QLabel("No activity recorded yet. Applied tweaks, backups and recordings appear here.")
        label.setStyleSheet(f"color: {T.MUTED}; font-size: 11px;")
        label.setWordWrap(True)
        self.activity_box.addWidget(label)

    # ------------------------------------------------------- personalization
    def apply_preset(self, preset: str) -> None:
        """Apply Compact / Balanced / Wide geometry (no data is touched)."""
        if preset not in PRESETS:
            preset = "balanced"
        geom = PRESETS[preset]
        self.preset = preset
        self._outer.setContentsMargins(geom["pad_l"], geom["pad_t"],
                                       geom["pad_r"], geom["pad_b"])
        self._outer.setSpacing(geom["gap"])
        for layout in (self._metrics_layout, self._middle_layout, self._bottom_layout):
            layout.setSpacing(geom["gutter"])
        self.banner_card.setFixedHeight(geom["banner"])
        for card in (self.card_battery, self.card_memory, self.card_storage, self.card_link):
            card.setFixedHeight(geom["metric"])
        self.health_card.setMinimumHeight(geom["health"])
        self.cpu_card.setMinimumHeight(geom["cpu"])
        self.network_card.setMinimumHeight(geom["network"])
        self.updateGeometry()

    def apply_visibility(self, hidden) -> None:
        """Show every dashboard card except the keys listed in `hidden`."""
        valid = {k for k in (hidden or []) if isinstance(k, str) and k in DASHBOARD_CARD_KEYS}
        self.hidden = valid
        metric_cards = {"battery": self.card_battery, "memory": self.card_memory,
                        "storage": self.card_storage, "connection": self.card_link}
        for key, card in metric_cards.items():
            card.setVisible(key not in valid)
        show_metrics = any(k not in valid for k in metric_cards)
        self._metrics_row.setVisible(show_metrics)

        show_health = "health" not in valid
        show_cpu = "cpu" not in valid
        show_network = "network" not in valid
        self.health_card.setVisible(show_health)
        self.cpu_card.setVisible(show_cpu)
        self.network_card.setVisible(show_network)
        self._right_col.setVisible(show_cpu or show_network)
        self._middle_row.setVisible(show_health or show_cpu or show_network)

        show_quick = "quick_actions" not in valid
        show_activity = "recent_activity" not in valid
        self.quick_card.setVisible(show_quick)
        self.activity_card.setVisible(show_activity)
        self._bottom_row.setVisible(show_quick or show_activity)
        self.updateGeometry()

    # ---------------------------------------------------------- state API
    def set_link(self, connected: bool, message: str, serial: str | None) -> None:
        self.connected, self.serial = connected, serial
        if connected:
            self.adb_pill.set_tone("success")
            self.adb_pill.set_text("Verified ADB session")
            self.serial_label.setText(f"SERIAL {serial}" if serial else "SERIAL —")
            model = self.info.get("props", {}).get("ro.product.model") if self.info else None
            self.banner_title.setText(f"{model} is ready" if model else "Device connected")
        else:
            self.adb_pill.set_tone("muted")
            self.adb_pill.set_text("No ADB session")
            self.serial_label.setText("SERIAL —")
            self.banner_title.setText("No device connected")
            self.banner_meta.setText(message or "Connect the phone with USB debugging enabled")
            self.clear_live()
        # Connection is a state, not a quality measurement: no percentage meter
        # (100 % was hardcoded) and no "Stable" claim.
        self.card_link.set_reading(
            "ADB" if connected else "—", None,
            "Authorized ADB session" if connected else "No ADB session",
            tone=T.SUCCESS if connected else None)
        self.net_tile.set_tone(T.SUCCESS if connected else T.MUTED)
        self.net_value.setText("Session authorized" if connected else "No session")
        self.net_pill.set_tone("success" if connected else "muted")
        self.net_pill.set_text("Connected" if connected else "Offline")
        self._evaluate_health()

    def clear_live(self) -> None:
        """Drop sample-derived values so nothing stale survives a disconnect.

        Values, meters, tone colours, badges and the health card all go back to
        their empty state; no reading from the disconnected device stays on
        screen.
        """
        self.sample = {}
        for card in (self.card_battery, self.card_memory, self.card_storage, self.card_link):
            card.reset()
        self.cpu_value.setText("—")
        # The previous device's core count is device information too, so it goes.
        self.cpu_sub.setText("No device data")
        self.spark.clear()
        self.net_tile.set_tone(T.MUTED)
        self.net_value.setText("No session")
        self.net_pill.set_tone("muted")
        self.net_pill.set_text("Offline")
        self._evaluate_health()

    def update_static(self, info: dict) -> None:
        self.info = info or {}
        pr = self.info.get("props", {})
        model = pr.get("ro.product.model") or "Device"
        release = pr.get("ro.build.version.release") or "?"
        go = " Go" if str(pr.get("ro.config.low_ram", "")).lower() == "true" else ""
        platform = pr.get("ro.board.platform") or pr.get("ro.hardware") or "unknown platform"
        cores = self.info.get("nproc") or "?"
        self.banner_title.setText(f"{model} is ready" if self.connected else "No device connected")
        self.banner_meta.setText(f"Android {release}{go} · {platform} · {cores} cores")
        if not self.sample:
            self.cpu_sub.setText(f"{cores} cores")

    def update_sample(self, d: dict) -> None:
        self.sample = d or {}
        s = self.sample

        level, temp, status = s.get("batt_level"), s.get("batt_temp"), s.get("batt_status")
        # Same evaluation as the health card: a missing temperature is missing,
        # not cool.
        check = H.battery_check(level, temp)
        badge = {H.PASS: ("Good", "success"), H.WARN: ("Check", "warning"),
                 H.FAIL: ("Check", "danger")}.get(check.state)
        self.card_battery.set_reading(
            "—" if level is None else f"{level}%",
            level,
            "—" if (status is None and temp is None) else
            f"{status or 'n/a'}" + ("" if temp is None else f" · {temp:.1f} °C"),
            tone=STATE_TONES[check.state], badge=badge)

        total, avail = s.get("ram_total"), s.get("ram_avail")
        if total:
            used_gb, total_gb, avail_gb = (total - (avail or 0)) / MB / 1024, total / MB / 1024, (avail or 0) / MB / 1024
            self.card_memory.set_reading(f"{used_gb:.1f} GB", s.get("ram_used_pct"),
                                         f"of {total_gb:.1f} GB · {avail_gb:.1f} GB available")
        else:
            self.card_memory.set_reading("—", None, "Memory not readable")

        disk = s.get("disk")
        if disk:
            dt, du, dfree = (disk[0] / GB, disk[1] / GB, disk[2] / GB)
            self.card_storage.set_reading(f"{du:.1f} GB", 100 * du / dt if dt else None,
                                          f"of {dt:.1f} GB · {dfree:.1f} GB free")
        else:
            self.card_storage.set_reading("—", None, "Storage not readable")

        cpu = s.get("cpu_pct")
        self.cpu_value.setText("—" if cpu is None else f"{cpu:.0f}%")
        self.spark.push(cpu)   # None leaves a gap in the chart, never a 0 % point
        pol = s.get("policies") or []
        freq = next((p["cur"] / 1_000_000 for p in pol if p.get("cur")), None)
        gov = next((p.get("gov") for p in pol if p.get("gov")), None)
        cores = self.info.get("nproc")
        bits = [f"{cores} cores" if cores else "cores unknown"]
        if freq:
            bits.append(f"{freq:.2f} GHz")
        if gov:
            bits.append(f"{gov} governor")
        self.cpu_sub.setText(" · ".join(bits) if cpu is not None else f"{cores} cores · load not readable")

        self._evaluate_health()

    def update_activity(self, rows) -> None:
        while self.activity_box.count():
            item = self.activity_box.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        if not rows:
            self._empty_activity()
            return
        for h in rows[:3]:
            self.activity_box.addWidget(ActivityRow(*self._describe(h)))

    @staticmethod
    def _describe(row: dict) -> tuple[str, str, str, str, str]:
        action, target = row.get("action", ""), row.get("target", "")
        ok = row.get("ok", True)
        when = (row.get("time") or "")[11:16] or "—"
        icons = {"apply": ("pulse", T.SUCCESS, "Tweak applied"),
                 "revert": ("refresh", T.INFO, "Tweak reverted"),
                 "reset-default": ("refresh", T.WARNING, "Set to Android default"),
                 "backup": ("shield", T.ACCENT, "Settings backup"),
                 "restore-backup": ("shield", T.WARNING, "Backup restored"),
                 "restore-all": ("shield", T.WARNING, "All changes restored"),
                 "action": ("tools", T.INFO, "Maintenance action"),
                 "restrict-bg": ("apps", T.WARNING, "Background restricted"),
                 "restore-bg": ("apps", T.INFO, "Background restored"),
                 "record": ("pulse", T.ACCENT, "Performance session")}
        shape, tone, title = icons.get(action, ("report", T.MUTED, action.title() or "Activity"))
        title = f"{title}: {target}" if target else title
        detail = "completed" if ok else "failed — see the error log"
        return shape, tone, title, detail, when

    # ------------------------------------------------------------- health
    def _evaluate_health(self) -> None:
        """Render core.health.evaluate() - all scoring lives there, Qt-free."""
        h = H.evaluate(self.sample, self.connected)
        self.ring.set_score(h.score)
        for check in h.checks:
            row = self.check_rows.get(check.key)
            if row is not None:
                row.set_value(check.text, STATE_TONES[check.state])
        self.health_pill.set_tone(h.verdict)
        self.health_pill.set_text(h.verdict_text)
        self.health_footer.setText(h.footer)
