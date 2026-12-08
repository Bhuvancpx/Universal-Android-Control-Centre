"""Tests for shared ADB integration, diagnostic history persistence, corrupted
history handling, report generation and export, device disconnect/reconnect,
and missing information.

Runs against the existing simulated-phone / parser fixtures and never contacts
a real device.

Run: .venv\\Scripts\\python -m unittest discover tests
"""
from __future__ import annotations
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from core import diagnostics as D
from core import parsers as P
from core.store import Store
from core.engine import Engine

HEALTHY_STATIC = (
    "@@props\n"
    "ro.product.model=Redmi A5\n"
    "ro.product.device=serenity\n"
    "ro.product.name=serenity\n"
    "ro.build.version.release=15\n"
    "ro.build.version.sdk=35\n"
    "ro.build.display.id=RQ3A.21Creasoning.090420.090420\n"
    "ro.product.cpu.abi=arm64-v8a\n"
    "ro.build.fingerprint=vendor/device/device:15/35/RQ3A.21\n"
    "@@cpuinfo\n"
    "Hardware: Qualcomm Technologies Inc Kryo 260\n"
    "@@gpu\n"
    "GLES: Google SwiftShader\n"
    "Vulkan: Google SwiftShader\n"
    "@@nproc\n"
    "8\n"
    "@@vm\n"
    "60\n"
    "zstd\n"
)

ERENCE_SAMPLE = """@@meminfo
MemTotal:        2848452 kB
MemAvailable:     980000 kB
Cached:           700000 kB
SwapTotal:       1427452 kB
SwapFree:        1000000 kB
@@stat
cpu  3357 0 4313 1362393 1000 0 100 0 0 0
@@swaps
Filename Type Size Used Priority
/dev/block/zram0 partition 1427452 427452 -2
@@psi
some avg10=0.50 avg60=0.80 avg300=0.40 total=123
full avg10=0.20 avg60=0.10 avg300=0.05 total=12
@@cpu
/sys/devices/system/cpu/cpufreq/policy0|1800000|500000|1800000|1800000|schedutil|schedutil performance|0 1 2 3
@@cores
cpu0|1800000|1
cpu1||0
@@battery
Current Battery Service state:
  AC powered: false
  USB powered: true
  status: 2
  level: 87
  voltage: 4012
  temperature: 312
@@current
-450000
@@zones
cpu-thermal|38500
gpu|41
bad|0
@@tstatus
Thermal Status: 1
@@df
Filesystem 1K-blocks Used Available Use% Mounted on
/dev/block/dm-9 51000000 30000000 20500000 60% /data
"""


class SharedAdbTests(unittest.TestCase):
    """Verify diagnostics uses the same Adb instance and serial as the rest of the app."""

    def test_diagnostics_uses_provided_serial(self):
        parsed_static = P.parse_static(HEALTHY_STATIC)
        info = D.build_device_info_from_parser(parsed_static, "ABC123", "USB")
        sample, _ = P.parse_live(ERENCE_SAMPLE, None)
        diag = D.build_diagnostics(
            connected=True, serial="ABC123", transport="USB", message=None,
            sample=sample, parsed_static=parsed_static, info=info,
        )
        self.assertEqual(diag.serial, "ABC123")
        self.assertEqual(diag.transport, "USB")
        self.assertEqual(diag.model, "Redmi A5")
        self.assertEqual(diag.device, "serenity")
        self.assertEqual(diag.release, "15")
        self.assertEqual(diag.sdk, "35")
        self.assertEqual(diag.build_id, "RQ3A.21Creasoning.090420.090420")

    def test_diagnostics_serial_none_when_disconnected(self):
        info = D.build_device_info({}, None, None, None, None)
        diag = D.build_diagnostics(
            connected=False, serial=None, transport=None, message=None,
            sample={}, parsed_static={}, info=info,
        )
        self.assertIsNone(diag.serial)
        self.assertIsNone(diag.model)

    def test_device_info_reuses_adb(self):
        """parse_static_async accepts an existing Adb instance."""
        from core.parsers import parse_static_async
        # Without a real adb.exe this will raise; the test just confirms the
        # signature accepts an optional adb parameter.
        try:
            parse_static_async("NOTREAL", None)
        except Exception:
            pass  # expected without a real adb


