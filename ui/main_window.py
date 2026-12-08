from __future__ import annotations
import logging, time
from collections import deque
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
                               QScrollArea, QStackedWidget, QVBoxLayout, QWidget, QMenu)
from core import parsers as P
from core.adb import locate_adb
from core.engine import Engine, HOST
from core.recorder import Recorder, cpu_freq_mhz, cpu_freq_pct
from core.tweaks import ACTIONS, TWEAKS
from .components.header import HeaderBar
from .components.sidebar import Sidebar
from .monitor_thread import Monitor
from .pages.dashboard import DashboardPage
from .pages.device import DevicePage
from .pages.diagnostics import DiagnosticsPage
from .pages.battery import BatteryPage
from .pages.storage import StoragePage
from .pages.memory import MemoryPage
from .pages.network import NetworkPage
from .pages.applications import ApplicationsPage
from .pages.tools import ToolsPage
from .pages.settings import SettingsPage
from .pages.reports import ReportsPage
from . import theme
from . import tokens as T
from .tokens import WINDOW_H, WINDOW_W
from .widgets import Spark, fill_table, make_table, run_async

log = logging.getLogger("rac.ui")


def _short(text: str, n: int = 38) -> str:
    """Shorten a monitor message so it fits the sidebar device card."""
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"
METRICS = [("cpu_pct", "CPU load %"), ("ram_used_pct", "RAM used %"), ("ram_avail_mb", "RAM available MB"),
           ("psi_some10", "Memory pressure (PSI some, avg10)"), ("batt_temp", "Battery temp °C"),
           ("zone_max", "Hottest thermal zone °C"), ("cur_ma", "Battery current mA")]

CAPS = [
    ("Read-only diagnostics", "CPU policies, governors, per-core frequency", "Needs sysfs read access (see probe below)"),
    ("Read-only diagnostics", "RAM, zRAM, swap, cached, memory pressure (PSI), top processes", "/proc + dumpsys meminfo"),
    ("Read-only diagnostics", "Battery temp/voltage/current, thermal zones, thermal status", "dumpsys battery/thermalservice, sysfs"),
    ("Read-only diagnostics", "Performance recording during gameplay with CSV export", "Passive: samples the same read-only sources"),
    ("Read-only diagnostics", "Storage usage, GPU renderer string, audio/Bluetooth codec dumps, Wi-Fi, DNS, latency", "dumpsys / df / ping"),
    ("Reversible ADB modification", "Animation scales, App Standby/Adaptive Battery flags, Private DNS", "settings put (verified, original backed up)"),
    ("Reversible ADB modification", "Per-app background restriction (user apps)", "cmd appops RUN_ANY_IN_BACKGROUND"),
    ("One-shot action (not reversible, harmless)", "Trim cached processes, dexopt job, storage TRIM", "am kill-all / cmd package / sm"),
    ("Root-only (not offered)", "Set CPU/GPU governor or frequency limits, I/O scheduler, zRAM size/algorithm, swappiness, LMK minfree", "sysfs/procfs writes denied to shell user"),
    ("Root-only (not offered)", "Force Bluetooth codec or toggle A2DP hardware offload", "Not exposed to the shell user; use Developer options for codecs the headset offers"),
    ("Unsupported / refused by design", "Disable thermal protection, bypass charge limits, overclock, flash, bootloader work", "Unsafe; never implemented"),
    ("Unsupported / refused by design", "FPS boosts or lower ping from settings", "No setting can do this; the app only measures"),
]


# Sidebar destinations. An item is only enabled when a page of that meaning
# exists; the rest stay visible but disabled with an explanatory tooltip rather
# than opening an unrelated page. "PAGES" lists the existing UACC pages by their
# real names so nothing is lost while the designed pages are still to be built.
NAV_GROUPS = (
    ("OVERVIEW", (
        ("dashboard", "Dashboard", "grid", True),
        ("device", "Device Information", "device", True,
         "Read-only device properties from the connected device"),
        ("diagnostics", "Diagnostics", "pulse", True,
         "Read-only diagnostic checks covering ADB, device, battery, storage, memory and system"),
    )),
    ("HARDWARE", (
        ("battery", "Battery", "battery", True,
         "Read-only battery diagnostics: charge level, temperature, voltage, current and thermal status"),
        ("storage", "Storage", "storage", True,
         "Read-only storage diagnostics: internal storage usage, free space and storage warnings"),
        ("memory", "Memory", "memory", True),
        ("network", "Network", "wifi", True),
    )),
    ("MANAGEMENT", (
        ("applications", "Applications", "apps", True,
         "Installed application management: view, launch and safely uninstall user apps"),
        ("tools", "System Tools", "tools", True,
         "Device info shortcuts, ADB status and safe system operations"),
        ("settings", "Settings", "settings", True,
         "Personalization, appearance, sidebar and dashboard layout"),
        ("reports", "Reports & Activity", "report", True,
         "Change history, diagnostic history, exports and activity tracking"),
    )),
    ("PAGES", (
        ("hardware_dash", "Hardware Dashboard", "grid", True),
        ("opt", "Optimize", "tools", True),
        ("perf", "Performance Monitor", "pulse", True),
        ("audio", "Audio & Bluetooth", "wifi", True),
        ("safety", "Safety & Reports", "shield", True),
        ("caps", "Capabilities", "settings", True),
    )),
)

