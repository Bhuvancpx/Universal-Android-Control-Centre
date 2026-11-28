"""Main window: grouped sidebar, device selector and the wiring between pages and ADB.

No ADB call runs on the GUI thread. Every device-bound operation is pinned to the serial shown in
the selector, and a device switch resets all per-device views and history.
"""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QProgressBar,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core import APP_NAME
from core import diagnostic_history as dh
from core import report_storage
from core.adb import AdbError, ConnectionState, locate_adb
from core.apps import AppManager
from core.diagnostics import FindingCategory
from core.diagnostics_controller import DiagnosticsController, DiagnosticsOutcome, RunState
from core.diagnostics_engine import DeviceSnapshot, analyze, health_for
from core.engine import Engine
from core.intelligence import DeviceIntelligence
from core.parsers import LIVE, STATIC, parse_live, parse_static
from core.probes import run_probes
from core.recorder import Recorder
from core.report import build_report, generate_reports
from ui.monitor_thread import Monitor
from ui.nav import Sidebar
from ui.pages.about_page import AboutPage
from ui.pages.apps_page import AppsPage
from ui.pages.category_page import CategoryPage
from ui.pages.connectivity_page import ConnectivityPage
from ui.pages.console_page import ConsolePage
from ui.pages.dashboard import DashboardPage
from ui.pages.device_info import DeviceInfoPage
from ui.pages.diagnostics_page import DiagnosticsPage
from ui.pages.history_page import HistoryPage
from ui.pages.intelligence_page import IntelligencePage
from ui.pages.monitor_page import MonitorPage
from ui.pages.optimize_page import OptimizePage
from ui.pages.reports_page import ReportsPage
from ui.pages.settings_page import SettingsPage
from ui.pages.system_settings_page import SystemSettingsPage
from ui.widgets import Badge, button, run_async

log = logging.getLogger("rac.ui")

PAGE_TITLES = {
    "dashboard": "Dashboard",
    "diagnostics": "Diagnostic intelligence",
    "intelligence": "Device intelligence",
    "hardware": "Hardware",
    "battery": "Battery",
    "memory": "Memory",
    "storage": "Storage",
    "thermal": "Thermal",
    "network": "Network",
    "bluetooth": "Bluetooth",
    "audio": "Audio",
    "apps": "App manager",
    "system_settings": "System settings",
    "console": "ADB tools",
    "monitor": "Live monitor",
    "optimize": "Optimization center",
    "history": "Diagnostic history",
    "reports": "Reports",
    "settings": "Settings",
    "about": "About",
}