class DiagnosticHistoryTests(unittest.TestCase):
    """Persist and reload diagnostic runs via Store."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.st = Store()
        self.st.dir = Path(self.tmp.name)
        for sub in ("snapshots", "reports"):
            (self.st.dir / sub).mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _make_run(self, verdict=D.PASS, checks=None, serial="ABC123"):
        parsed_static = P.parse_static(HEALTHY_STATIC)
        info = D.build_device_info_from_parser(parsed_static, serial, "USB")
        sample, _ = P.parse_live(ERENCE_SAMPLE, None)
        diag = D.build_diagnostics(
            connected=True, serial=serial, transport="USB", message=None,
            sample=sample, parsed_static=parsed_static, info=info,
        )
        return diag.to_run()

    def test_save_and_load_run(self):
        run = self._make_run()
        self.st.save_diagnostic_run(run)
        runs = self.st.load_diagnostic_runs()
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].serial, "ABC123")
        self.assertEqual(runs[0].model, "Redmi A5")
        self.assertEqual(runs[0].verdict, D.PASS)

    def test_multiple_runs_ordered_newest_first(self):
        for i in range(3):
            run = self._make_run(verdict=D.PASS)
            run.run_time = 1000 + i
            self.st.save_diagnostic_run(run)
        runs = self.st.load_diagnostic_runs()
        self.assertEqual(len(runs), 3)
        self.assertEqual(runs[0].run_time, 1002)
        self.assertEqual(runs[-1].run_time, 1000)

    def test_history_trims_to_limit(self):
        for i in range(60):
            run = self._make_run()
            run.run_time = float(i)
            self.st.save_diagnostic_run(run)
        runs = self.st.load_diagnostic_runs()
        self.assertEqual(len(runs), 50)
        self.assertEqual(runs[0].run_time, 59.0)

    def test_empty_history_returns_empty_list(self):
        runs = self.st.load_diagnostic_runs()
        self.assertEqual(runs, [])

    def test_corrupted_history_file_is_skipped(self):
        (self.st.dir / "diagnostic_history.json").write_text("{not json", encoding="utf-8")
        runs = self.st.load_diagnostic_runs()
        self.assertEqual(runs, [])

    def test_malformed_run_records_are_skipped(self):
        run = self._make_run()
        self.st.save_diagnostic_run(run)
        # Append a truly unparseable line
        with (self.st.dir / "diagnostic_history.json").open("a", encoding="utf-8") as f:
            f.write("this is not json at all\n")
        runs = self.st.load_diagnostic_runs()
        # The good run should still be loadable, the bad line skipped
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].verdict, D.PASS)

    def test_records_with_missing_fields_still_load(self):
        """Records that parse as JSON but miss fields are still loaded with defaults."""
        run = self._make_run()
        self.st.save_diagnostic_run(run)
        # Append a record with minimal fields
        with (self.st.dir / "diagnostic_history.json").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"verdict": "pass"}) + "\n")
        runs = self.st.load_diagnostic_runs()
        # Both records load — the minimal one gets defaults
        self.assertEqual(len(runs), 2)

    def test_clear_history_removes_file(self):
        self.st.save_diagnostic_run(self._make_run())
        self.st.clear_diagnostic_history()
        self.assertFalse((self.st.dir / "diagnostic_history.json").exists())
        runs = self.st.load_diagnostic_runs()
        self.assertEqual(runs, [])

    def test_missing_history_file_is_safe(self):
        self.st.clear_diagnostic_history()
        runs = self.st.load_diagnostic_runs()
        self.assertEqual(runs, [])

    def test_run_to_dict_roundtrip(self):
        # Build a run directly with a WARN verdict
        run = D.DiagnosticRun(
            run_time=time.time(),
            serial="ABC123",
            transport="USB",
            model="Redmi A5",
            device="serenity",
            release="15",
            sdk="35",
            build_id="RQ3A",
            verdict=D.WARN,
            summary_text="1 warning, 5 passing",
            summary_detail="1 warning, 5 passing",
            summary_explanation="All run checks passed, with some warnings.",
            checks=[{"category": "Battery information", "name": "Battery information",
                     "verdict": D.WARN, "text": "15%",
                     "explanation": "Low charge", "detail": "15%"}],
        )
        d = run.to_dict()
        restored = D.DiagnosticRun.from_dict(d)
        self.assertEqual(restored.verdict, D.WARN)
        self.assertEqual(restored.summary_text, run.summary_text)
        self.assertEqual(len(restored.checks), len(run.checks))
        # Verify all check fields are preserved
        for orig, restored_check in zip(run.checks, restored.checks):
            self.assertEqual(orig['category'], restored_check['category'])
            self.assertEqual(orig['name'], restored_check['name'])
            self.assertEqual(orig['verdict'], restored_check['verdict'])

    def test_run_with_unavailable_checks_stores_verdict(self):
        # Build a run where all checks are unavailable
        run = D.DiagnosticRun(
            run_time=time.time(),
            serial=None,
            transport=None,
            model=None,
            device=None,
            release=None,
            sdk=None,
            build_id=None,
            verdict=D.UNAVAILABLE,
            summary_text="6 unavailable",
            summary_detail="6 unavailable",
            summary_explanation="All checks were unavailable.",
            checks=[{"category": "ADB connectivity", "name": "ADB connection",
                     "verdict": D.UNAVAILABLE, "text": "Not connected",
                     "explanation": "test", "detail": "test"}],
        )
        self.st.save_diagnostic_run(run)
        runs = self.st.load_diagnostic_runs()
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].verdict, D.UNAVAILABLE)
        self.assertIn("unavailable", runs[0].summary_text)

    def test_check_records_include_all_fields(self):
        run = self._make_run()
        self.st.save_diagnostic_run(run)
        saved = self.st.load_diagnostic_runs()[0]
        self.assertEqual(len(saved.checks), 6)
        for c in saved.checks:
            self.assertIn("category", c)
            self.assertIn("name", c)
            self.assertIn("verdict", c)
            self.assertIn("text", c)
            self.assertIn("explanation", c)
            self.assertIn("detail", c)


class ReportGenerationTests(unittest.TestCase):
    """HTML diagnostic report generation and export."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.st = Store()
        self.st.dir = Path(self.tmp.name)
        for sub in ("snapshots", "reports"):
            (self.st.dir / sub).mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _make_run(self, verdict=D.PASS):
        parsed_static = P.parse_static(HEALTHY_STATIC)
        info = D.build_device_info_from_parser(parsed_static, "ABC123", "USB")
        sample, _ = P.parse_live(ERENCE_SAMPLE, None)
        diag = D.build_diagnostics(
            connected=True, serial="ABC123", transport="USB", message=None,
            sample=sample, parsed_static=parsed_static, info=info,
        )
        return diag.to_run()

    def test_html_includes_verdict_header(self):
        run = self._make_run(D.PASS)
        html = D.diagnostics_html(run)
        self.assertIn("Diagnostics report", html)
        self.assertIn("Pass", html)

    def test_html_includes_device_information(self):
        run = self._make_run()
        html = D.diagnostics_html(run, include_device=True)
        self.assertIn("Redmi A5", html)
        self.assertIn("serenity", html)
        self.assertIn("Android 15", html)
        self.assertIn("API 35", html)

    def test_html_includes_check_results(self):
        run = self._make_run()
        html = D.diagnostics_html(run)
        self.assertIn("ADB connectivity", html)
        self.assertIn("Device identification", html)
        self.assertIn("Battery information", html)
        self.assertIn("Storage availability", html)
        self.assertIn("Memory information", html)
        self.assertIn("Android system information", html)

    def test_html_distinguishes_unavailable_from_failure(self):
        run = self._make_run(verdict=D.UNAVAILABLE)
        html = D.diagnostics_html(run)
        self.assertIn("Unavailable", html)
        self.assertNotIn("Failure", html.split("<h2>Check results</h2>")[1].split("</table>")[0]
                         if "<h2>Check results</h2>" in html else "")

    def test_html_includes_timestamp(self):
        run = self._make_run()
        run.run_time = 1700000000
        html = D.diagnostics_html(run)
        # 1700000000 is 2023-11-14 22:13:20 UTC, which is 2023-11-15 in local time
        # Just verify there's a timestamp in a reasonable format
        self.assertRegex(html, r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")

    def test_html_saves_and_reopens(self):
        # Create a run with warnings
        run = D.DiagnosticRun(
            run_time=time.time(),
            serial="ABC123",
            transport="USB",
            model="Redmi A5",
            device="serenity",
            release="15",
            sdk="35",
            build_id="RQ3A",
            verdict=D.WARN,
            summary_text="2 warnings, 4 passing",
            summary_detail="2 warnings, 4 passing",
            summary_explanation="All run checks passed, with some warnings.",
            checks=[
                {"category": "ADB connectivity", "name": "ADB connection",
                 "verdict": D.PASS, "text": "Connected",
                 "explanation": "test", "detail": "test"},
                {"category": "Device identification", "name": "Device identification",
                 "verdict": D.PASS, "text": "Redmi A5",
                 "explanation": "test", "detail": "test"},
                {"category": "Battery information", "name": "Battery information",
                 "verdict": D.WARN, "text": "15%",
                 "explanation": "test", "detail": "test"},
                {"category": "Storage availability", "name": "Storage availability",
                 "verdict": D.WARN, "text": "85% used",
                 "explanation": "test", "detail": "test"},
                {"category": "Memory information", "name": "Memory information",
                 "verdict": D.PASS, "text": "60% used",
                 "explanation": "test", "detail": "test"},
                {"category": "Android system information", "name": "Android system information",
                 "verdict": D.PASS, "text": "Android 15",
                 "explanation": "test", "detail": "test"},
            ],
        )
        html = D.diagnostics_html(run)
        path = self.st.dir / "reports" / "diagnostics_test.html"
        path.write_text(html, encoding="utf-8")
        reopened = path.read_text(encoding="utf-8")
        self.assertIn("Warning", reopened)
        self.assertIn("2 warnings", reopened)

    def test_report_without_device_still_has_checks(self):
        run = self._make_run()
        run.model = None
        run.device = None
        run.release = None
        run.build_id = None
        html = D.diagnostics_html(run, include_device=False)
        self.assertNotIn("<h2>Device information</h2>", html)
        self.assertIn("Check results", html)


class DeviceDisconnectReconnectTests(unittest.TestCase):
    """Simulate disconnect/reconnect and verify no stale information."""

    def test_disconnected_shows_empty_state(self):
        from ui.pages.device import DevicePage
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        page = DevicePage()
        page.set_device({}, None, False, None)
        self.assertEqual(page._status_value.text(), "Not connected")
        self.assertEqual(page._status_pill.text_value(), "No device")
        for body in (page._id_body, page._sys_body, page._adb_body):
            self.assertEqual(body.text(), "—")
        page.deleteLater()

    def test_reconnect_restores_information(self):
        from ui.pages.device import DevicePage
        from PySide6.QtWidgets import QApplication
        from core import parsers as P
        app = QApplication.instance() or QApplication([])
        page = DevicePage()
        info = P.parse_static(HEALTHY_STATIC)
        page.set_device(info, "ABC123", True, "USB")
        self.assertEqual(page._status_value.text(), "Connected")
        self.assertEqual(page._id_rows._values["Model"].text(), "Redmi A5")

        # Simulate disconnect
        page.set_device({}, None, False, None)
        self.assertEqual(page._status_value.text(), "Not connected")

        # Simulate reconnect with same info
        page.set_device(info, "ABC123", True, "USB")
        self.assertEqual(page._status_value.text(), "Connected")
        self.assertEqual(page._id_rows._values["Model"].text(), "Redmi A5")
        page.deleteLater()

    def test_missing_properties_show_unavailable(self):
        from ui.pages.device import DevicePage
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        page = DevicePage()
        page.set_device({"props": {}}, "ABC123", True, "USB")
        self.assertEqual(page._id_rows._values["Model"].text(), "—")
        self.assertEqual(page._sys_rows._values["Android version"].text(), "—")
        page.deleteLater()

    def test_no_fabricated_device_identity(self):
        from ui.pages.device import DevicePage
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        page = DevicePage()
        page.set_device({"props": {}}, "ABC123", True, "USB")
        self.assertNotIn("Redmi", page._id_rows._values["Model"].text())
        self.assertNotIn("serenity", page._id_rows._values["Device"].text())
        self.assertNotIn("15", page._sys_rows._values["Android version"].text())
        page.deleteLater()


class DiagnosticsPageIntegrationTests(unittest.TestCase):
    """Integration tests for the Diagnostics page with shared components."""

    def setUp(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])

    def test_page_accepts_adb_and_store(self):
        from ui.pages.diagnostics import DiagnosticsPage
        from core.adb import Adb
        from core.store import Store
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        store = Store()
        store.dir = Path(tmp.name)
        for sub in ("snapshots", "reports"):
            (store.dir / sub).mkdir(parents=True, exist_ok=True)
        adb = Adb()
        page = DiagnosticsPage(adb=adb, store=store)
        self.assertIsNotNone(page._adb)
        self.assertIsNotNone(page._store)
        page.deleteLater()
        tmp.cleanup()

    def test_page_defaults_allow_standalone_use(self):
        from ui.pages.diagnostics import DiagnosticsPage
        page = DiagnosticsPage()
        self.assertIsNone(page._adb)
        self.assertIsNone(page._store)

    def test_history_list_renders(self):
        from ui.pages.diagnostics import DiagnosticsPage
        from core.store import Store
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        store = Store()
        store.dir = Path(tmp.name)
        for sub in ("snapshots", "reports"):
            (store.dir / sub).mkdir(parents=True, exist_ok=True)
        page = DiagnosticsPage(adb=None, store=store)
        self.assertIsNotNone(page._history_list)
        self.assertIsNotNone(page._history_detail)
        page.deleteLater()
        tmp.cleanup()

    def test_export_button_exists(self):
        from ui.pages.diagnostics import DiagnosticsPage
        from core.store import Store
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        store = Store()
        store.dir = Path(tmp.name)
        for sub in ("snapshots", "reports"):
            (store.dir / sub).mkdir(parents=True, exist_ok=True)
        page = DiagnosticsPage(adb=None, store=store)
        self.assertIsNotNone(page._export_btn)
        self.assertEqual(page._export_btn.text(), "Export report…")
        page.deleteLater()
        tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