PAGE_TITLES = {
    "diagnostics": ("Diagnostics", "Read-only diagnostic checks covering ADB, device, battery, storage, memory and system"),
    "device": ("Device Information", "Read-only device properties from the connected device"),
    "dashboard": ("Dashboard", "Live device overview and system health"),
    "hardware_dash": ("Hardware dashboard", "Live, read-only CPU, memory, storage and thermal readings"),
    "memory": ("Memory", "Read-only memory diagnostics: RAM usage, memory pressure (PSI), zRAM compression and swap"),
    "opt": ("Performance optimisation", "Reversible changes, verified and auto-rolled back"),
    "perf": ("Performance Monitor", "Read-only session recording with CSV export"),
    "audio": ("Audio & Bluetooth", "Read-only audio and Bluetooth diagnostics"),
    "network": ("Network", "Read-only Wi-Fi, DNS and latency checks"),
    "safety": ("Safety & Reports", "Backups, history and report export"),
    "caps": ("Capabilities", "What this device build exposes to the shell user"),
    "battery": ("Battery", "Read-only battery diagnostics: charge level, temperature, voltage, current and thermal status"),
    "storage": ("Storage", "Read-only storage diagnostics: internal storage usage, free space and storage warnings"),
    "applications": ("Applications", "Installed application management: view, launch and safely uninstall user apps"),
    "tools": ("System Tools", "Device info shortcuts, ADB status and safe system operations"),
    "settings": ("Settings", "Personalization, appearance, sidebar and dashboard layout"),
    "reports": ("Reports & Activity", "Change history, diagnostic history, exports and activity tracking"),
}


