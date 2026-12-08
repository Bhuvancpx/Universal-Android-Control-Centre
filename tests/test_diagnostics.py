"""Diagnostics parsing, verdicts, missing-information handling and report
generation. Runs against the existing simulated-phone / parser fixtures and
never contacts a real device.

Run: .venv\\Scripts\\python -m unittest discover tests
"""
from __future__ import annotations
import unittest
from core import diagnostics as D
from core import parsers as P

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

HEALTHY_STATIC = (
    "@@props\n"
    "ro.product.model=Redmi A5\n"
    "ro.product.device=serenity\n"
    "ro.product.name=serenity\n"
    "ro.build.version.release=15\n"
    "ro.build.version.sdk=35\n"
    "ro.build.display.id=RQ3A.21Creasoning.090420.090420\n"
    "ro.board.platform=mt6769\n"
    "ro.hardware=mt6769\n"
    "ro.product.cpu.abi=arm64-v8a\n"
    "ro.config.low_ram=true\n"
    "ro.boot.flash.locked=locked\n"
    "ro.boot.verifiedbootstate=green\n"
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


class ConnectionTests(unittest.TestCase):
    def test_disconnected_is_unavailable(self):
        c = D.connection_check(False, None, None, None)
        self.assertEqual(c.verdict, D.UNAVAILABLE)
        self.assertEqual(c.text, "Not connected")
        self.assertIn("not currently connected", c.explanation)

    def test_error_message_is_carried(self):
        c = D.connection_check(False, None, None, "No device: connect the phone")
        self.assertEqual(c.detail, "No device: connect the phone")

    def test_connected_without_identity_is_passing(self):
        c = D.connection_check(True, None, None, None)
        self.assertEqual(c.verdict, D.PASS)
        self.assertEqual(c.text, "Connected")
        self.assertEqual(c.detail, "connected")

    def test_serial_and_transport_appear_in_detail(self):
        c = D.connection_check(True, "ABC123", "USB", None)
        self.assertIn("ABC123", c.detail)
        self.assertIn("USB", c.detail)


class IdentityTests(unittest.TestCase):
    def test_no_props_is_unavailable(self):
        info = D.build_device_info({}, None, None, None, None)
        c = D.identity_check(info)
        self.assertEqual(c.verdict, D.UNAVAILABLE)

    def test_barely_recognizable_props_pass(self):
        info = D.build_device_info(
            {"ro.product.model": "Redmi A5"}, None, None, None, None
        )
        c = D.identity_check(info)
        self.assertEqual(c.verdict, D.PASS)

    def test_full_fixture_includes_device_and_android_lines(self):
        info = D.build_device_info_from_parser(
            P.parse_static(HEALTHY_STATIC), "ABC123", "USB"
        )
        c = D.identity_check(info)
        self.assertEqual(c.verdict, D.PASS)
        self.assertIn("Redmi A5", c.text)
        self.assertIn("(serenity)", c.text)
        self.assertIn("Android 15", c.text)
        self.assertIn("API 35", c.text)
        self.assertIn("build RQ3A", c.text)
        self.assertIn("8 logical cores", c.text)
        self.assertEqual(c.detail, "serial ABC123 · transport USB")

    def test_codename_only_when_different(self):
        info = D.build_device_info(
            {"ro.product.model": "Redmi A5",
             "ro.product.device": "serenity",
             "ro.product.name": "serenity"},
            None, None, None, None,
        )
        c = D.identity_check(info)
        self.assertNotIn("codename", c.text)

    def test_fingerprint_included_when_present(self):
        info = D.build_device_info(
            {"ro.product.model": "Redmi A5",
             "ro.build.fingerprint": "vendor/device/device:15/35/RQ3A"},
            None, None, None, None,
        )
        c = D.identity_check(info)
        self.assertIn("fingerprint", c.text)


class BatteryTests(unittest.TestCase):
    def test_full_battery_data_is_passing(self):
        sample = {
            "batt_level": 87, "batt_temp": 31.2, "batt_status": "Charging",
            "batt_mv": 4012, "cur_ma": 450, "thermal_status": 1,
            "zones": [("cpu-thermal", 38.5)],
        }
        c = D._battery_check_from_sample(sample)
        self.assertEqual(c.verdict, D.PASS)

    def test_low_charge_is_warning(self):
        sample = {
            "batt_level": 15, "batt_temp": 30,
            "zones": [],
        }
        c = D._battery_check_from_sample(sample)
        self.assertEqual(c.verdict, D.WARN)

    def test_very_low_charge_is_failure(self):
        sample = {"batt_level": 5, "batt_temp": 30, "zones": []}
        c = D._battery_check_from_sample(sample)
        self.assertEqual(c.verdict, D.FAIL)

    def test_hot_battery_is_warning(self):
        sample = {"batt_level": 80, "batt_temp": 41.0, "zones": []}
        c = D._battery_check_from_sample(sample)
        self.assertEqual(c.verdict, D.WARN)

    def test_severe_heat_is_failure(self):
        sample = {"batt_level": 80, "batt_temp": 46.0, "zones": []}
        c = D._battery_check_from_sample(sample)
        self.assertEqual(c.verdict, D.FAIL)

    def test_missing_charge_uses_temperature_only(self):
        sample = {"batt_temp": 31.0, "batt_status": "Charging", "zones": []}
        c = D._battery_check_from_sample(sample)
        self.assertEqual(c.verdict, D.PASS)
        self.assertIn("temperature", c.explanation)

    def test_missing_temperature_uses_charge_only(self):
        sample = {"batt_level": 80, "zones": []}
        c = D._battery_check_from_sample(sample)
        self.assertEqual(c.verdict, D.PASS)
        self.assertIn("charge level", c.explanation)

    def test_no_battery_data_is_unavailable(self):
        sample = {"zones": []}
        c = D._battery_check_from_sample(sample)
        self.assertEqual(c.verdict, D.UNAVAILABLE)


class StorageTests(unittest.TestCase):
    def test_healthy_storage_is_passing(self):
        sample = {"disk": (51_000_000, 30_000_000, 20_500_000)}
        c = D.storage_check_from_sample(sample)
        self.assertEqual(c.verdict, D.PASS)
        self.assertIn("19.6 GB free", c.detail)

    def test_low_free_space_is_warning(self):
        sample = {"disk": (51_000_000, 42_000_000, 8_500_000)}
        c = D.storage_check_from_sample(sample)
        self.assertEqual(c.verdict, D.WARN)
        self.assertIn("low", c.explanation)

    def test_very_low_free_space_is_failure(self):
        sample = {"disk": (51_000_000, 47_000_000, 3_500_000)}
        c = D.storage_check_from_sample(sample)
        self.assertEqual(c.verdict, D.FAIL)

    def test_unreadable_storage_is_unavailable(self):
        c = D.storage_check_from_sample({})
        self.assertEqual(c.verdict, D.UNAVAILABLE)

    def test_zero_total_is_unavailable(self):
        c = D.storage_check_from_sample({"disk": (0, 0, 0)})
        self.assertEqual(c.verdict, D.UNAVAILABLE)


class MemoryTests(unittest.TestCase):
    def test_healthy_memory_is_passing(self):
        sample = {
            "ram_total": 2_848_452, "ram_avail": 980_000,
            "ram_used_pct": 65.6, "psi_some10": 0.5, "psi_full10": 0.2,
        }
        c = D.memory_check_from_sample(sample)
        self.assertEqual(c.verdict, D.PASS)

    def test_high_ram_usage_is_warning(self):
        sample = {
            "ram_total": 2_000_000, "ram_avail": 200_000,
            "ram_used_pct": 90.0, "psi_some10": 0.5,
        }
        c = D.memory_check_from_sample(sample)
        self.assertEqual(c.verdict, D.WARN)

    def test_very_high_ram_usage_is_failure(self):
        sample = {
            "ram_total": 2_000_000, "ram_avail": 50_000,
            "ram_used_pct": 97.5, "psi_some10": 0.5,
        }
        c = D.memory_check_from_sample(sample)
        self.assertEqual(c.verdict, D.FAIL)

    def test_high_memory_pressure_is_failure(self):
        sample = {
            "ram_total": 2_000_000, "ram_avail": 1_000_000,
            "ram_used_pct": 50.0, "psi_some10": 5.5,
        }
        c = D.memory_check_from_sample(sample)
        self.assertEqual(c.verdict, D.FAIL)

    def test_unreadable_memory_is_unavailable(self):
        c = D.memory_check_from_sample({})
        self.assertEqual(c.verdict, D.UNAVAILABLE)


class SystemTests(unittest.TestCase):
    def test_healthy_system_is_passing(self):
        parsed = P.parse_static(HEALTHY_STATIC)
        info = D.build_device_info_from_parser(parsed, None, None)
        c = D.system_check_from_parser(parsed, info)
        self.assertEqual(c.verdict, D.PASS)
        self.assertIn("Xiaomi", c.explanation)
        self.assertIn("arm64-v8a", c.explanation)

    def test_no_props_is_unavailable(self):
        c = D.system_check_from_parser({}, D.build_device_info({}, None, None, None, None))
        self.assertEqual(c.verdict, D.UNAVAILABLE)

    def test_non_redmi_model_is_unknown_manufacturer(self):
        info = D.build_device_info(
            {"ro.product.model": "Some Phone"}, None, None, None, None
        )
        c = D.system_check_from_parser(
            P.parse_static(HEALTHY_STATIC), info
        )
        self.assertEqual(c.verdict, D.PASS)
        self.assertIn("Unknown", c.explanation)


class SummarizeTests(unittest.TestCase):
    def test_passing_only(self):
        checks = [
            D.Check("", "A", D.PASS, "ok", "ok"),
            D.Check("", "B", D.PASS, "ok", "ok"),
        ]
        verdict, text, detail, explanation = D.summarize(checks)
        self.assertEqual(verdict, D.PASS)
        self.assertIn("passing", text)

    def test_warning_and_passing(self):
        checks = [
            D.Check("", "A", D.PASS, "ok", "ok"),
            D.Check("", "B", D.WARN, "ok", "ok"),
        ]
        verdict, text, detail, explanation = D.summarize(checks)
        self.assertEqual(verdict, D.WARN)
        self.assertIn("warning", text)

    def test_failure_wins(self):
        checks = [
            D.Check("", "A", D.PASS, "ok", "ok"),
            D.Check("", "B", D.FAIL, "ok", "ok"),
        ]
        verdict, text, detail, explanation = D.summarize(checks)
        self.assertEqual(verdict, D.FAIL)
        self.assertIn("failure", text)

    def test_empty_is_unavailable(self):
        verdict, text, detail, explanation = D.summarize([])
        self.assertEqual(verdict, D.UNAVAILABLE)
        self.assertEqual(text, "No checks")


class BuildDiagnosticsTests(unittest.TestCase):
    def test_connected_healthy_device(self):
        parsed_static = P.parse_static(HEALTHY_STATIC)
        info = D.build_device_info_from_parser(parsed_static, "ABC123", "USB")
        sample, _ = P.parse_live(ERENCE_SAMPLE, None)
        diag = D.build_diagnostics(True, "ABC123", "USB", None, sample, parsed_static, info)
        self.assertEqual(len(diag.checks), 6)
        by_cat = {c.category: c for c in diag.checks}
        self.assertEqual(by_cat["ADB connectivity"].verdict, D.PASS)
        self.assertEqual(by_cat["Device identification"].verdict, D.PASS)
        self.assertEqual(by_cat["Battery information"].verdict, D.PASS)
        self.assertEqual(by_cat["Storage availability"].verdict, D.PASS)
        self.assertEqual(by_cat["Memory information"].verdict, D.PASS)
        self.assertEqual(by_cat["Android system information"].verdict, D.PASS)

    def test_disconnected_device_is_unavailable_everywhere(self):
        parsed_static = P.parse_static(HEALTHY_STATIC)
        info = D.build_device_info({}, None, None, None, None)
        diag = D.build_diagnostics(False, None, None, None, {}, {}, info)
        by_cat = {c.category: c for c in diag.checks}
        self.assertEqual(by_cat["ADB connectivity"].verdict, D.UNAVAILABLE)
        self.assertEqual(by_cat["Device identification"].verdict, D.UNAVAILABLE)
        self.assertEqual(by_cat["Battery information"].verdict, D.UNAVAILABLE)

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


class DiagnosticsReportTests(unittest.TestCase):
    def test_diagnostic_summary_string(self):
        checks = [
            D.Check("", "A", D.PASS, "ok", "ok"),
        ]
        diag = D.Diagnostics(
            checks=checks,
            summary="",
            summary_verdict=D.PASS,
            summary_text="1 passing",
            summary_detail="1 passing",
            summary_explanation="All run checks passed.",
            run_time=0,
        )
        self.assertEqual(diag.summary_verdict, D.PASS)

    def test_diagnostic_list_order_is_stable(self):
        parsed_static = P.parse_static(HEALTHY_STATIC)
        info = D.build_device_info_from_parser(parsed_static, "ABC123", "USB")
        sample, _ = P.parse_live(ERENCE_SAMPLE, None)
        diag = D.build_diagnostics(True, "ABC123", "USB", None, sample, parsed_static, info)
        cats = [c.category for c in diag.checks]
        self.assertEqual(cats[0], D.CATEGORY_CONNECTION)
        self.assertEqual(cats[1], D.CATEGORY_IDENTITY)
        self.assertEqual(cats[2], D.CATEGORY_BATTERY)
        self.assertEqual(cats[3], D.CATEGORY_STORAGE)
        self.assertEqual(cats[4], D.CATEGORY_MEMORY)
        self.assertEqual(cats[5], D.CATEGORY_SYSTEM)


if __name__ == "__main__":
    unittest.main()