class MainWindow(QMainWindow):
    """Diagnostic control center for the selected Android device.

    State attributes kept for the UI tests: `rec`, `hist`, `last`, `before`, `_info_serial`.
    """
    _diag_progress = Signal(int, str)

    def __init__(self, adb, store):
        super().__init__()
        self.adb = adb
        self.store = store
        self.engine = Engine(adb, store)
        self.apps_mgr = AppManager(adb, self.engine)
        self.diag_controller = DiagnosticsController(adb, self.engine, self.apps_mgr)

        self.rec = Recorder()
        self.hist: list = []
        self.last: dict = {}
        self.before: dict | None = None
        self._info_serial: str | None = None

        self.info = None
        self.parsed_static: dict | None = None
        self.diag_result = None
        self.diag_snapshot = None
        self.diag_adapter = None
        self.diag_health = None
        self.intelligence = None
        self._monitor: Monitor | None = None
        self._interval = 2.0
        self._refreshing = False
        self._diag_running = False
        self._report_busy = False
        self._report_token = 0        # invalidates late report results (newer request or close)

        self.setWindowTitle(APP_NAME)
        self.resize(1400, 900)
        self.setMinimumSize(960, 620)      # pages reflow instead of forcing a horizontal scroll
        self._build()
        self._wire()
        self.show_page("dashboard")

    # --------------------------------------------------------------- layout
    def _build(self):
        self.sidebar = Sidebar()
        self.nav = self.sidebar.list

        self.dashboard = DashboardPage()
        self.diag_page = DiagnosticsPage()
        self.intelligence_page = IntelligencePage()
        self.device_page = DeviceInfoPage()
        self.battery_page = CategoryPage(
            "Battery", {FindingCategory.BA},
            "Charge level, temperature, current and charging context, from dumpsys battery.")
        self.memory_page = CategoryPage(
            "Memory", {FindingCategory.ME},
            "RAM use, memory pressure (PSI) and zRAM/swap, including cross-checks between them.")
        self.storage_page = CategoryPage(
            "Storage", {FindingCategory.STORAGE},
            "Data partition capacity, free space and the storage/apps cross-check.")
        self.thermal_page = CategoryPage(
            "Thermal", {FindingCategory.TH},
            "Thermal service status and thermal zone temperatures. Vendor zone names are kept as-is.")
        self.network_page = CategoryPage(
            "Network", {FindingCategory.NW, FindingCategory.WI},
            "Wi-Fi link quality, DNS configuration and phone-side reachability.")
        self.bluetooth_page = CategoryPage(
            "Bluetooth", {FindingCategory.BT},
            "Whether the Bluetooth stack answers the shell user; no codec state is fabricated.")
        self.audio_page = CategoryPage(
            "Audio", {FindingCategory.AU},
            "Audio HAL reachability and media volume. Sound quality cannot be measured over ADB.")
        self.monitor_page = MonitorPage()
        self.opt_page = OptimizePage(self.engine)
        self.apps_page = AppsPage(self.apps_mgr)
        self.system_page = SystemSettingsPage()
        self.connect_page = ConnectivityPage(self.adb)
        self.console_page = ConsolePage(self.adb)
        self.history_page = HistoryPage(self.store)
        self.report_page = ReportsPage(self.store)
        self.settings_page = SettingsPage(self.adb, self.store)
        self.about_page = AboutPage(self.adb, self.store)

        self.pages: dict[str, QWidget] = {
            "dashboard": self.dashboard,
            "diagnostics": self.diag_page,
            "intelligence": self.intelligence_page,
            "hardware": self.device_page,
            "battery": self.battery_page,
            "memory": self.memory_page,
            "storage": self.storage_page,
            "thermal": self.thermal_page,
            "network": self.network_page,
            "bluetooth": self.bluetooth_page,
            "audio": self.audio_page,
            "apps": self.apps_page,
            "system_settings": self.system_page,
            "console": self.console_page,
            "monitor": self.monitor_page,
            "optimize": self.opt_page,
            "history": self.history_page,
            "reports": self.report_page,
            "settings": self.settings_page,
            "about": self.about_page,
        }
        self.category_pages = [self.battery_page, self.memory_page, self.storage_page,
                               self.thermal_page, self.network_page, self.bluetooth_page,
                               self.audio_page]
        self.stack = QStackedWidget()
        for key, page in self.pages.items():
            self.stack.addWidget(page)

        # top bar
        topbar = QFrame()
        topbar.setObjectName("topbar")
        top = QHBoxLayout(topbar)
        top.setContentsMargins(20, 10, 20, 10)
        top.setSpacing(10)
        self.page_title = QLabel("Dashboard")
        self.page_title.setObjectName("pageTitle")
        self.device_combo = QComboBox()
        self.device_combo.setMinimumWidth(240)
        self.device_combo.setMaximumWidth(380)
        self.device_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.device_combo.setToolTip("Active device. Every command is pinned to this serial.")
        self.rescan_btn = button("Scan devices", self.rescan_devices, "ghost")
        self.busy = QProgressBar()
        self.busy.setRange(0, 0)
        self.busy.setFixedWidth(110)
        self.busy.setTextVisible(False)
        self.busy.hide()
        self.conn_badge = Badge("no device", "warn")
        top.addWidget(self.page_title)
        top.addSpacing(6)
        top.addWidget(self.device_combo)
        top.addWidget(self.rescan_btn)
        top.addWidget(self.busy)
        top.addStretch(1)
        top.addWidget(self.conn_badge)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)
        right_layout.addWidget(topbar)
        right_layout.addWidget(self.stack, 1)

        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self.sidebar)
        root.addWidget(right, 1)
        self.setCentralWidget(central)
        bar = self.statusBar()
        bar.setSizeGripEnabled(False)
        bar.setStyleSheet(
            "QStatusBar{background:#12151D;color:#8A93A6;border-top:1px solid #1B202B;}"
            "QStatusBar QLabel{background:transparent;color:#8A93A6;}"
        )
        bar.showMessage("Ready. Connect a device or press Scan devices.")
        self.dashboard.set_adb_status(bool(self.adb.path),
                                      "ADB ready" if self.adb.path else "ADB missing")

    def _wire(self):
        self.sidebar.page_selected.connect(self.show_page)
        self.device_combo.activated.connect(self._device_selected)
        self.dashboard.refresh_requested.connect(self.refresh_all)
        self.dashboard.diagnostics_requested.connect(self.run_diagnostics)
        self.dashboard.monitor_toggle_requested.connect(self.set_monitoring)
        self.dashboard.report_requested.connect(lambda: self.request_report("all"))
        self.dashboard.navigate_requested.connect(self.show_page)
        self.diag_page.run_requested.connect(self.run_diagnostics)
        self.diag_page.cancel_requested.connect(self.cancel_diagnostics)
        self._diag_progress.connect(self.diag_page.set_progress)
        self.intelligence_page.refresh_requested.connect(self.refresh_intelligence)
        self.diag_page.report_requested.connect(lambda: self.request_report("all"))
        for page in self.category_pages:
            page.refresh_requested.connect(self.run_diagnostics)
        self.monitor_page.pause_toggled.connect(lambda paused: self.set_monitoring(not paused))
        self.monitor_page.record_toggled.connect(self.toggle_recording)
        self.monitor_page.export_requested.connect(self.export_recording)
        self.monitor_page.interval_changed.connect(self.set_interval)
        self.opt_page.status.connect(self.set_status)
        self.opt_page.changed.connect(self._load_tweaks)
        self.apps_page.status.connect(self.set_status)
        self.connect_page.status.connect(self.set_status)
        self.console_page.status.connect(self.set_status)
        self.history_page.diagnostics_requested.connect(self.run_diagnostics)
        self.report_page.generate_requested.connect(self.request_report)
        self.report_page.status.connect(self.set_status)
        self.system_page.refresh_requested.connect(self._load_tweaks)
        self.system_page.navigate_requested.connect(self.show_page)
        self.settings_page.status.connect(self.set_status)
        self.settings_page.adb_changed.connect(self._adb_changed)
        self.settings_page.connection_changed.connect(self.rescan_devices)
        self.settings_page.report_dir_changed.connect(self._report_dir_changed)

    # ------------------------------------------------------------- lifecycle
    def showEvent(self, event):
        super().showEvent(event)
        self.start_monitoring()
        self.rescan_devices()

    def closeEvent(self, event):
        self.rec.stop()
        self._report_token += 1          # a late report result must not touch a closed window
        self._report_busy = False
        self.history_page.shutdown()
        self.diag_controller.cancel_active("Window closed")
        if self._monitor is not None:
            try:
                self._monitor.stop()
                self._monitor.wait(3000)
            except Exception:
                log.exception("could not stop the monitor thread")
            self._monitor = None
        super().closeEvent(event)

    # ---------------------------------------------------------------- pages
    def show_page(self, key: str):
        page = self.pages.get(key)
        if page is None:
            return
        self.sidebar.select(key)
        self.stack.setCurrentWidget(page)
        self.page_title.setText(PAGE_TITLES.get(key, key.title()))
        hook = getattr(page, "on_shown", None)
        if callable(hook):
            hook()

    def _switch_page(self, index: int):        # kept for compatibility with older callers
        keys = list(self.pages)
        if 0 <= index < len(keys):
            self.show_page(keys[index])

    # ------------------------------------------------------------ monitoring
    def start_monitoring(self):
        if self._monitor is not None:
            return
        self._monitor = Monitor(self.adb, interval=self._interval)
        self._monitor.sample.connect(self.on_sample)
        self._monitor.static.connect(self.on_static)
        self._monitor.status.connect(self.set_status)
        self._monitor.devices_changed.connect(self.on_devices)
        self._monitor.start()
        self.dashboard.set_monitoring(True)
        self.monitor_page.set_paused(False)

    def set_monitoring(self, active: bool):
        if self._monitor is None:
            if active:
                self.start_monitoring()
            return
        if active:
            self._monitor.resume()
        else:
            self._monitor.pause()
        self.dashboard.set_monitoring(active)
        self.monitor_page.set_paused(not active)
        self.set_status("info", "Monitoring active." if active else "Monitoring paused.")

    def set_interval(self, seconds: float):
        self._interval = max(0.5, min(60.0, float(seconds)))
        if self._monitor is not None:
            self._monitor.set_interval(self._interval)

    # -------------------------------------------------------------- devices
    def rescan_devices(self):
        scan_fn = getattr(self.adb, "begin_device_scan", None)
        scan_epoch = scan_fn() if scan_fn else None

        def job():
            if not self.adb.path:
                self.adb.path = locate_adb(self.adb.user_path)
            if not self.adb.path:
                raise AdbError("adb.exe was not found. Set the path in Settings.")
            return scan_epoch, self.adb.devices()

        self.set_status("info", "Scanning for Android devices...")
        run_async(job, self._devices_loaded)

    def _devices_loaded(self, res, err):
        if err is not None:
            self.set_status("err", f"Could not list devices: {err}")
            self.conn_badge.set_tone("bad", "adb error")
            self.dashboard.set_connection("bad", "ADB error")
            self.dashboard.set_adb_status(bool(self.adb.path),
                                          "ADB error" if self.adb.path else "ADB missing")
            return
        self.dashboard.set_adb_status(True, "ADB ready")
        if isinstance(res, tuple) and len(res) == 2:
            scan_epoch, devs = res
        else:
            scan_epoch, devs = None, res
        is_stale = getattr(self.adb, "is_scan_stale", None)
        if is_stale and is_stale(scan_epoch):
            return
        devs = devs or []
        self.on_devices(devs, scan_epoch=scan_epoch)
        ready = [d for d in devs if d.is_ready]
        if len(ready) > 1 and not getattr(self.adb, "requested_serial", None) and not self.adb.serial:
            self.set_status("warn", "Several devices are connected: pick the target in the device list.")
        if ready and self.adb.serial and (self._info_serial != self.adb.serial or self.info is None):
            self.refresh_all()

    def _sync_connection_ui(self, devs=None):
        """Update connection badges and console target from the authoritative Adb state."""
        state = getattr(self.adb, "connection_state", ConnectionState.NO_DEVICE)
        serial = getattr(self.adb, "serial", None)
        req = getattr(self.adb, "requested_serial", None)
        pending = getattr(self.adb, "pending_serial", None)

        if state == ConnectionState.SWITCH_PENDING:
            self.conn_badge.set_tone("warn", "switch pending")
            self.dashboard.set_connection("warn", f"Switch pending -> {pending}")
        elif state == ConnectionState.OPERATION_ACTIVE:
            self.conn_badge.set_tone("info", "busy")
            self.dashboard.set_connection("info", f"Busy ({serial})" if serial else "Busy")
        elif state == ConnectionState.DEVICE_READY:
            self.conn_badge.set_tone("ok", "connected")
            self.dashboard.set_connection("ok", "Connected")
        elif state == ConnectionState.DEVICE_UNAUTHORIZED:
            self.conn_badge.set_tone("warn", "unauthorized")
            self.dashboard.set_connection("warn", "Unauthorized")
            self.set_status("warn", "Device state: unauthorized. Accept the debugging prompt or reconnect.")
        elif state == ConnectionState.DEVICE_OFFLINE:
            self.conn_badge.set_tone("warn", "offline")
            self.dashboard.set_connection("warn", "Offline")
            self.set_status("warn", "Device state: offline. Reconnect the cable or toggle USB debugging.")
        elif state == ConnectionState.DEVICE_DETECTED:
            if getattr(self.adb, "is_target_unavailable", False) and req:
                self.conn_badge.set_tone("warn", "unavailable")
                self.dashboard.set_connection("warn", f"Unavailable ({req})")
            else:
                self.conn_badge.set_tone("warn", "select device")
                self.dashboard.set_connection("warn", "Select device")
        else:
            self.conn_badge.set_tone("warn", "no device")
            self.dashboard.set_connection("warn", "Disconnected")

        self.console_page.set_target(serial)

    def on_devices(self, devs, scan_epoch: int | None = None):
        """Refresh the device selector. Signal-safe: called on the GUI thread."""
        devs = list(devs or [])
        is_stale = getattr(self.adb, "is_scan_stale", None)
        if is_stale and is_stale(scan_epoch):
            return
        reconcile = getattr(self.adb, "reconcile_devices", None)
        if reconcile:
            reconcile(devs, scan_epoch=scan_epoch)

        ready = [d for d in devs if d.is_ready]
        current = getattr(self.adb, "requested_serial", None) or getattr(self.adb, "serial", None)
        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        if not current and len(ready) > 1:
            self.device_combo.addItem("Select a device...", None)
        for d in devs:
            label_text = d.display_name + ("" if d.is_ready else f" [{d.state}]")
            self.device_combo.addItem(label_text, d.serial)
        if current:
            idx = self.device_combo.findData(current)
            if idx < 0:
                self.device_combo.addItem(f"[Disconnected] {current}", current)
                idx = self.device_combo.findData(current)
            if idx >= 0:
                self.device_combo.setCurrentIndex(idx)
        elif len(ready) > 1:
            self.device_combo.setCurrentIndex(0)
        self.device_combo.blockSignals(False)

        # Disconnect handling is presence-based. An operation pins adb.serial, so a lingering
        # serial is never treated as proof that the phone is still attached; an empty discovery
        # list means the pinned target is gone.
        present = {d.serial for d in devs if d.is_ready}
        active_run = self.diag_controller.active_run
        if active_run is not None and active_run.serial not in present:
            self.diag_controller.notify_disconnect(active_run.serial)
        if self._info_serial and self._info_serial not in present:
            self._reset_device_views()
            self._info_serial = None

        self._sync_connection_ui(devs)

    def _apply_active_device_change(self, serial: str | None):
        self._reset_device_views()
        self.console_page.set_target(serial)
        self.history_page.set_serial(serial)
        self._sync_connection_ui()
        if serial:
            self.refresh_all()

    def _check_pending_switch_completed(self, op_serial: str | None) -> bool:
        current = getattr(self.adb, "serial", None)
        if current != op_serial:
            self._apply_active_device_change(current)
            if current:
                self.set_status("info", f"Switched active device to {current}.")
            return True
        return False

    def _device_selected(self, index: int):
        serial = self.device_combo.itemData(index)
        if not serial:
            return
        if serial == getattr(self.adb, "serial", None) and not getattr(self.adb, "is_switch_pending", False):
            return
        self.diag_controller.notify_target_change(serial)
        if not self.adb.set_serial(serial):
            self._sync_connection_ui()
            self.set_status("warn", f"Device switch to {serial} pending until the running operation finishes.")
            return
        self._apply_active_device_change(serial)

    def _reset_device_views(self):
        self.parsed_static = None
        self.info = None
        self.diag_result = None
        self.diag_snapshot = None
        self.diag_health = None
        self.intelligence = None
        self.diag_page.reset()
        self.intelligence_page.reset()
        self.dashboard.update_intelligence(None)
        self.device_page.set_intelligence(None)
        self.opt_page.set_intelligence(None)
        self.history_page.set_intelligence(None)
        self.report_page.set_intelligence(None)
        for page in self.category_pages:
            page.reset()
        self.system_page.set_values({}, 0)
        self.dashboard.update_diagnostics(None, None)
        self.dashboard.update_device(None)
        self.history_page.set_serial(getattr(self.adb, "serial", None))

    def _adb_changed(self, path: str):
        self.set_status("ok", "ADB path updated. Rescanning devices...")
        self.rescan_devices()
    # ----------------------------------------------------------------- data
    def refresh_all(self):
        if self._refreshing:
            return
        if not getattr(self.adb, "serial", None):
            self.set_status("warn", "No Android device selected.")
            self.rescan_devices()
            return
        self._refreshing = True
        self.busy.show()
        self.set_status("info", "Reading device information...")
        run_async(self._collect_static_live, self._refresh_done)

    def _collect_static_live(self):
        sess = self.adb.begin_operation()
        try:
            static = sess.sh(STATIC, timeout=45, check=False)
            live = sess.sh(LIVE, timeout=30, check=False, quiet=True)
            parsed = parse_static(static.out, serial=sess.serial)
            sample, _prev = parse_live(live.out, None)
            return parsed, sample, sess.serial, sess.epoch
        finally:
            self.adb.end_operation(sess)

    def _refresh_done(self, res, err):
        self._refreshing = False
        self.busy.hide()
        if err is not None:
            self._sync_connection_ui()
            self.set_status("err", f"Device read failed: {err}")
            return
        parsed, sample, op_serial, op_epoch = res
        if self._check_pending_switch_completed(op_serial):
            return
        if op_serial != getattr(self.adb, "serial", None) or op_epoch != getattr(self.adb, "selection_epoch", op_epoch):
            return
        self._sync_connection_ui()
        self.on_static(parsed)
        self.on_sample(sample)
        self.set_status("ok", "Device information refreshed.")

    def on_static(self, parsed: dict) -> None:
        """Store static data for the current device and reset stale per-device state."""
        info = (parsed or {}).get("device_info")
        info_serial = getattr(info, "serial", None)
        if getattr(self.adb, "is_switch_pending", False):
            return
        req = getattr(self.adb, "requested_serial", None)
        if info_serial and req and info_serial != req:
            return
        self.parsed_static = parsed or None
        previous_serial = self._info_serial
        self.info = info
        self.hist.clear()
        self.last = {}
        self.before = None
        self.rec.stop()
        self._info_serial = info_serial
        self.monitor_page.clear_history()
        if info is None:
            return
        if previous_serial and previous_serial != self._info_serial:
            self._reset_device_views()
        adapter = (parsed or {}).get("adapter")
        badge = ""
        if adapter is not None:
            try:
                badge = adapter.get_display_badge()
            except Exception:
                badge = getattr(adapter, "manufacturer_name", "") or ""
        self.dashboard.update_device(info, badge, parsed)
        self.device_page.update(info, parsed, adapter)
        self.opt_page.set_sdk(getattr(info, "sdk_version", 0) or 0)
        self.console_page.set_target(getattr(self.adb, "serial", None))
        self.history_page.set_serial(getattr(info, "serial", None))
        self.setWindowTitle(f"{info.display_title} · {APP_NAME}")
        self._load_tweaks()

    def on_sample(self, sample: dict) -> None:
        """Append a live diagnostic sample to history and the recorder."""
        if not sample:
            return
        if not getattr(self.adb, "serial", None) or getattr(self.adb, "is_switch_pending", False):
            return
        if self._info_serial and self._info_serial != self.adb.serial:
            return
        self.hist.append(sample)
        self.last = sample
        if len(self.hist) > 3600:
            del self.hist[:600]
        if self.rec.active:
            self.rec.add(sample)
        self.dashboard.update_live(sample)
        self.monitor_page.update_live(sample)

    def _load_tweaks(self):
        serial = getattr(self.adb, "serial", None)
        if not serial:
            return
        epoch = getattr(self.adb, "selection_epoch", 0)
        run_async(lambda: (serial, epoch, self.engine.read_all()), self._tweaks_loaded)

    def _tweaks_loaded(self, res, err):
        if err is not None or not res:
            return
        op_serial, op_epoch, values = res
        if op_serial != getattr(self.adb, "serial", None) or op_epoch != getattr(self.adb, "selection_epoch", op_epoch):
            return
        if not values:
            return
        self.opt_page.set_current(values)
        self.system_page.set_values(values, getattr(self.info, "sdk_version", 0) or 0)
        self.device_page.set_settings(values, getattr(self.info, "sdk_version", 0) or 0)

    # ------------------------------------------------------------ recording
    def toggle_recording(self, active: bool):
        if active:
            label_text = getattr(self.info, "codename", "") or "session"
            self.rec.start(label_text)
            self.monitor_page.set_recording(True, "Recording samples. Export writes a CSV into the configured report folder.")
            self.set_status("info", "Recording started.")
        else:
            self.rec.stop()
            self.monitor_page.set_recording(
                False, f"Recording stopped: {len(self.rec.samples)} samples over {self.rec.elapsed():.0f} s.")
            self.set_status("ok", "Recording stopped.")

    def export_recording(self):
        if not self.rec.samples:
            self.set_status("warn", "No recording to export. Start recording in Live monitor first.")
            return
        try:
            folder, fallback, note = report_storage.resolve_for_write(self.store)
            target = report_storage.unique_path(folder, self.rec.default_path(folder).name)
            path = self.rec.to_csv(target)
            self.report_page.refresh_list()
            if fallback:
                self.set_status("warn", f"Recording exported to {path} - {note}")
            else:
                self.set_status("ok", f"Recording exported to {path}")
        except Exception as ex:
            log.exception("CSV export failed")
            self.set_status("err", f"Could not export the recording: {ex}")

    # ----------------------------------------------------------- diagnostics
    def run_diagnostics(self):
        if self._diag_running or self.diag_controller.is_running:
            self.set_status("info", "Diagnostics are already running.")
            return
        if not getattr(self.adb, "serial", None):
            self.set_status("warn", "Select a connected device first.")
            return
        if getattr(self.adb, "is_switch_pending", False):
            # Starting now would pin the old phone and be cancelled at the first checkpoint.
            pending = getattr(self.adb, "pending_serial", None) or "no device"
            self.set_status("warn", f"A device switch to {pending} is pending. Wait for the "
                                    "running operation to finish, then run diagnostics.")
            return
        self._diag_running = True
        self.busy.show()
        self.diag_page.set_running(True)
        self.set_status("info", "Running diagnostics (properties, live sample, capability probes)...")
        run_async(self._collect_diagnostics, self._diag_done)

    def cancel_diagnostics(self):
        if self.diag_controller.cancel_active("Cancelled by user"):
            self.set_status("warn", "Cancelling diagnostics...")

    def _collect_diagnostics(self):
        return self.diag_controller.run(
            progress_cb=lambda prog: self._diag_progress.emit(prog.percent, prog.message)
        )

    def _diag_done(self, res, err):
        self._diag_running = False
        self.busy.hide()
        self.diag_page.set_running(False)
        if err is not None:
            self._sync_connection_ui()
            self.diag_page.set_error(f"Diagnostics failed: {err}")
            self.set_status("err", f"Diagnostics failed: {err}")
            return
        outcome: DiagnosticsOutcome = res
        if outcome.state == RunState.CANCELLED:
            self._check_pending_switch_completed(outcome.serial)
            self._sync_connection_ui()
            self.diag_page.set_cancelled(outcome.reason)
            self.set_status("warn", f"Diagnostics cancelled: {outcome.reason}")
            return
        if outcome.state == RunState.FAILED:
            self._check_pending_switch_completed(outcome.serial)
            self._sync_connection_ui()
            self.diag_page.set_error(f"Diagnostics failed: {outcome.reason}")
            self.set_status("err", f"Diagnostics failed: {outcome.reason}")
            return
        if self._check_pending_switch_completed(outcome.serial):
            return
        if not self.diag_controller.is_outcome_current(outcome):
            self._sync_connection_ui()
            return
        result, snap, adapter = outcome.result, outcome.snapshot, outcome.adapter
        self._sync_connection_ui()
        self.diag_result, self.diag_snapshot, self.diag_adapter = result, snap, adapter
        health = health_for(result)
        self.diag_health = health
        self.diag_page.set_result(result, health)
        self.dashboard.update_diagnostics(result, health)
        for page in self.category_pages:
            page.set_result(result, health)
        if snap.info is not None:
            self.info = snap.info
            self.device_page.update(snap.info, snap.parsed, adapter, snap.probes)
            self._info_serial = getattr(snap.info, "serial", None)
        if snap.settings:
            self.opt_page.set_current(snap.settings)
            self.system_page.set_values(snap.settings, getattr(snap.info, "sdk_version", 0) or 0)

        serial = getattr(snap.info, "serial", "") or getattr(self.adb, "serial", "") or ""
        # Every engine runs over data that already exists: no additional ADB call is made.
        published = self._publish_intelligence(result, snap, adapter, serial=serial)
        correlations = (published.reasoning.correlations.to_dict()
                        if published.reasoning is not None else None)
        try:
            dh.save_session(Path(self.store.dir), result, health, serial=serial,
                            correlations=correlations)
            self.history_page.set_serial(serial)
            self.history_page.reload()
        except Exception:
            log.exception("could not save the diagnostic session")
            self.set_status("warn", "Diagnostics finished, but the session could not be saved to history.")
        # Publish again so the historical comparison includes the session just saved.
        self._publish_intelligence(result, snap, adapter, serial=serial)

        total = sum(len(v) for v in result.findings.values())
        coverage = f"{health.coverage}% coverage" if health.coverage is not None else "coverage n/a"
        self.set_status("ok", f"Diagnostics finished: {total} findings "
                              f"({len(result.recommendations)} recommendations, {coverage}).")

    # -------------------------------------------------- device intelligence
    def _history_sessions(self, serial: str) -> list:
        """Saved sessions for this device, newest first. Unreadable history never blocks the UI."""
        try:
            return dh.list_sessions(Path(self.store.dir), serial or None, limit=6)
        except Exception:
            log.exception("could not read diagnostic history for the intelligence pass")
            return []

    def _publish_intelligence(self, result, snap, adapter=None, serial: str = "") -> DeviceIntelligence:
        """Build the aggregate intelligence once and hand the same object to every page."""
        serial = serial or getattr(getattr(snap, "info", None), "serial", "") \
            or getattr(self.adb, "serial", "") or ""
        intelligence = DeviceIntelligence.build(
            result=result, snap=snap, adapter=adapter,
            history=self._history_sessions(serial),
            settings=getattr(snap, "settings", None),
            sdk=getattr(getattr(snap, "info", None), "sdk_version", 0) or 0)
        self.intelligence = intelligence
        self.intelligence_page.set_intelligence(intelligence)
        self.diag_page.set_intelligence(intelligence)
        self.dashboard.update_intelligence(intelligence)
        self.device_page.set_intelligence(intelligence)
        self.opt_page.set_intelligence(intelligence.optimization)
        self.history_page.set_intelligence(intelligence)
        self.report_page.set_intelligence(intelligence)
        return intelligence

    def refresh_intelligence(self):
        """Re-analyse the last diagnostic result. Reads nothing from the device."""
        if self.diag_result is None:
            self.intelligence_page.reset()
            self.set_status("warn", "Run diagnostics before analysing correlations: this page "
                                     "only uses results that already exist.")
            return
        intelligence = self._publish_intelligence(self.diag_result, self.diag_snapshot,
                                                  self.diag_adapter)
        report = intelligence.reasoning.correlations if intelligence.reasoning else None
        total = len(report.correlations) if report is not None else 0
        insights = intelligence.insight_count
        recommendations = intelligence.recommendation_count
        self.set_status("info" if total else "ok",
                        f"Device intelligence: {total} correlation"
                        f"{'s' if total != 1 else ''}, {insights} insight"
                        f"{'s' if insights != 1 else ''} and {recommendations} recommendation"
                        f"{'s' if recommendations != 1 else ''} from the last diagnostic session "
                        "(no new device reads).")

    # -------------------------------------------------------------- reports
    def generate_report(self, fmt: str = "all"):
        """Generate a report immediately, on the calling thread.

        Kept as the programmatic/script entry point (and for callers that already hold the
        data). Every user-facing path uses :meth:`request_report`, which runs the same work in
        the thread pool so the GUI never blocks while a report is rendered and written.
        """
        if not self._report_preflight(fmt):
            return
        self._report_busy = True
        self._report_token += 1
        try:
            result = self._write_report(self._report_inputs(), self._report_formats(fmt))
        except Exception as ex:
            self._report_busy = False
            log.exception("report generation failed")
            self.report_page.set_failed(str(ex))
            self.set_status("err", f"Could not generate the report: {ex}")
            return
        self._report_busy = False
        self._report_apply(result)

    def request_report(self, fmt: str = "all") -> bool:
        """Generate a report in the background and report the outcome on the GUI thread.

        Returns False when the request was refused (no diagnostics yet, or an export is still
        running), so a duplicate click can never start a second writer.
        """
        if not self._report_preflight(fmt):
            return False
        formats = self._report_formats(fmt)
        inputs = self._report_inputs()
        self._report_busy = True
        self._report_token += 1
        token = self._report_token
        self.report_page.set_busy(True)
        self.busy.show()
        self.set_status("info", f"Generating the {fmt} report in the background...")
        run_async(lambda: self._write_report(inputs, formats),
                  lambda res, err: self._report_done(token, res, err))
        return True

    def _report_preflight(self, fmt: str) -> bool:
        if self.diag_result is None:
            self.set_status("warn", "Run diagnostics before generating a report.")
            return False
        if self._report_busy:
            self.set_status("info", "A report is already being generated. Wait for it to finish.")
            return False
        return True

    @staticmethod
    def _report_formats(fmt: str) -> tuple[str, ...]:
        return ("txt", "json", "html") if fmt == "all" else (fmt,)

    def _report_inputs(self) -> dict:
        """Snapshot everything a report needs, on the GUI thread, before the worker starts.

        The worker must not read live window state (the device selection or the diagnostic
        result could change while it runs), so it receives this immutable copy instead.
        """
        snapshot = self.diag_snapshot
        return {
            "info": (snapshot.info if snapshot is not None else None) or self.info,
            "result": self.diag_result,
            "live": self.last or (snapshot.live if snapshot is not None else {}),
            "serial": self._info_serial,
            "adapter": self.diag_adapter,
            "caps": getattr(self.diag_adapter, "capabilities", ()) or (),
            "intelligence": self.intelligence,
        }

    def _write_report(self, inputs: dict, formats: tuple[str, ...]) -> dict:
        """Worker side: pure data in, file paths out. No widget is touched here."""
        report = build_report(
            inputs["info"], inputs["result"],
            live=inputs["live"],
            history=self.store.read_history(25, serial=inputs["serial"]),
            adapter=inputs["adapter"],
            caps=inputs["caps"],
            intelligence=inputs["intelligence"],
        )
        folder, fallback, note = report_storage.resolve_for_write(self.store)
        paths = generate_reports(folder, report, formats)
        return {"paths": paths, "folder": folder, "fallback": fallback, "note": note}

    def _report_apply(self, result: dict):
        """GUI thread only: publish the written files and the status message."""
        paths, folder = result["paths"], result["folder"]
        self.report_page.set_generated(paths)
        written = ", ".join(p.name for p in paths)
        message = f"Report written ({len(paths)} file(s)) to {folder}: {written}"
        self.set_status("warn" if result["fallback"] else "ok",
                        f"{message}. {result['note']}" if result["note"] else message)

    def _report_done(self, token: int, res, err):
        """GUI thread callback: ignore superseded results, always restore the controls."""
        if token != self._report_token:
            return                      # newer request, or the window is closing
        self._report_busy = False
        self.busy.hide()
        self.report_page.set_busy(False)
        if err is not None:
            log.exception("report generation failed", exc_info=err)
            self.report_page.set_failed(str(err))
            self.set_status("err", f"Could not generate the report: {err}")
            return
        self._report_apply(res)

    # --------------------------------------------------------------- status
    def _report_dir_changed(self, folder: str):
        """Keep the Reports page and its saved-file list in sync with Settings."""
        self.report_page.refresh_list()
        self.set_status("ok", f"Reports are now saved in {folder}")

    def set_status(self, level: str, text: str):
        self.statusBar().showMessage(text, 12000)
        if level == "err":
            self.dashboard.set_warning(text)
        if level in ("warn", "err"):
            log.warning("ui status %s: %s", level, text)