class MainWindow(QMainWindow):
    PAGES = ["Dashboard", "Memory & Apps", "Optimize", "Performance Monitor", "Audio & Bluetooth", "Network", "Safety & Reports", "Capabilities"]

    def __init__(self, adb, store):
        super().__init__()
        self.adb, self.store, self.eng = adb, store, Engine(adb, store)
        # Appearance comes from the saved config before any page is built, so
        # widgets are created with the palette, font and accent they will keep.
        self.prefs = theme.apply_prefs(store.cfg)
        self.info, self.last, self.hist = {}, {}, deque(maxlen=1200)
        self.rec, self.before, self.after, self.tw_cur = Recorder(), None, None, {}
        self.model, self.current_key = "", "dashboard"
        self.setWindowTitle("Universal Android Control Centre")
        self.resize(WINDOW_W, WINDOW_H)
        self.setMinimumSize(980, 660)

        root = QWidget(); h = QHBoxLayout(root); h.setContentsMargins(0, 0, 0, 0); h.setSpacing(0)
        self.side = Sidebar(NAV_GROUPS, descriptions={k: v[1] for k, v in PAGE_TITLES.items()})
        self.side.navigate.connect(self.on_nav)
        self.side.adb_clicked.connect(self.pick_adb)

        self.stack = QStackedWidget()
        self.page_index = {}
        self.dash = DashboardPage()
        self.dash.refresh_requested.connect(self.refresh_now)
        self.dash.settings_requested.connect(self.open_settings_menu)
        self.dash.action.connect(self.on_quick_action)
        self._add_page("dashboard", self.dash)
        self.device_page = DevicePage(adb=self.adb)
        self.device_page.refresh_requested.connect(self.refresh_now)
        self._add_page("device", self.device_page)
        self.diag_page = DiagnosticsPage(adb=self.adb, store=self.store)
        self.diag_page.run_requested.connect(self._run_diagnostics)
        self._add_page("diagnostics", self.diag_page)
        self.battery_page = BatteryPage(adb=self.adb)
        self.battery_page.refresh_requested.connect(self.refresh_now)
        self._add_page("battery", self.battery_page)
        self.storage_page = StoragePage(adb=self.adb)
        self.storage_page.refresh_requested.connect(self.refresh_now)
        self._add_page("storage", self.storage_page)
        self.memory_page = MemoryPage(adb=self.adb)
        self.memory_page.refresh_requested.connect(self.refresh_now)
        self._add_page("memory", self.memory_page)
        self.network_page = NetworkPage(adb=self.adb)
        self.network_page.refresh_requested.connect(self.refresh_now)
        self._add_page("network", self.network_page)
        self._add_page("hardware_dash", self.pg_dash())
        self._add_page("opt", self.pg_opt())
        self._add_page("perf", self.pg_perf())
        self._add_page("audio", self.pg_audio())
        self._add_page("safety", self.pg_safe())
        self._add_page("caps", self.pg_caps())
        self.applications_page = ApplicationsPage(adb=self.adb, store=self.store, engine=self.eng)
        self.applications_page.refresh_requested.connect(self.refresh_now)
        self._add_page("applications", self.applications_page)
        self.tools_page = ToolsPage(adb=self.adb, store=self.store)
        self.tools_page.refresh_requested.connect(self.refresh_now)
        self._add_page("tools", self.tools_page)
        self.settings_page = SettingsPage(adb=self.adb, store=self.store)
        self.settings_page.settings_changed.connect(self.apply_preferences)
        self._add_page("settings", self.settings_page)
        self.reports_page = ReportsPage(adb=self.adb, store=self.store, engine=self.eng)
        self.reports_page.refresh_requested.connect(self.refresh_now)
        self._add_page("reports", self.reports_page)

        self.header = HeaderBar()
        self.header.refresh_clicked.connect(self.refresh_now)
        self.header.settings_clicked.connect(self.open_settings_menu)

        content = QWidget()
        cv = QVBoxLayout(content); cv.setContentsMargins(0, 0, 0, 0); cv.setSpacing(0)
        cv.addWidget(self.header)
        cv.addWidget(self.stack, 1)

        h.addWidget(self.side); h.addWidget(content, 1); self.setCentralWidget(root)
        self._apply_page_meta("dashboard")
        self.side.set_active("dashboard")
        self.side.set_device(None, "Searching for a device…")
        self.header.set_connected(False)
        self.dash.update_activity(self.store.read_history(3))
        self.apply_preferences()
        self.mon = Monitor(adb)
        self.mon.sample.connect(self.on_sample); self.mon.static.connect(self.on_static); self.mon.status.connect(self.on_status)
        self.mon.start()

    # ------------------------------------------------------------ helpers
    def _title(self, text, note=""):
        w = QWidget(); l = QVBoxLayout(w); l.setContentsMargins(0, 0, 0, 0)
        t = QLabel(text); t.setObjectName("h1"); l.addWidget(t)
        if note:
            n = QLabel(note); n.setObjectName("note"); n.setWordWrap(True); l.addWidget(n)
        return w

    def _page(self, *widgets):
        w = QWidget(); l = QVBoxLayout(w); l.setContentsMargins(22, 18, 22, 18); l.setSpacing(10)
        for x in widgets:
            l.addWidget(x[0], x[1]) if isinstance(x, tuple) else l.addWidget(x)
        return w

    def _btn(self, text, fn, kind=None):
        b = QPushButton(text); b.clicked.connect(fn)
        if kind: b.setObjectName(kind)
        return b

    def _row(self, *ws):
        w = QWidget(); l = QHBoxLayout(w); l.setContentsMargins(0, 0, 0, 0)
        for x in ws: l.addWidget(x)
        l.addStretch(1)
        return w

    def _card(self, title):
        f = QFrame(); f.setObjectName("card"); l = QVBoxLayout(f)
        t = QLabel(title); t.setObjectName("cardTitle")
        v = QLabel("—"); v.setObjectName("big")
        d = QLabel(""); d.setObjectName("sub"); d.setWordWrap(True)
        bar = QProgressBar(); bar.setTextVisible(False); bar.setFixedHeight(8); bar.setRange(0, 100)
        for x in (t, v, bar, d): l.addWidget(x)
        return f, v, d, bar, l

    def _confirm(self, title, text):
        return QMessageBox.question(self, title, text, QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    def _busy(self, msg=None):
        self.statusBar().showMessage(msg or "", 0)

    def _need_device(self):
        if not self.adb.serial:
            QMessageBox.warning(self, "No device", "Connect the phone and accept USB debugging first.")
            return False
        return True

    def _android_detail(self):
        pr = self.info.get("props", {}) if self.info else {}
        release = pr.get("ro.build.version.release")
        return f"USB · Android {release}" if release else "Connected"

    def pick_adb(self):
        p, _ = QFileDialog.getOpenFileName(self, "Select adb.exe", "", "adb (adb.exe)")
        if p:
            self.adb.user_path = p; self.adb.path = locate_adb(p)
            self.store.cfg["adb_path"] = p; self.store.save_cfg()

    def _add_page(self, key, widget):
        # Each page scrolls on its own, so a wide legacy page cannot force the
        # window past the recovered 1246x778 and the dashboard stays unscrolled.
        # The shell header already shows the page title, so the page's own
        # heading (objectName "h1" from _title) is hidden to avoid a duplicate.
        for heading in widget.findChildren(QLabel, "h1"):
            heading.hide()
            if heading.parentWidget() is not None and heading.parentWidget().layout() is not None:
                heading.parentWidget().layout().setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(widget)
        self.page_index[key] = self.stack.count()
        self.stack.addWidget(scroll)

    def _apply_page_meta(self, key):
        title, subtitle = PAGE_TITLES.get(key, ("UACC", ""))
        self.header.set_title(title, subtitle)

    def on_nav(self, key):
        i = self.page_index.get(key)
        if i is None:
            return
        self.current_key = key
        self.stack.setCurrentIndex(i)
        self._apply_page_meta(key)
        self.side.set_active(key)
        if key == "dashboard":
            self.dash.update_activity(self.store.read_history(3))
        elif key == "device":
            self.device_page.set_device(self.info, self.adb.serial, bool(self.adb.serial),
                                        self.adb.transport)
        elif key == "diagnostics":
            if self.adb.serial:
                self.diag_page._run()
            else:
                self.statusBar().showMessage("Connect the phone to run diagnostics", 5000)
        elif key == "battery":
            self.battery_page.set_connection(bool(self.adb.serial), self.adb.serial)
            if self.adb.serial:
                self.refresh_battery()
            else:
                self.statusBar().showMessage("Connect the phone to view battery info", 5000)
        elif key == "storage":
            self.storage_page.set_connection(bool(self.adb.serial), self.adb.serial)
            if self.adb.serial:
                self.refresh_storage()
            else:
                self.statusBar().showMessage("Connect the phone to view storage info", 5000)
        elif key == "memory":
            self.memory_page.set_connection(bool(self.adb.serial), self.adb.serial)
            if self.adb.serial:
                self.refresh_memory()
            else:
                self.statusBar().showMessage("Connect the phone to view memory info", 5000)
        elif key == "network":
            self.network_page.set_connection(bool(self.adb.serial), self.adb.serial)
            if self.adb.serial:
                self.refresh_network()
            else:
                self.statusBar().showMessage("Connect the phone to view network info", 5000)
        elif key == "applications":
            if self.adb.serial:
                self.applications_page._refresh()
            else:
                self.statusBar().showMessage("Connect the phone to manage applications", 5000)
        elif key == "tools":
            if self.adb.serial:
                self.tools_page.set_device_info(self.info, self.adb.serial, True, self.adb.transport)
            else:
                self.statusBar().showMessage("Connect the phone to use system tools", 5000)
        elif key == "reports":
            self.reports_page._refresh_history()
            self.reports_page._refresh_diagnostic_history()
            self.reports_page._refresh_activity()
        if not self.adb.serial: return
        {"opt": self.refresh_tweaks, "safety": self.refresh_history}.get(key, lambda: None)()

    def _run_diagnostics(self):
        """Run diagnostics from the Safety & Reports page or the diagnostics page."""
        if not self.adb.serial:
            self.statusBar().showMessage("Connect the phone to run diagnostics", 5000)
            return
        self.diag_page._run()

    def apply_preferences(self):
        """Apply every saved preference to the running window.

        Called at startup and whenever the Settings page reports a change, so a
        preference update never needs an application restart.
        """
        prefs = theme.normalize_prefs(self.store.cfg)
        self.prefs = prefs
        theme.apply_palette(prefs["theme"], prefs["accent"], prefs["font_size"])
        self.side.set_rail_width(prefs["sidebar_width"])
        self.side.set_row_spacing(prefs["sidebar_spacing"])
        self.dash.apply_preset(prefs["density"])
        self.dash.apply_visibility(set(prefs["dashboard_hidden"]))
        return prefs

    def refresh_now(self):
        self.mon.nudge()
        self.dash.update_activity(self.store.read_history(3))
        self.statusBar().showMessage("Requested a fresh device sample", 4000)

    def refresh_battery(self):
        """Refresh the battery page from the latest live sample."""
        if not self.adb.serial:
            return
        self.battery_page.set_connection(True, self.adb.serial)
        self.battery_page.set_sample(self.last)
        self.battery_page.refresh_requested.emit()

    def refresh_storage(self):
        """Refresh the storage page from the latest live sample."""
        if not self.adb.serial:
            return
        self.storage_page.set_connection(True, self.adb.serial)
        self.storage_page.set_sample(self.last)
        self.storage_page.refresh_requested.emit()

    def refresh_memory(self):
        """Refresh the memory page from the latest live sample."""
        if not self.adb.serial:
            return
        self.memory_page.set_connection(True, self.adb.serial)
        self.memory_page.set_sample(self.last)
        self.memory_page.refresh_requested.emit()

    def refresh_network(self):
        """Refresh the network page from the latest live sample."""
        if not self.adb.serial:
            return
        self.network_page.set_connection(True, self.adb.serial)
        # Try to populate Wi-Fi data from the last sample if available
        # The network page needs explicit inspection, but we can pre-populate
        # from the monitor's data if it has network info
        self.network_page._inspect()

    def open_settings_menu(self):
        menu = QMenu(self)
        act_adb = menu.addAction("Set adb.exe…")
        act_settings = menu.addAction("Settings & personalization…")
        act_data = menu.addAction("Open data folder")
        act_reports = menu.addAction("Open reports folder")
        anchor = self.header.settings_btn.mapToGlobal(self.header.settings_btn.rect().bottomLeft())
        chosen = menu.exec(anchor)
        if chosen is act_adb:
            self.pick_adb()
        elif chosen is act_settings:
            self.on_nav("settings")
        elif chosen is act_data:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.store.dir)))
        elif chosen is act_reports:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.store.dir / "reports")))

    def on_quick_action(self, key):
        if key == "refresh":
            self.refresh_now()
        elif key == "diagnostics":
            self.on_nav("caps")
            if self.adb.serial:
                self.run_probe()
            else:
                self.statusBar().showMessage("Connect the phone to run the capability probe", 5000)
        elif key == "report":
            self.on_nav("safety")
        elif key == "tools":
            self.on_nav("opt")

    # ------------------------------------------------------------ monitor signals
    def on_status(self, level, text):
        connected = level == "ok"
        self.dash.set_link(connected, text, self.adb.serial if connected else None)
        identity = " · ".join(x for x in (self.model, self.adb.serial) if x) if connected else ""
        self.header.set_connected(connected, identity)
        if connected:
            self.side.set_device(self.model or "Device", self._android_detail())
            self.battery_page.set_connection(True, self.adb.serial)
            self.storage_page.set_connection(True, self.adb.serial)
            self.memory_page.set_connection(True, self.adb.serial)
            self.network_page.set_connection(True, self.adb.serial)
        else:
            self.side.set_device(None, _short(text))
            # A disconnect must not leave the last memory/battery/storage readings on screen.
            self.memory_page.clear()
            self.battery_page.clear()
            self.storage_page.clear()
            self.network_page.clear()

    def on_static(self, info):
        self.info = info; pr = info["props"]
        self.dev_lbl.setText(f"{pr.get('ro.product.model', '?')} ({pr.get('ro.product.device', '?')})  |  Android {pr.get('ro.build.version.release', '?')} "
                             f"(SDK {pr.get('ro.build.version.sdk', '?')})  |  {pr.get('ro.build.display.id', '?')}\n"
                             f"Platform: {pr.get('ro.board.platform') or pr.get('ro.hardware') or '?'}  |  ABI {pr.get('ro.product.cpu.abi', '?')}  |  "
                             f"{info['nproc']} logical cores  |  Bootloader locked: {pr.get('ro.boot.flash.locked') or '?'}\n"
                             f"GPU: {info['gpu']}\nCPU: {'; '.join(info['cpuinfo']) or 'n/a'}")
        self.compat_lbl.setText("✔ Verified target (serenity, Android 15)" if info["compat_ok"] else
                                "⚠ Different device/build than the tested Redmi A5 / Android 15: every change is still verified and auto-rolled back")
        self.compat_lbl.setStyleSheet(f"color:{T.SUCCESS if info['compat_ok'] else T.WARNING}")
        self.model = pr.get('ro.product.model') or ""
        self.dash.update_static(info)
        self.header.set_device_identity(self.model or "Device", self.adb.serial)
        self.side.set_device(self.model or "Device", self._android_detail())
        lmk = [f"{k.replace('ro.lmk.', '')}={v}" for k, v in pr.items() if k.startswith("ro.lmk.") and v]
        self.memory_page.set_notes("Low-memory-killer props: " + (", ".join(lmk) or "none exposed") + "   |   vm: " + (", ".join(info["vm"]) or "not readable"))
        if self.adb.serial:
            self.device_page.set_device(self.info, self.adb.serial, True,
                                        self.adb.transport)

    def on_sample(self, d):
        self.last = d; self.hist.append(d)
        cpu = d["cpu_pct"]
        self.c_cpu[1].setText("n/a" if cpu is None else f"{cpu:.0f}%"); self.c_cpu[3].setValue(int(cpu or 0)); self.sp_cpu.push(cpu)
        pol = d["policies"]
        self.c_cpu[2].setText(("  ".join(f"{p['name']}: {p['cur'] / 1000:.0f} MHz {p['gov'] or ''}" for p in pol if p["cur"]) or "Frequency: not readable without root on this build")
                              + (f"\nCores: " + "  ".join(f"{n[3:]}:{f / 1000:.0f}" for n, f, _ in d["cores"] if f) if any(f for _, f, _ in d["cores"]) else ""))
        used = d["ram_used_pct"] or 0
        self.c_ram[1].setText(f"{used:.0f}%"); self.c_ram[3].setValue(int(used)); self.sp_ram.push(used)
        mb = lambda kb: kb / 1024
        self.c_ram[2].setText(f"{mb(d['ram_total'] - d['ram_avail']):.0f} / {mb(d['ram_total']):.0f} MB used · avail {mb(d['ram_avail']):.0f} MB · cached {mb(d['cached_kb']):.0f} MB\n"
                              f"zRAM {mb(d['zram_used']):.0f}/{mb(d['zram_size']):.0f} MB · swap {mb(d['swap_total'] - d['swap_free']):.0f}/{mb(d['swap_total']):.0f} MB · "
                              f"PSI some/full avg10: {d['psi_some10']}/{d['psi_full10']}")
        if d["disk"]:
            tot, usd, av = d["disk"]; pct = 100 * usd / tot if tot else 0
            self.c_disk[1].setText(f"{pct:.0f}%"); self.c_disk[3].setValue(int(pct))
            self.c_disk[2].setText(f"{usd / 1048576:.1f} GB used · {av / 1048576:.1f} GB free of {tot / 1048576:.1f} GB (/data)")
        t = d["batt_temp"]
        self.c_bat[1].setText("n/a" if t is None else f"{t:.1f} °C"); self.c_bat[1].setStyleSheet(f"color:{T.DANGER if (t or 0) >= 42 else T.WARNING if (t or 0) >= 38 else T.SUCCESS}")
        self.c_bat[3].setValue(d["batt_level"] or 0)
        zs = sorted(d["zones"], key=lambda z: -z[1])[:3]
        self.c_bat[2].setText(f"Battery {d['batt_level']}% · {d['batt_status']}{' (' + '/'.join(d['powered']) + ')' if d['powered'] else ''} · "
                              f"{(d['batt_mv'] or 0) / 1000:.2f} V · {'%.0f mA' % d['cur_ma'] if d['cur_ma'] is not None else 'current not readable'}\n"
                              f"Thermal status: {P.THERMAL_NAMES.get(d['thermal_status'], 'n/a')} · hottest zones: " + (", ".join(f"{n} {v:.0f}°C" for n, v in zs) or "n/a"))
        fill_table(self.pol_table, [(p["name"], p["cpus"], f"{(p['cur'] or 0) / 1000:.0f} MHz", f"{(p['min'] or 0) / 1000:.0f}–{(p['max'] or 0) / 1000:.0f} MHz",
                                     f"{(p['hw_max'] or 0) / 1000:.0f} MHz", p["gov"] or "n/a", p["avail"] or "n/a") for p in pol])
        self.perf_update(d)
        self.dash.update_sample(d)
        if self.current_key == "memory":
            # Keep the visible Memory page live instead of only on navigation.
            self.memory_page.set_sample(d)
        if self.current_key == "battery":
            # Same for Battery: live readings while the page is open.
            self.battery_page.set_sample(d)
        if self.current_key == "storage":
            # And Storage: keep the analyzer live while it is visible.
            self.storage_page.set_sample(d)

    # ------------------------------------------------------------ pages
    def pg_dash(self):
        self.dev_lbl = QLabel("Waiting for device…"); self.dev_lbl.setWordWrap(True); self.dev_lbl.setObjectName("sub")
        self.compat_lbl = QLabel(""); self.compat_lbl.setWordWrap(True)
        self.c_cpu, self.c_ram = self._card("CPU"), self._card("MEMORY")
        self.c_disk, self.c_bat = self._card("STORAGE"), self._card("BATTERY & THERMAL")
        self.sp_cpu, self.sp_ram = Spark("#6ea8ff"), Spark("#4ade80")
        self.c_cpu[4].addWidget(self.sp_cpu); self.c_ram[4].addWidget(self.sp_ram)
        g = QGridLayout(); g.setSpacing(12)
        for i, c in enumerate((self.c_cpu, self.c_ram, self.c_disk, self.c_bat)): g.addWidget(c[0], i // 2, i % 2)
        gw = QWidget(); gw.setLayout(g)
        self.pol_table = make_table(["Policy", "Cores", "Current", "Min–max limit", "HW max", "Governor", "Available governors"])
        self.pol_table.setMaximumHeight(170)
        return self._page(self._title("Hardware dashboard", "Live, read-only. Governors/frequencies are shown for analysis; changing them needs root and is not offered."),
                          self.dev_lbl, self.compat_lbl, (gw, 1), QLabel("CPU frequency policies (clusters)"), self.pol_table)

    def run_action(self, a):
        if self._need_device() and self._confirm(a.title, f"{a.purpose}\n\n{a.note}\n\nRun it?"):
            self._busy(f"{a.title}…")
            run_async(lambda: [(a.title,) + self.eng.run_action(a)], self._after_changes)

    def _after_changes(self, res, err):
        self._busy()
        if err: return QMessageBox.critical(self, "Error", str(err))
        QMessageBox.information(self, "Result", "\n".join(f"{'✔' if ok else '✘'} {n}: {m}" for n, ok, m in res))
        self.refresh_tweaks(); self.refresh_history()
        if self.current_key == "memory": self.refresh_memory()

    # ---- optimize
    def pg_opt(self):
        self.tw_table = make_table(["Tweak", "Category", "Current", "Recommended", "Level", "Purpose / expected impact"])
        self.tw_table.setSelectionMode(self.tw_table.SelectionMode.MultiSelection)
        rows = [(t.title, t.category, "…", " / ".join(r for _, _, r, _ in t.settings), t.level, f"{t.purpose} {t.impact}") for t in TWEAKS]
        fill_table(self.tw_table, rows)
        acts = [self._btn(a.title, lambda _=False, a=a: self.run_action(a)) for a in ACTIONS]
        for a, b in zip(ACTIONS, acts): b.setToolTip(f"{a.purpose}\n{a.note}")
        return self._page(self._title("Performance optimisation", "Every change: confirmation → original backed up → applied → read back and verified → auto-rolled back if it did not stick."),
                          (self.tw_table, 1),
                          self._row(self._btn("One-click safe optimise", self.one_click, "primary"), self._btn("Apply selected", self.apply_sel),
                                    self._btn("Revert selected", self.revert_sel), self._btn("Refresh values", self.refresh_tweaks)),
                          QLabel("One-shot maintenance actions (hover for details)"), self._row(*acts))

    def refresh_tweaks(self):
        if self.adb.serial: run_async(self.eng.read_all, self._tw_done)

    def _tw_done(self, cur, err):
        if err or not cur: return
        self.tw_cur = cur; rows, colors = [], {}
        for i, t in enumerate(TWEAKS):
            vals = [cur.get(f"{ns}/{k}") for ns, k, _, _ in t.settings]
            at = all(v == r for v, (_, _, r, _) in zip(vals, t.settings))
            rows.append((t.title, t.category, " / ".join(str(v) for v in vals), " / ".join(r for _, _, r, _ in t.settings), t.level, f"{t.purpose} {t.impact}"))
            colors[(i, 2)] = T.SUCCESS if at else T.WARNING
        fill_table(self.tw_table, rows, colors)

    def _selected_tweaks(self):
        return [TWEAKS[i.row()] for i in self.tw_table.selectionModel().selectedRows()]

    def _apply(self, tweaks):
        if not self._need_device() or not tweaks: return
        txt = "\n\n".join(f"• {t.title} → {' / '.join(r for _, _, r, _ in t.settings)}\n  {t.purpose} {t.impact}" for t in tweaks)
        if self._confirm("Apply changes", "These reversible changes will be applied. Original values are backed up first.\n\n" + txt):
            self._busy("Applying…")
            run_async(lambda: [(t.title,) + self.eng.apply(t) for t in tweaks], self._after_changes)

    def one_click(self):
        todo = [t for t in TWEAKS if t.one_click and any(self.tw_cur.get(f"{ns}/{k}") != r for ns, k, r, _ in t.settings)]
        if todo: self._apply(todo)
        else: QMessageBox.information(self, "Safe optimise", "Nothing to do: all safe tweaks are already at their recommended values (or press Refresh values).")

    def apply_sel(self): self._apply(self._selected_tweaks())

    def revert_sel(self):
        ts = self._selected_tweaks()
        if ts and self._need_device(): run_async(lambda: [(t.title,) + self.eng.revert(t) for t in ts], self._after_changes)

    # ---- performance monitor (read-only; never changes the phone)
    def _chart(self, title, color, vmax, auto=False):
        f = QFrame(); f.setObjectName("card"); l = QVBoxLayout(f)
        t = QLabel(title); t.setObjectName("cardTitle"); v = QLabel("—"); v.setObjectName("big")
        sp = Spark(color, vmax=vmax, autoscale=auto); d = QLabel(""); d.setObjectName("sub"); d.setWordWrap(True)
        for x in (t, v, sp, d): l.addWidget(x)
        return f, v, sp, d

    def pg_perf(self):
        self.pf = {k: self._chart(*a) for k, a in dict(
            cpu=("CPU LOAD", "#6ea8ff", 100), freq=("CPU FREQUENCY (% of max)", "#a78bfa", 100),
            ram=("RAM USED", "#4ade80", 100), psi=("MEMORY PRESSURE (PSI some avg10)", "#fbbf24", 5, True),
            temp=("BATTERY TEMPERATURE", "#f87171", 50, True)).items()}
        g = QGridLayout(); g.setSpacing(12)
        for i, k in enumerate(("cpu", "freq", "ram", "psi", "temp")): g.addWidget(self.pf[k][0], i // 3, i % 3)
        gw = QWidget(); gw.setLayout(g)
        self.rec_name = QLineEdit(); self.rec_name.setPlaceholderText("Session name (e.g. the game you play)"); self.rec_name.setMinimumWidth(280)
        self.rec_interval = QComboBox(); self.rec_interval.addItems(["Fast (~1-2 s)", "2 s", "5 s", "10 s"]); self.rec_interval.setCurrentIndex(1)
        self.rec_interval.currentIndexChanged.connect(lambda i: setattr(self.mon, "interval", (1.0, 2.0, 5.0, 10.0)[i]))
        self.btn_rec = self._btn("● Start recording", self.rec_start, "primary"); self.btn_stop = self._btn("■ Stop", self.rec_stop)
        self.btn_stop.setEnabled(False)
        self.btn_csv = self._btn("Export CSV…", self.rec_export); self.btn_csv.setEnabled(False)
        self.rec_lbl = QLabel("Not recording"); self.rec_lbl.setObjectName("sub")
        self.rec_out = QPlainTextEdit(); self.rec_out.setReadOnly(True); self.rec_out.setMaximumHeight(210)
        return self._page(self._title("Performance Monitor", "Read-only: nothing is changed on the phone. Start a recording, play your game, then stop to get a summary and a CSV."),
                          (gw, 1), self._row(self.rec_name, QLabel("Sampling:"), self.rec_interval, self.btn_rec, self.btn_stop, self.btn_csv,
                                             self._btn("Open reports folder", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.store.dir / "reports"))))),
                          self.rec_lbl, self.rec_out)

    def perf_update(self, d):
        pf, cpu, fp = self.pf, d["cpu_pct"], cpu_freq_pct(d)
        pf["cpu"][1].setText("n/a" if cpu is None else f"{cpu:.0f}%"); pf["cpu"][2].push(cpu)
        pf["cpu"][3].setText("Total CPU load since the previous sample" if cpu is not None else "/proc/stat not readable")
        pf["freq"][1].setText("n/a" if fp is None else f"{cpu_freq_mhz(d):.0f} MHz"); pf["freq"][2].push(fp)
        pf["freq"][3].setText("  ".join(f"{p['name']}: {p['cur'] / 1000:.0f} MHz ({p['gov'] or '?'})" for p in d["policies"] if p["cur"]) or "Frequency is not readable without root on this build")
        used = d["ram_used_pct"]
        pf["ram"][1].setText("n/a" if used is None else f"{used:.0f}%"); pf["ram"][2].push(used)
        pf["ram"][3].setText(f"{d['ram_avail'] / 1024:.0f} MB available of {d['ram_total'] / 1024:.0f} MB · zRAM {d['zram_used'] / 1024:.0f}/{d['zram_size'] / 1024:.0f} MB")
        pf["psi"][1].setText("n/a" if d["psi_some10"] is None else f"{d['psi_some10']:.2f}"); pf["psi"][2].push(d["psi_some10"])
        pf["psi"][3].setText(f"full avg10: {d['psi_full10']}  (higher = apps are stalling for memory)" if d["psi_some10"] is not None else "Memory pressure (PSI) not readable on this build")
        t = d["batt_temp"]
        pf["temp"][1].setText("n/a" if t is None else f"{t:.1f} °C"); pf["temp"][2].push(t)
        pf["temp"][3].setText(f"Thermal status: {P.THERMAL_NAMES.get(d['thermal_status'], 'n/a')} · hottest zone {d['zone_max'] or 0:.0f} °C · battery {d['batt_level']}% {d['batt_status']}")
        if self.rec.active:
            self.rec.add(d)
            self.rec_lbl.setText(f"● Recording “{self.rec.label or 'unnamed'}”: {len(self.rec.samples)} samples, {self.rec.elapsed():.0f} s")
            self.rec_lbl.setStyleSheet(f"color:{T.DANGER}")

    def rec_start(self):
        if not self._need_device() or self.rec.active: return
        self.rec.start(self.rec_name.text())
        self.btn_rec.setEnabled(False); self.btn_stop.setEnabled(True); self.btn_csv.setEnabled(False); self.rec_name.setEnabled(False)
        self.rec_out.setPlainText("Recording… leave this window open (or minimised) while you play, then press Stop.")

    def _save_session(self):
        path = self.rec.to_csv(self.rec.default_path(self.store.dir / "reports"))
        self.store.add_history("record", self.rec.label or "session", "", f"{len(self.rec.samples)} samples", True, path)
        return path

    def rec_stop(self):
        if not self.rec.active: return
        self.rec.stop()
        self.btn_rec.setEnabled(True); self.btn_stop.setEnabled(False); self.rec_name.setEnabled(True)
        self.rec_lbl.setText("Not recording"); self.rec_lbl.setStyleSheet("")
        if not self.rec.samples:
            self.rec_out.setPlainText("No samples were collected (device disconnected?)."); return
        self.btn_csv.setEnabled(True)
        self.rec_out.setPlainText(self.rec.summary() + f"\n\nCSV saved automatically:\n{self._save_session()}")

    def rec_export(self):
        if not self.rec.samples: return
        p, _ = QFileDialog.getSaveFileName(self, "Export session CSV", str(self.rec.default_path(self.store.dir / "reports")), "CSV (*.csv)")
        if p:
            self.rec.to_csv(p); self.statusBar().showMessage(f"Exported {p}", 6000)

    # ---- audio / bluetooth
    def pg_audio(self):
        self.audio_sum = QLabel("Run diagnostics with the headset connected for Bluetooth details."); self.audio_sum.setWordWrap(True)
        self.audio_out = QPlainTextEdit(); self.audio_out.setReadOnly(True)
        return self._page(self._title("Audio & Bluetooth", "Read-only. Codec choice stays automatic: forcing a codec / HW offload is not possible without root, and SBC+AAC are what the firmware lists."),
                          self._row(self._btn("Run diagnostics", self.run_audio, "primary")), self.audio_sum, (self.audio_out, 1))

    def run_audio(self):
        if not self._need_device(): return
        def done(r, e):
            txt = r.out.replace("@@", "\n=== ") if r else str(e)
            self.audio_out.setPlainText(txt); c = P.codecs_found(txt)
            self.audio_sum.setText("Codec names present in dumps: " + (", ".join(c) if c else "none found (connect headset first)") +
                                   "  (presence in a dump ≠ negotiated codec; Android picks the best one both devices support)")
        run_async(lambda: self.adb.sh(P.AUDIO, timeout=40, check=False), done)

    # ---- network
    def pg_net(self):
        self.ping_host = QLineEdit("8.8.8.8"); self.ping_host.setMaximumWidth(200)
        self.net_sum = QLabel("—"); self.net_sum.setWordWrap(True)
        self.net_out = QPlainTextEdit(); self.net_out.setReadOnly(True)
        return self._page(self._title("Network", "Read-only inspection plus a latency test run from the phone. Settings cannot improve the route to a game server, so none are claimed."),
                          self._row(self._btn("Inspect Wi-Fi / DNS", self.run_net), QLabel("Ping target:"), self.ping_host, self._btn("Run latency test (10 pings)", self.run_ping, "primary")),
                          self.net_sum, (self.net_out, 1))

    def run_net(self):
        if not self._need_device(): return
        def done(r, e):
            if e: return self.net_sum.setText(str(e))
            w = P.parse_wifi(r.out)
            self.net_sum.setText(f"Wi-Fi: RSSI {w['rssi'] or 'n/a'} dBm · link {w['speed'] or 'n/a'} Mbps · {w['freq'] or 'n/a'} MHz · {w['std'] or ''}")
            self.net_out.setPlainText("DNS / Private DNS / mobile:\n" + "\n".join(w["dns"] + w["mobile"]) + "\n\n" + w["raw"])
        run_async(lambda: self.adb.sh(P.NET, check=False), done)

    def run_ping(self):
        host = self.ping_host.text().strip()
        if not self._need_device(): return
        if not HOST.match(host): return QMessageBox.warning(self, "Invalid host", "Use a hostname or IP address only.")
        self.net_sum.setText("Pinging…")
        def done(r, e):
            p = P.parse_ping(r.out if r else "")
            self.net_sum.setText(f"{host}: loss {p['loss']}% · min/avg/max {p['min']}/{p['avg']}/{p['max']} ms" if p["loss"] is not None else f"Ping failed: {r.out[:200] if r else e}")
            self.net_out.setPlainText(r.out if r else str(e))
        run_async(lambda: self.adb.sh(f"ping -c 10 -i 0.4 -W 2 {host}", timeout=40, check=False), done)

    # ---- safety & reports
    def pg_safe(self):
        self.cmp_table = make_table(["Metric", "Before", "After", "Delta"])
        self.hist_table = make_table(["Time", "Action", "Target", "OK", "Detail"])
        self.log_view = QPlainTextEdit(); self.log_view.setReadOnly(True); self.log_view.setMaximumHeight(110)
        return self._page(self._title("Safety, history & reports", f"All backups, history and logs live in {self.store.dir}"),
                          self._row(self._btn("Backup settings", self.do_backup, "primary"), self._btn("Restore previous backup", self.do_restore),
                                    self._btn("Restore all (undo this app's changes)", self.do_restore_all), self._btn("Reset to Android defaults", self.do_reset, "danger")),
                          self._row(self._btn("Capture BEFORE", lambda: self.capture("before")), self._btn("Capture AFTER", lambda: self.capture("after")),
                                    self._btn("Export report (HTML)", self.do_report)),
                          self.cmp_table, QLabel("Change history"), (self.hist_table, 1), QLabel("Error log (tail)"), self.log_view)

    def refresh_history(self):
        h = self.store.read_history()
        fill_table(self.hist_table, [(x["time"], x["action"], x["target"], "✔" if x["ok"] else "✘", x["detail"][:80]) for x in h],
                   {(i, 3): (T.SUCCESS if x["ok"] else T.DANGER) for i, x in enumerate(h)})
        self.log_view.setPlainText(self.store.tail_log(40))

    def _bg(self, fn, title):
        if self._need_device():
            self._busy(f"{title}…"); run_async(fn, self._after_changes)

    def do_backup(self):
        if not self._need_device(): return
        run_async(self.eng.snapshot, lambda p, e: (QMessageBox.information(self, "Backup", f"Saved:\n{p}" if not e else str(e)), self.refresh_history()))

    def do_restore(self):
        p = self.eng.latest_snapshot()
        if not p: return QMessageBox.information(self, "Restore", "No backup exists yet.")
        if self._confirm("Restore backup", f"Restore settings from\n{p.name}?"):
            self._bg(lambda: [("Backup " + p.name,) + self.eng.restore_snapshot(p)], "Restoring")

    def do_restore_all(self):
        if self._confirm("Restore all", "Undo every change this app made (tweaks, per-app restrictions, gaming session) using the stored original values?"):
            self._bg(self.eng.restore_all, "Restoring")

    def do_reset(self):
        if self._confirm("Reset to Android defaults", "Write Android's default values for every tweak this app manages and clear per-app restrictions?\n(Settings you changed yourself outside this app for these keys are reset too.)"):
            self._bg(self.eng.reset_all_defaults, "Resetting")

    def _avg(self, k, n=10):
        v = [s[k] for s in list(self.hist)[-n:] if s.get(k) is not None]
        return sum(v) / len(v) if v else None

    def capture(self, which):
        if len(self.hist) < 3: return QMessageBox.information(self, "Capture", "Wait a few seconds for live samples.")
        setattr(self, which, {k: self._avg(k) for k, _ in METRICS}); self.fill_compare()

    def compare_rows(self):
        f = lambda v: "—" if v is None else f"{v:.1f}"
        rows = []
        for k, n in METRICS:
            b, a = (self.before or {}).get(k), (self.after or {}).get(k)
            rows.append((n, f(b), f(a), "—" if b is None or a is None else f"{a - b:+.1f}"))
        return rows

    def fill_compare(self): fill_table(self.cmp_table, self.compare_rows())

    def do_report(self):
        if not self._need_device(): return
        run_async(lambda: self.eng.report_html(self.info, self.last, self.compare_rows()),
                  lambda p, e: QMessageBox.information(self, "Report", f"Report saved:\n{p}" if not e else str(e)))

    # ---- capabilities
    def pg_caps(self):
        t = make_table(["Class", "Feature", "How / why"]); fill_table(t, CAPS)
        colors = {"Read": T.INFO, "Reve": T.SUCCESS, "One-": T.WARNING,
                  "Root": T.DANGER, "Unsu": T.DANGER}
        for r in range(t.rowCount()):
            t.item(r, 0).setForeground(QColor(colors[t.item(r, 0).text()[:4]]))
        self.probe_out = QPlainTextEdit(); self.probe_out.setReadOnly(True); self.probe_out.setMaximumHeight(170)
        return self._page(self._title("Capabilities on this device", "What is real, what needs root, what is refused. Run the probe to see which read-only sources your firmware actually allows."),
                          (t, 1), self._row(self._btn("Probe this device", self.run_probe, "primary")), self.probe_out)

    def run_probe(self):
        if not self._need_device(): return
        run_async(lambda: self.adb.sh(P.PROBE_SCRIPT, check=False),
                  lambda r, e: self.probe_out.setPlainText("\n".join(f"{'✔' if l.endswith('|ok') else '✘'} {l.split('|')[0]}: {'readable' if l.endswith('|ok') else 'blocked (needs root / SELinux)'}"
                                                                    for l in r.out.split("\n") if "|" in l) if r else str(e)))

    def closeEvent(self, e):
        if self.rec.active:
            self.rec.stop()
            try:
                if self.rec.samples: self._save_session()
            except Exception: log.exception("auto-saving the recording on close failed")
        self.mon.stop(); self.mon.wait(3000)
        e.accept()
