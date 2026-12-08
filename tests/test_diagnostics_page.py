"""Diagnostics page widget behaviour, driven by mocked fixtures. Never contacts
a real device.

Run: .venv\\Scripts\\python -m unittest discover tests
"""
from __future__ import annotations
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from core import diagnostics as D
from core import parsers as P
from ui.pages.diagnostics import DiagnosticsPage, _CheckWidget, _verdict_style  # noqa: E402

APP = QApplication.instance() or QApplication([])

HEALTHY_STATIC = (
    "@@props\n"
    "ro.product.model=Redmi A5\n"
    "ro.product.device=serenity\n"
    "ro.product.name=serenity\n"
    "ro.build.version.release=15\n"
    "ro.build.version.sdk=35\n"
    "ro.build.display.id=RQ3A.21Creasoning.090420.090420\n"
    "ro.product.cpu.abi=arm64-v8a\n"
    "@@cpuinfo\n"
    "Hardware: Qualcomm Technologies Inc Kryo 260\n"
    "@@gpu\n"
    "GLES: Google SwiftShader\n"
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


class VerdictStyleTests(unittest.TestCase):
    def test_pass_returns_green(self):
        color, label = _verdict_style(D.PASS)
        self.assertEqual(label, "Pass")
        self.assertIn("#3BD68B", color)

    def test_warn_returns_amber(self):
        color, label = _verdict_style(D.WARN)
        self.assertEqual(label, "Warning")
        self.assertIn("#F2B44B", color)

    def test_fail_returns_red(self):
        color, label = _verdict_style(D.FAIL)
        self.assertEqual(label, "Failure")
        self.assertIn("#F26D6D", color)

    def test_unavailable_returns_muted(self):
        color, label = _verdict_style(D.UNAVAILABLE)
        self.assertEqual(label, "Unavailable")
        self.assertIn("#8A93A6", color)


class CheckWidgetTests(unittest.TestCase):
    def test_displays_check_fields(self):
        check = D.Check(
            category=D.CATEGORY_BATTERY,
            name="Battery information",
            verdict=D.PASS,
            text="87% · 31.2 °C · Charging",
            explanation="Battery readings are within normal ranges.",
            detail="87% · 31.2 °C · Charging",
        )
        w = _CheckWidget(check)
        self.assertIn("card", w.objectName())
        w.deleteLater()


class DiagnosticsPageTests(unittest.TestCase):
    def setUp(self):
        self.page = DiagnosticsPage()

    def tearDown(self):
        self.page.deleteLater()

    def test_empty_state_shows_not_run(self):
        self.assertEqual(self.page._summary_verdict.text(), "Not run")
        self.assertEqual(self.page._summary_pill.text_value(), "Not run")
        self.assertIn("Connect the device", self.page._summary_text.text())

    def test_run_with_no_device_is_no_op(self):
        self.page._run()
        self.assertFalse(self.page._running)
        self.assertEqual(self.page._summary_verdict.text(), "No device")

    def test_run_with_device_skips_when_already_running(self):
        self.page._running = True
        self.page._run()
        self.assertTrue(self.page._running)

    def test_build_diagnostics_produces_six_checks(self):
        parsed_static = P.parse_static(HEALTHY_STATIC)
        info = D.build_device_info_from_parser(parsed_static, "ABC123", "USB")
        sample, _ = P.parse_live(ERENCE_SAMPLE, None)
        diag = D.build_diagnostics(True, "ABC123", "USB", None, sample, parsed_static, info)
        self.assertEqual(len(diag.checks), 6)
        self.assertEqual(diag.summary_verdict, D.PASS)
        self.assertIn("passing", diag.summary_text)

    def test_disconnected_device_is_unavailable(self):
        info = D.build_device_info({}, None, None, None, None)
        diag = D.build_diagnostics(False, None, None, None, {}, {}, info)
        self.assertEqual(diag.summary_verdict, D.UNAVAILABLE)
        self.assertEqual(diag.summary_text, "6 unavailable")

    def test_missing_storage_and_memory_stay_unavailable(self):
        parsed_static = P.parse_static(HEALTHY_STATIC)
        info = D.build_device_info_from_parser(parsed_static, "ABC123", "USB")
        sample = {
            "batt_level": 87, "batt_temp": 31.2, "batt_status": "Charging",
            "batt_mv": 4012, "cur_ma": 450, "thermal_status": 1,
            "zones": [("cpu-thermal", 38.5)],
        }
        diag = D.build_diagnostics(True, "ABC123", "USB", None, sample, parsed_static, info)
        by_cat = {c.category: c for c in diag.checks}
        self.assertEqual(by_cat["Storage availability"].verdict, D.UNAVAILABLE)
        self.assertEqual(by_cat["Memory information"].verdict, D.UNAVAILABLE)

    def test_identity_with_empty_props_is_unavailable(self):
        info = D.build_device_info({}, None, None, None, None)
        c = D.identity_check(info)
        self.assertEqual(c.verdict, D.UNAVAILABLE)
        self.assertEqual(c.category, D.CATEGORY_IDENTITY)

    def test_system_with_empty_props_is_unavailable(self):
        info = D.build_device_info({}, None, None, None, None)
        c = D.system_check_from_parser({}, info)
        self.assertEqual(c.verdict, D.UNAVAILABLE)
        self.assertEqual(c.category, D.CATEGORY_SYSTEM)
