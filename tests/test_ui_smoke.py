"""UI smoke + integration test (offscreen Qt, simulated phone).

Checks that the real window builds, that pages update from real parser output, that a full
diagnostics run and report generation work through the UI wiring, and that monitoring has a
single lifecycle. No physical device is used.
"""
import os
import re
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from core.adb import Adb
from core import parsers as P
from core.store import Store
from tests.test_core import LIVE_SAMPLE
from tests.test_diagnostics_engine import STATIC

PROBE_OUT = "\n".join([
    "@@uid|0|uid=2000(shell) gid=2000",
    "@@proc_stat|0|cpu  123 0 45 900 0 0 0",
    "@@meminfo|0|MemTotal: 2848452 kB",
    "@@settings_get|0|1.0",
    "@@appops|0|RUN_ANY_IN_BACKGROUND: allow",
    "@@cpufreq|1|Permission denied",
    "@@battery_dump|0|level=87",
    "@@thermal_zone|0|31200",
    "@@psi|0|some avg10=1.5",
    "@@df|0|/dev/block/dm-9 51000000 30000000 20500000 60% /data",
    "@@thermalservice|0|Thermal Status: 1",
    "@@gpu_string|0|GLES: ARM Mali-G57",
])

SETTINGS = {
    "global/window_animation_scale": "1.0",
    "global/transition_animation_scale": "1.0",
    "global/animator_duration_scale": "1.0",
    "global/app_standby_enabled": "1",
    "global/adaptive_battery_management_enabled": "1",
    "global/private_dns_mode": "off",
    "global/private_dns_specifier": "null",
}


class UiFakeAdb(Adb):
    """Real Adb/Session logic; `adb.exe` itself is simulated."""

    def __init__(self):
        super().__init__("fake-adb")
        self.serial = "S"
        self.user_apps = ["com.example.calc"]

    def _run(self, args, stdin=None, timeout=25):
        if args and args[0] == "devices":
            return 0, ("List of devices attached\n"
                       "S device product:serenity model:Redmi_A5 device:serenity transport_id:1\n")
        if args and args[0] == "version":
            return 0, "Android Debug Bridge version 1.0.41\n"
        script = (stdin or b"").decode()
        if "t() {" in script:
            return 0, PROBE_OUT
        if "@@meminfo" in script:
            return 0, LIVE_SAMPLE
        if "@@props" in script:
            return 0, STATIC
        if 'echo "@@' in script and "settings get" in script:
            out = []
            for line in script.splitlines():
                m = re.match(r'echo "(@@[^"]+)"; settings get (\w+) (\w+)', line)
                if m:
                    key = f"{m.group(2)}/{m.group(3)}"
                    out += [m.group(1), SETTINGS.get(key, "null")]
            return 0, "\n".join(out)
        if "@@user" in script:
            return 0, ("@@user\n" + "\n".join(f"package:{p}" for p in self.user_apps)
                       + "\n@@system\npackage:android\n@@disabled\n")
        if "@@all" in script:
            m = re.search(r"package:([A-Za-z0-9_.]+)", script)
            pkg = m.group(1) if m else ""
            known = self.user_apps + ["android"]
            return 0, ("@@all\n" + (f"package:{pkg}\n" if pkg in known else "")
                       + "@@off\n")
        if "grep -Fx" in script:
            return 0, "\n".join(f"package:{p}" for p in self.user_apps + ["android"])
        if "pm list packages" in script:
            return 0, "\n".join(f"package:{p}" for p in self.user_apps)
        if "monkey" in script:
            return 0, "Events injected: 1"
        return 0, ""


def pump(app, seconds: float):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


class UiSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        # Layout assertions must use the same design system the application applies in main.py.
        from ui.theme import STYLE
        cls.app.setStyleSheet(STYLE)
        font = Path("C:/Windows/Fonts/segoeui.ttf")
        if font.exists():
            from PySide6.QtGui import QFontDatabase
            QFontDatabase.addApplicationFont(str(font))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["APPDATA"] = self.tmp.name
        self.adb = UiFakeAdb()
        self.store = Store(Path(self.tmp.name) / "state")
        import ui.main_window as mw
        self.win = mw.MainWindow(self.adb, self.store)

    def tearDown(self):
        # close() only hides the window, so the whole page tree used to survive
        # until interpreter shutdown; release it while the process is healthy.
        from tests.qt_lifecycle import release_window
        win, self.win = self.win, None
        # MainWindow builds a ConnectivityPage that it never parents into the
        # layout (the visible network page is a different instance), so it is not
        # destroyed with the window and must be released explicitly.
        orphan_page = getattr(win, "connect_page", None)
        release_window(win, self.app)
        release_window(orphan_page, self.app)
        self.tmp.cleanup()

    # ------------------------------------------------------------- layout
    def test_all_pages_are_present_and_switchable(self):
        self.assertEqual(len(self.win.pages), 20)
        self.assertEqual(self.win.stack.count(), 20)
        self.assertEqual(self.win.sidebar.keys(), list(self.win.pages))
        titles = {}
        for key in self.win.pages:
            self.win.show_page(key)
            titles[key] = self.win.page_title.text()
            self.assertIs(self.win.stack.currentWidget(), self.win.pages[key])
        self.assertEqual(titles["dashboard"], "Dashboard")
        self.assertEqual(titles["diagnostics"], "Diagnostic intelligence")
        self.assertEqual(titles["history"], "Diagnostic history")
        self.assertEqual(titles["about"], "About")

    def test_static_and_live_data_reach_the_ui(self):
        self.win.on_static(P.parse_static(STATIC, serial="S"))
        sample, _ = P.parse_live(LIVE_SAMPLE, None)
        self.win.on_sample(sample)
        self.assertEqual(self.win._info_serial, "S")
        self.assertIn("Redmi A5", self.win.dashboard.title.text())
        self.assertNotEqual(self.win.monitor_page.t_ram.value.text(), "-")
        self.assertRegex(self.win.dashboard.t_ram.value.text(), r"\d+%")

    def test_device_switch_clears_previous_samples(self):
        self.win.on_static(P.parse_static(STATIC, serial="S"))
        sample, _ = P.parse_live(LIVE_SAMPLE, None)
        self.win.on_sample(sample)
        self.win.rec.start("game")
        self.win.on_sample(sample)
        self.assertTrue(self.win.rec.active)
        self.win.on_static(P.parse_static(STATIC, serial="S2"))
        self.assertEqual(self.win.hist, [])
        self.assertFalse(self.win.rec.active)
        self.assertEqual(self.win._info_serial, "S2")

    # -------------------------------------------------------- diagnostics
    def test_full_diagnostics_and_report_through_the_ui(self):
        self.win.on_static(P.parse_static(STATIC, serial="S"))
        self.win.run_diagnostics()
        for _ in range(120):
            pump(self.app, 0.1)
            if self.win.diag_result is not None:
                break
        self.assertIsNotNone(self.win.diag_result, "diagnostics did not finish")
        self.assertGreater(self.win.diag_page.table.rowCount(), 0)
        self.assertNotEqual(self.win.dashboard.t_health.value.text(), "not run")
        self.win.generate_report("all")
        files = sorted((Path(self.store.dir) / "reports").glob("diagnostic_*"))
        self.assertEqual(len(files), 3, [f.name for f in files])
        self.assertTrue(any(f.suffix == ".html" for f in files))
        sessions = list((Path(self.store.dir) / "diagnostics" / "S").glob("session_*.json"))
        self.assertEqual(len(sessions), 1, "the UI must save the session for this device")
        self.assertIsNotNone(self.win.diag_health.coverage)
        self.assertNotEqual(self.win.diag_page.c_coverage.value.text(), "-")

    def test_diagnostic_filters_and_detail_panel(self):
        self.win.on_static(P.parse_static(STATIC, serial="S"))
        self.win.run_diagnostics()
        for _ in range(120):
            pump(self.app, 0.1)
            if self.win.diag_result is not None:
                break
        page = self.win.diag_page
        self.assertGreater(page.table.rowCount(), 0)
        page.sev_filter.setCurrentIndex(page.sev_filter.findText("Informational"))
        self.assertGreater(page.table.rowCount(), 0)
        page.search.setText("zzz-no-match")
        self.assertEqual(page.table.rowCount(), 0)
        page.search.clear()
        page.sev_filter.setCurrentIndex(0)
        page.table.selectRow(0)
        self.assertTrue(page.d_title.text())
        self.assertIn("probe", page.evidence.body.text())

    def test_report_is_refused_without_diagnostics(self):
        self.win.generate_report("all")
        self.assertIn("Run diagnostics", self.win.statusBar().currentMessage())

    # ---------------------------------------------------------- monitoring
    def test_monitoring_has_a_single_instance_and_can_pause(self):
        self.win.start_monitoring()
        first = self.win._monitor
        self.win.start_monitoring()
        self.assertIs(self.win._monitor, first)
        self.win.set_monitoring(False)
        self.assertTrue(first.paused)
        self.win.set_monitoring(True)
        self.assertFalse(first.paused)
        first.stop()
        first.wait(3000)
        self.win._monitor = None

    def test_monitor_interval_is_clamped(self):
        from ui.monitor_thread import Monitor
        m = Monitor(self.adb, interval=0.01)
        self.assertGreaterEqual(m.interval, 0.5)
        m.set_interval(999)
        self.assertLessEqual(m.interval, 60.0)
        m.stop()

    def test_show_and_close_start_and_stop_the_monitor(self):
        self.win.show()
        pump(self.app, 0.3)
        self.assertIsNotNone(self.win._monitor)
        self.win.close()
        pump(self.app, 0.2)
        self.assertIsNone(self.win._monitor)

    # ------------------------------------------------------------- pages
    def test_apps_page_lists_packages(self):
        self.win.show_page("apps")
        self.win.apps_page.refresh()
        for _ in range(60):
            pump(self.app, 0.05)
            if self.win.apps_page.table.rowCount():
                break
        self.assertGreater(self.win.apps_page.table.rowCount(), 0)

    def test_optimize_page_reads_values(self):
        self.win.on_static(P.parse_static(STATIC, serial="S"))
        self.win.opt_page._reload()
        for _ in range(60):
            pump(self.app, 0.05)
            if self.win.opt_page.current:
                break
        self.assertTrue(self.win.opt_page.current)
        self.assertGreater(self.win.opt_page.table.rowCount(), 0)

    def test_connectivity_and_console_pages_build(self):
        self.win.show_page("network")
        self.win.connect_page.refresh()
        pump(self.app, 0.4)
        self.win.show_page("console")
        self.win.console_page.command.setText("getprop")
        self.win.console_page.run_command()
        pump(self.app, 0.3)
        self.assertIn("exit", self.win.console_page.output.toPlainText())


