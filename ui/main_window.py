from __future__ import annotations
import logging, time
from collections import deque
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
                               QStackedWidget, QVBoxLayout, QWidget)
from core import parsers as P
from core.adb import locate_adb
from core.engine import Engine, HOST
from core.probes import run_probes, PROBES
from core.recorder import Recorder, cpu_freq_mhz, cpu_freq_pct
from core.tweaks import ACTIONS, TWEAKS
from .monitor_thread import Monitor
from .theme import BAD, OK, WARN
from .widgets import Spark, fill_table, make_table, run_async

log = logging.getLogger("rac.ui")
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


class MainWindow(QMainWindow):
    PAGES = ["Dashboard", "Memory & Apps", "Optimize", "Performance Monitor", "Audio & Bluetooth", "Network", "Safety & Reports", "Capabilities"]

    def __init__(self, adb, store):
        super().__init__()
        self.adb, self.store, self.eng = adb, store, Engine(adb, store)
        self.info, self.last, self.hist = {}, {}, deque(maxlen=1200)
        self._info_serial, self.probes = None, {}   # device the current info/charts belong to; probe results for it
        self.rec, self.before, self.after, self.tw_cur = Recorder(), None, None, {}
        self.connected_devices = []
        self._updating_dev_combo = False

        self.setWindowTitle("Universal Android Control Center")
        self.resize(1260, 820)
        root = QWidget(); h = QHBoxLayout(root); h.setContentsMargins(0, 0, 0, 0); h.setSpacing(0)
        side = QFrame(); side.setObjectName("side"); side.setFixedWidth(230); sl = QVBoxLayout(side); sl.setContentsMargins(0, 0, 0, 10)
        brand = QLabel("UNIVERSAL\nANDROID CONTROL CENTER"); brand.setObjectName("brand"); sl.addWidget(brand)

        # Device selector
        dev_box = QWidget(); dbl = QVBoxLayout(dev_box); dbl.setContentsMargins(12, 0, 12, 6); dbl.setSpacing(4)
        dlbl = QLabel("Target Device:"); dlbl.setObjectName("note"); dbl.addWidget(dlbl)
        self.dev_combo = QComboBox(); self.dev_combo.setObjectName("devSelect")
        self.dev_combo.addItem("Searching devices…", None)
        self.dev_combo.currentIndexChanged.connect(self.on_device_selected)
        dbl.addWidget(self.dev_combo)
        sl.addWidget(dev_box)

        self.nav = QListWidget(); self.nav.addItems(self.PAGES); sl.addWidget(self.nav, 1)
        self.conn = QLabel("● Searching…"); self.conn.setObjectName("conn"); self.conn.setWordWrap(True); sl.addWidget(self.conn)
        b = QPushButton("Set adb.exe…"); b.clicked.connect(self.pick_adb); sl.addWidget(b)
        self.stack = QStackedWidget()
        for build in (self.pg_dash, self.pg_mem, self.pg_opt, self.pg_perf, self.pg_audio, self.pg_net, self.pg_safe, self.pg_caps):
            self.stack.addWidget(build())
        h.addWidget(side); h.addWidget(self.stack, 1); self.setCentralWidget(root)
        self.nav.currentRowChanged.connect(self.on_page); self.nav.setCurrentRow(0)

        self.mon = Monitor(adb)
        self.mon.sample.connect(self.on_sample)
        self.mon.static.connect(self.on_static)
        self.mon.status.connect(self.on_status)
        self.mon.devices_changed.connect(self.on_devices_changed)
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
            QMessageBox.warning(self, "No device", "Connect an Android device and accept USB debugging first.")
            return False
        return True

    def pick_adb(self):
        p, _ = QFileDialog.getOpenFileName(self, "Select adb.exe", "", "adb (adb.exe)")
        if p:
            self.adb.user_path = p; self.adb.path = locate_adb(p)
            self.store.cfg["adb_path"] = p; self.store.save_cfg()

    def on_page(self, i):
        self.stack.setCurrentIndex(i)
        if not self.adb.serial: return
        {1: self.refresh_mem, 2: self.refresh_tweaks, 6: self.refresh_history}.get(i, lambda: None)()

    # ------------------------------------------------------------ multi-device handling
    def on_devices_changed(self, devs):
        self.connected_devices = devs
        self._updating_dev_combo = True
        self.dev_combo.clear()
        if not devs:
            self.dev_combo.addItem("No devices connected", None)
        else:
            sel_idx = 0
            for idx, d in enumerate(devs):
                status_tag = "" if d.is_ready else f" ({d.state})"
                self.dev_combo.addItem(f"{d.display_name}{status_tag}", d.serial)
                if self.adb.serial and d.serial == self.adb.serial:
                    sel_idx = idx
            self.dev_combo.setCurrentIndex(sel_idx)
        self._updating_dev_combo = False

    def on_device_selected(self, index):
        if self._updating_dev_combo or index < 0:
            return
        serial = self.dev_combo.itemData(index)
        if serial and serial != self.adb.serial:
            self.mon.select_device(serial)
            self.statusBar().showMessage(f"Switching active target to {serial}…", 3000)

    # ------------------------------------------------------------ monitor signals
    def on_status(self, level, text):
        col = {"ok": OK, "warn": WARN, "err": BAD}[level]
        self.conn.setText(f"● {text}"); self.conn.setStyleSheet(f"color:{col}")

    def _reset_device_state(self):
        """A different phone is now selected: nothing measured on the previous one may leak into
        charts, recordings, comparisons or the tweak table."""
        if self.rec.active:
            self.rec_stop()
            self.rec_out.setPlainText("Recording stopped automatically: the selected device changed.\n\n" + self.rec_out.toPlainText())
        self.hist.clear(); self.last, self.probes = {}, {}
        self.before = self.after = None
        self.tw_cur = {}
        for sp in (self.sp_cpu, self.sp_ram, *[c[2] for c in self.pf.values()]):
            sp.d.clear(); sp.update()
        self.fill_compare()
        fill_table(self.proc_table, []); fill_table(self.app_table, [])

    def _probe_job(self):
        """Run every capability probe pinned to ONE device for its whole duration."""
        sess = self.adb.begin_operation()
        try:
            return sess.serial, run_probes(sess)
        finally:
            self.adb.end_operation(sess)

    def _probes_done(self, res, err):
        if err or not res or res[0] != self._info_serial:
            return                          # failed, or the user already switched to another device
        self.probes = res[1]
        adapter = self.info.get("adapter")
        if adapter:
            adapter.update_probes(self.probes)
            fill_table(self.adapter_caps_table, [(c.category, c.name, c.status, c.details) for c in adapter.capabilities])
            ok = sum(1 for p in self.probes.values() if p.ok)
            self.compat_lbl.setText(f"Adapter: [{adapter.get_display_badge()}]  |  {ok}/{len(PROBES)} capability probes verified on this device")
            self.compat_lbl.setStyleSheet(f"color:{OK if ok else WARN}")

    def on_static(self, info):
        dev0 = info.get("device_info")
        serial = dev0.serial if dev0 else None
        if serial != self._info_serial:
            self._reset_device_state()
            self._info_serial = serial
        self.info = info; pr = info["props"]
        dev = info.get("device_info")
        adapter = info.get("adapter")
        if self.adb.serial and serial == self.adb.serial:
            run_async(self._probe_job, self._probes_done)

        badge_text = adapter.get_display_badge() if adapter else "Universal Adapter"
        self.compat_lbl.setText(f"Adapter: [{badge_text}]  |  ABI: {dev.cpu_architecture if dev else 'n/a'}  |  capabilities: probing…")
        self.compat_lbl.setStyleSheet(f"color:{WARN}")

        title_line = f"{dev.display_title if dev else 'Android Device'}  |  {dev.android_version_display if dev else 'Android'}"
        soc_line = f"SoC (as reported by the device): {dev.soc_model if dev else pr.get('ro.board.platform', '?')}  |  {info['nproc']} logical cores"
        if dev and dev.soc_published:
            soc_line += f"\nVendor-published chip: {dev.soc_published}  (not read from the device; source: {dev.soc_published_source})"
        sec_line = f"Build: {pr.get('ro.build.display.id') or pr.get('ro.build.fingerprint', '?')[:40]}  |  Root: {dev.root_detail if dev else 'n/a'}  |  Bootloader: {pr.get('ro.boot.flash.locked', '?')}"

        self.dev_lbl.setText(f"{title_line}\n{soc_line}\n{sec_line}\nGPU: {info['gpu']}\nCPU: {'; '.join(info['cpuinfo']) or 'n/a'}")

        lmk = [f"{k.replace('ro.lmk.', '')}={v}" for k, v in pr.items() if k.startswith("ro.lmk.") and v]
        self.mem_info.setText("Low-memory-killer props: " + (", ".join(lmk) or "none exposed") + "   |   vm: " + (", ".join(info["vm"]) or "not readable"))

        # Update Capabilities page adapter section if table exists
        if hasattr(self, "adapter_caps_table") and adapter:
            fill_table(self.adapter_caps_table, [(c.category, c.name, c.status, c.details) for c in adapter.capabilities])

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
        self.c_bat[1].setText("n/a" if t is None else f"{t:.1f} °C"); self.c_bat[1].setStyleSheet(f"color:{BAD if (t or 0) >= 42 else WARN if (t or 0) >= 38 else OK}")
        self.c_bat[3].setValue(d["batt_level"] or 0)
        zs = sorted(d["zones"], key=lambda z: -z[1])[:3]
        self.c_bat[2].setText(f"Battery {d['batt_level']}% · {d['batt_status']}{' (' + '/'.join(d['powered']) + ')' if d['powered'] else ''} · "
                              f"{(d['batt_mv'] or 0) / 1000:.2f} V · {'%.0f mA' % d['cur_ma'] if d['cur_ma'] is not None else 'current not readable'}\n"
                              f"Thermal status: {P.THERMAL_NAMES.get(d['thermal_status'], 'n/a')} · hottest zones: " + (", ".join(f"{n} {v:.0f}°C" for n, v in zs) or "n/a"))
        fill_table(self.pol_table, [(p["name"], p["cpus"], f"{(p['cur'] or 0) / 1000:.0f} MHz", f"{(p['min'] or 0) / 1000:.0f}–{(p['max'] or 0) / 1000:.0f} MHz",
                                     f"{(p['hw_max'] or 0) / 1000:.0f} MHz", p["gov"] or "n/a", p["avail"] or "n/a") for p in pol])
        self.perf_update(d)

    # ------------------------------------------------------------ pages
    def pg_dash(self):
        self.dev_lbl = QLabel("Waiting for Android device…"); self.dev_lbl.setWordWrap(True); self.dev_lbl.setObjectName("sub")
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
        return self._page(self._title("Hardware dashboard", "Live, read-only vitals. Governors and frequencies are shown for diagnostic analysis."),
                          self.dev_lbl, self.compat_lbl, (gw, 1), QLabel("CPU frequency policies (clusters)"), self.pol_table)

    def pg_mem(self):
        self.mem_info = QLabel(""); self.mem_info.setObjectName("note"); self.mem_info.setWordWrap(True)
        self.proc_table = make_table(["PSS MB", "Process", "PID"])
        self.app_table = make_table(["User app", "Background mode (RUN_ANY_IN_BACKGROUND)", "Original (if restricted)"])
        return self._page(self._title("Memory & background apps", "Restricting an app only stops it running in the background; it still works when opened. System apps and Google Play Services are never touched."),
                          self.mem_info, QLabel("Top processes by memory"), (self.proc_table, 1), QLabel("Installed user apps"), (self.app_table, 1),
                          self._row(self._btn("Refresh", self.refresh_mem), self._btn("Restrict background (selected)", self.restrict_sel, "primary"),
                                    self._btn("Restore selected", self.restore_sel), self._btn("Trim cached processes", lambda: self.run_action(ACTIONS[0]))))

    def refresh_mem(self):
        if not self._need_device(): return
        run_async(lambda: (P.parse_procs(self.adb.sh(P.MEMINFO_PROCS, timeout=40, check=False).out), self.eng.list_user_apps()), self._mem_done)

    def _mem_done(self, res, err):
        if err: return self.statusBar().showMessage(f"Refresh failed: {err}", 5000)
        procs, apps = res
        fill_table(self.proc_table, [(f"{m:.0f}", n, p) for m, n, p in procs[:25]])
        st = self.store.device_state(self.adb.serial)["apps"] if self.adb.serial else {}
        fill_table(self.app_table, [(p, m, st.get(p, "")) for p, m in sorted(apps)], {(i, 1): WARN for i, (p, m) in enumerate(sorted(apps)) if m in ("ignore", "deny")})

    def _sel(self, table, col=0):
        return [table.item(i.row(), col).text() for i in table.selectionModel().selectedRows()]

    def restrict_sel(self):
        pk = self._sel(self.app_table)
        if pk and self._confirm("Restrict background", "Restrict background activity for:\n" + "\n".join(pk) + "\n\nOriginal mode is backed up; restore any time."):
            run_async(lambda: [(p,) + self.eng.restrict_app(p) for p in pk], self._after_changes)

    def restore_sel(self):
        pk = self._sel(self.app_table)
        if pk: run_async(lambda: [(p,) + self.eng.restore_app(p) for p in pk], self._after_changes)

    def run_action(self, a):
        if self._need_device() and self._confirm(a.title, f"{a.purpose}\n\n{a.note}\n\nRun it?"):
            self._busy(f"{a.title}…")
            run_async(lambda: [(a.title,) + self.eng.run_action(a)], self._after_changes)

    def _after_changes(self, res, err):
        self._busy()
        if err: return QMessageBox.critical(self, "Error", str(err))
        QMessageBox.information(self, "Result", "\n".join(f"{'✔' if ok else '✘'} {n}: {m}" for n, ok, m in res))
        self.refresh_tweaks(); self.refresh_history()
        if self.stack.currentIndex() == 1: self.refresh_mem()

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
            colors[(i, 2)] = OK if at else WARN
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

    # ---- performance monitor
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
            self.rec_lbl.setStyleSheet(f"color:{BAD}")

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
        self.audio_sum = QLabel("Run diagnostics with headset connected for Bluetooth details."); self.audio_sum.setWordWrap(True)
        self.audio_out = QPlainTextEdit(); self.audio_out.setReadOnly(True)
        return self._page(self._title("Audio & Bluetooth", "Read-only. Codec choice stays automatic: forcing a codec / HW offload is not possible without root."),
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
        return self._page(self._title("Network", "Read-only inspection plus a latency test run from the phone."),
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
                                    self._btn("Restore all (undo this app's changes)", self.do_restore_all), self._btn("Reset to Android defaults", self.do_reset, "danger"),
                                    self._btn("Adopt legacy backups…", self.do_adopt)),
                          self._row(self._btn("Capture BEFORE", lambda: self.capture("before")), self._btn("Capture AFTER", lambda: self.capture("after")),
                                    self._btn("Export report (HTML)", self.do_report)),
                          self.cmp_table, QLabel("Change history"), (self.hist_table, 1), QLabel("Error log (tail)"), self.log_view)

    def refresh_history(self):
        h = self.store.read_history()
        fill_table(self.hist_table, [(x["time"], x["action"], x["target"], "✔" if x["ok"] else "✘", x["detail"][:80]) for x in h],
                   {(i, 3): (OK if x["ok"] else BAD) for i, x in enumerate(h)})
        self.log_view.setPlainText(self.store.tail_log(40))

    def _bg(self, fn, title):
        if self._need_device():
            self._busy(f"{title}…"); run_async(fn, self._after_changes)

    def do_backup(self):
        if not self._need_device(): return
        run_async(self.eng.snapshot, lambda p, e: (QMessageBox.information(self, "Backup", f"Saved:\n{p}" if not e else str(e)), self.refresh_history()))

    def do_adopt(self):
        if not self._need_device(): return
        if not self.store.has_legacy():
            return QMessageBox.information(self, "Legacy backups", "There are no legacy (device-less) backups to adopt.")
        serial = self.adb.serial
        if self._confirm("Adopt legacy backups", "Backups created by an older version are not tied to any phone, so they are never applied automatically.\n\n"
                         f"Assign them to {serial} ONLY if that is the phone they were taken from. Continue?"):
            n = self.store.adopt_legacy(serial)
            QMessageBox.information(self, "Legacy backups", f"Adopted {n['originals']} tweak backup(s) and {n['apps']} app restriction(s) for {serial}.")

    def do_restore(self):
        p = self.eng.latest_snapshot()
        if not p: return QMessageBox.information(self, "Restore", "No backup exists yet.")
        if self._confirm("Restore backup", f"Restore settings from\n{p.name}?"):
            self._bg(lambda: [("Backup " + p.name,) + self.eng.restore_snapshot(p)], "Restoring")

    def do_restore_all(self):
        if self._confirm("Restore all", "Undo every change this app made using stored original values?"):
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
        self.adapter_caps_table = make_table(["Category", "Capability / Subsystem", "Status", "Detection Evidence"])
        self.adapter_caps_table.setMaximumHeight(180)

        t = make_table(["Class", "Feature", "How / why"]); fill_table(t, CAPS)
        colors = {"Read": "#6ea8ff", "Reve": OK, "One-": WARN, "Root": BAD, "Unsu": BAD}
        for r in range(t.rowCount()):
            t.item(r, 0).setForeground(QColor(colors[t.item(r, 0).text()[:4]]))
        self.probe_out = QPlainTextEdit(); self.probe_out.setReadOnly(True); self.probe_out.setMaximumHeight(170)
        return self._page(self._title("Capabilities & Hardware Adapters", "Detected manufacturer capabilities and unprivileged shell hardware access status."),
                          QLabel("Detected Manufacturer Capabilities:"), (self.adapter_caps_table, 1),
                          QLabel("Platform Feature Classifications:"), (t, 1),
                          self._row(self._btn("Probe this device", self.run_probe, "primary")), self.probe_out)

    def run_probe(self):
        if not self._need_device(): return
        def done(res, err):
            if err or not res:
                self.probe_out.setPlainText(f"Probe failed: {err}"); return
            serial, probes = res
            self.probe_out.setPlainText(f"Probes run on {serial}:\n" + "\n".join(
                f"{'✔' if p.ok else '✘'} {n}: {p.status}  {p.detail[:70]}" for n, p in sorted(probes.items())))
            if serial == self._info_serial:
                self._probes_done(res, None)
        run_async(self._probe_job, done)

    def closeEvent(self, e):
        if self.rec.active:
            self.rec.stop()
            try:
                if self.rec.samples: self._save_session()
            except Exception: log.exception("auto-saving the recording on close failed")
        self.mon.stop(); self.mon.wait(3000)
        e.accept()