if __name__ == "__main__":
    unittest.main()


class LayoutAndPresentationTests(UiSmokeTests):
    """Responsive layout, GPU formatting and score explanation checks (offscreen only)."""

    def test_gpu_details_split_a_long_renderer_into_short_fields(self):
        from core.parsers import gpu_details
        raw = ("GLES: Qualcomm, Adreno (TM) 610, OpenGL ES 3.2 V@0615.0 "
               "(GIT@I7f3c2b9d1e0a8c4f5b6d7e8f9a0b1c2d3e4f5a6b) | "
               "Vulkan: Qualcomm, Adreno (TM) 610, Vulkan 1.1.128")
        gpu = gpu_details(raw)
        self.assertTrue(gpu["available"])
        self.assertEqual(gpu["device"], "Adreno 610")
        self.assertEqual(gpu["vendor"], "Qualcomm")
        self.assertIn("OpenGL ES 3.2", gpu["apis"])
        self.assertTrue(any(a.startswith("Vulkan 1.1") for a in gpu["apis"]), gpu["apis"])
        self.assertEqual(gpu["driver"], "V@0615.0")
        self.assertEqual(gpu["raw"], raw)
        self.assertLess(len(gpu["summary"]), 40)

    def test_hardware_tile_never_shows_the_raw_renderer(self):
        long_gpu = ("GLES: Qualcomm, Adreno (TM) 610, OpenGL ES 3.2 V@0615.0 "
                    "(GIT@I7f3c2b9d1e0a8c4f5b6d7e8f9a0b1c2d3e4f5a6b)")
        parsed = P.parse_static(STATIC.replace("GLES: ARM Mali-G57", long_gpu), serial="S")
        self.win.on_static(parsed)
        self.assertLessEqual(len(self.win.dashboard.hw_gpu.value.text()), 27)
        self.assertIn("Adreno", self.win.dashboard.hw_gpu.value.text())
        self.assertIn("GIT@", self.win.dashboard.hw_gpu.toolTip())
        rows = {}
        for r in range(self.win.device_page.t_hard.rowCount()):
            rows[self.win.device_page.t_hard.item(r, 0).text()] = \
                self.win.device_page.t_hard.item(r, 1).text()
        self.assertEqual(rows.get("GPU vendor"), "Qualcomm")
        self.assertEqual(rows.get("GPU renderer"), "Adreno 610")
        self.assertIn("OpenGL ES 3.2", rows.get("Graphics API", ""))

    def test_pages_fit_a_narrow_window_without_horizontal_scrolling(self):
        from PySide6.QtWidgets import QScrollArea, QSplitter

        def page_scrollers(page):
            out = []
            for area in page.findChildren(QScrollArea):
                parent, inside_split = area.parent(), False
                while parent is not None and parent is not page:
                    if isinstance(parent, QSplitter):
                        inside_split = True
                        break
                    parent = parent.parent()
                if not inside_split:
                    out.append(area)
            return out

        self.win.resize(980, 680)
        self.win.show()
        pump(self.app, 0.3)
        self.win.on_static(P.parse_static(STATIC, serial="S"))
        sample, _ = P.parse_live(LIVE_SAMPLE, None)
        self.win.on_sample(sample)
        pump(self.app, 0.3)
        for key, page in self.win.pages.items():
            self.win.show_page(key)
            pump(self.app, 0.05)
            for area in page_scrollers(page):
                self.assertLessEqual(area.widget().minimumSizeHint().width(),
                                     area.viewport().width(),
                                     f"{key} content is wider than the viewport")
                self.assertFalse(area.horizontalScrollBar().isVisible(), key)

    def test_responsive_grid_reflows_as_the_window_narrows(self):
        from ui.widgets import MetricTile, ResponsiveGrid
        grid = ResponsiveGrid([MetricTile(f"T{i}", "1", "x") for i in range(5)],
                              min_column=168)
        grid.show()
        pump(self.app, 0.05)
        grid.resize(900, 200)
        pump(self.app, 0.05)
        self.assertEqual(grid.columns(), 5)
        grid.resize(520, 200)
        pump(self.app, 0.05)
        self.assertEqual(grid.columns(), 2)
        grid.resize(300, 200)
        pump(self.app, 0.05)
        self.assertEqual(grid.columns(), 1)

    def test_sidebar_rows_activate_their_pages(self):
        from PySide6.QtCore import Qt
        nav = self.win.sidebar.list
        for row in range(nav.count()):
            key = nav.item(row).data(Qt.UserRole)
            if not key:
                continue
            nav.setCurrentRow(row)
            pump(self.app, 0.03)
            self.assertIs(self.win.stack.currentWidget(), self.win.pages[key], key)

    def test_dashboard_quick_actions_navigate(self):
        from PySide6.QtWidgets import QPushButton
        buttons = {b.text(): b for b in self.win.dashboard.findChildren(QPushButton)}
        for text, key in (("Device information", "hardware"), ("App manager", "apps"),
                          ("Performance monitor", "monitor"), ("Optimization center", "optimize"),
                          ("Reports", "reports")):
            buttons[text].click()
            pump(self.app, 0.03)
            self.assertIs(self.win.stack.currentWidget(), self.win.pages[key], text)

    def test_missing_coverage_is_never_described_as_assessed(self):
        self.win.dashboard.update_diagnostics(None, None)
        note = self.win.dashboard.t_coverage.note.text().lower()
        self.assertIn("nothing was assessed", note)
        self.assertNotIn("%", self.win.dashboard.t_coverage.value.text())
        self.win.diag_page.reset()
        self.assertIn("nothing was assessed",
                      self.win.diag_page.c_coverage.note.text().lower())
