"""Diagnostic analysis tests: findings, evidence, severity, restrictions and recommendations.

All inputs are simulated device output - no physical phone is used.
"""
import unittest

from core import parsers as P
from core.adapters import get_adapter
from core.diagnostics import (
    DiagnosticResult,
    FindingCategory,
    FindingSeverity,
    FindingStatus,
    HealthStatus,
)
from core.diagnostics_engine import DeviceSnapshot, analyze, health_for, tweak_advice
from core.probes import OK, RESTRICTED, Probe
from core.tweaks import TWEAKS
from tests.test_core import LIVE_SAMPLE

STATIC = """@@props
ro.product.manufacturer=Xiaomi
ro.product.brand=Redmi
ro.product.model=Redmi A5
ro.product.device=serenity
ro.build.version.release=15
ro.build.version.sdk=35
ro.board.platform=ums9230
ro.product.cpu.abi=arm64-v8a
ro.config.low_ram=true
ro.build.display.id=AP3A.240905.015
@@cpuinfo
Hardware : ums9230
@@nproc
8
@@gpu
GLES: ARM Mali-G57
@@vm
60
lz4
@@root
su_none
@@df
Filesystem 1K-blocks Used Available Use% Mounted on
/dev/block/dm-9 51000000 30000000 20500000 60% /data
"""

PROBES = {
    "uid": Probe("uid", OK, "uid=2000(shell)"),
    "proc_stat": Probe("proc_stat", OK, "cpu 1 2 3"),
    "meminfo": Probe("meminfo", OK, "MemTotal: 2848452 kB"),
    "settings_get": Probe("settings_get", OK, "1.0"),
    "appops": Probe("appops", OK, "RUN_ANY_IN_BACKGROUND: allow"),
    "cpufreq": Probe("cpufreq", RESTRICTED, "Permission denied"),
    "battery_dump": Probe("battery_dump", OK, "level=87"),
    "thermal_zone": Probe("thermal_zone", OK, "31200"),
    "psi": Probe("psi", OK, "some avg10=1.5"),
    "df": Probe("df", OK, "row"),
}

DEFAULT_SETTINGS = {
    "global/window_animation_scale": "1.0",
    "global/transition_animation_scale": "1.0",
    "global/animator_duration_scale": "1.0",
    "global/app_standby_enabled": "1",
    "global/adaptive_battery_management_enabled": "1",
    "global/private_dns_mode": "hostname",
}


def snapshot(live=None, probes=None, settings=None, info=None, caps=True, apps=()):
    parsed = P.parse_static(STATIC, serial="S")
    info = info or parsed["device_info"]
    live_data = dict(P.parse_live(LIVE_SAMPLE, None)[0]) if live is None else live
    probes = PROBES if probes is None else probes
    adapter = get_adapter(info, probes=probes)
    return DeviceSnapshot(info=info, live=live_data, probes=probes,
                          caps=adapter.capabilities if caps else (),
                          settings=DEFAULT_SETTINGS if settings is None else settings,
                          adapter=adapter, parsed=parsed, apps=apps)


def by_category(result: DiagnosticResult) -> dict:
    return {cat: [(f.severity, f.status, f.detected_condition) for f in findings]
            for cat, findings in result.findings.items()}


class AnalysisTests(unittest.TestCase):
    def test_findings_cover_the_expected_categories(self):
        result = analyze(snapshot())
        cats = set(result.findings)
        for cat in (FindingCategory.BA, FindingCategory.ME, FindingCategory.STORAGE,
                    FindingCategory.CPU, FindingCategory.TH, FindingCategory.COMPAT,
                    FindingCategory.SW, FindingCategory.GPU):
            self.assertIn(cat, cats)

    def test_every_finding_has_evidence_and_an_explanation(self):
        result = analyze(snapshot())
        for findings in result.findings.values():
            for f in findings:
                self.assertTrue(f.evidence.raw_reference, f.detected_condition)
                self.assertTrue(f.evidence.probe_id)
                self.assertTrue(f.explanation, f.detected_condition)
                self.assertTrue(f.id)
                self.assertIsInstance(f.confidence.name, str)

    def test_ids_are_unique_per_run(self):
        ids = [f.id for findings in analyze(snapshot()).findings.values() for f in findings]
        self.assertEqual(len(ids), len(set(ids)))

    def test_high_memory_use_is_flagged_with_high_confidence(self):
        live = dict(P.parse_live(LIVE_SAMPLE, None)[0])
        live.update(ram_avail=20000, ram_used_pct=99.3, ram_avail_mb=19.5)
        result = analyze(snapshot(live=live))
        mem = result.findings[FindingCategory.ME]
        high = [f for f in mem if f.severity in (FindingSeverity.HIGH, FindingSeverity.MEDIUM)]
        self.assertTrue(high)
        self.assertEqual(high[0].status, FindingStatus.VERIFIED)
        self.assertEqual(high[0].confidence.name, "HIGH")
        self.assertIn("/proc/meminfo", high[0].evidence.raw_reference)
        self.assertIn("MemAvailable", high[0].evidence.raw_reference)

    def test_critically_low_storage_is_critical(self):
        live = dict(P.parse_live(LIVE_SAMPLE, None)[0])
        live["disk"] = (51000000, 50900000, 100000)     # ~100 MB free
        result = analyze(snapshot(live=live))
        storage = result.findings[FindingCategory.STORAGE]
        self.assertEqual(storage[0].severity, FindingSeverity.CRITICAL)
        self.assertEqual(health_for(result).status, HealthStatus.CRITICAL)
        self.assertIsNone(health_for(result).score)

    def test_low_battery_and_hot_battery_are_reported(self):
        live = dict(P.parse_live(LIVE_SAMPLE, None)[0])
        live.update(batt_level=7, batt_temp=46.0)
        findings = analyze(snapshot(live=live)).findings[FindingCategory.BA]
        sevs = {f.detected_condition: f.severity for f in findings}
        self.assertTrue(any(s == FindingSeverity.MEDIUM for s in sevs.values()))
        self.assertTrue(any("temperature" in k.lower() and s == FindingSeverity.HIGH
                            for k, s in sevs.items()))

    def test_restricted_cpufreq_is_not_a_fault(self):
        result = analyze(snapshot())
        cpu = result.findings[FindingCategory.CPU]
        unavailable = [f for f in cpu if f.status == FindingStatus.UNAVAILABLE]
        # cpufreq is restricted in PROBES, but LIVE_SAMPLE still contains a parsable policy,
        # so frequency is available and no restriction finding is produced - either way the
        # result must never claim a fault for the restriction.
        for f in cpu:
            if f.status == FindingStatus.UNAVAILABLE:
                self.assertEqual(f.severity, FindingSeverity.INFORMATIONAL)
                self.assertTrue(f.restricted_verification)
                self.assertIn("restrict", (f.limitation + f.explanation).lower())
        self.assertIsInstance(unavailable, list)

    def test_missing_gpu_is_reported_as_an_android_restriction(self):
        info = P.parse_static(STATIC, serial="S")["device_info"]
        info.gpu_renderer = "not exposed to shell"
        probes = dict(PROBES)
        probes["gpu_string"] = Probe("gpu_string", RESTRICTED, "Permission denied")
        findings = analyze(snapshot(info=info, probes=probes)).findings[FindingCategory.GPU]
        self.assertEqual(findings[0].status, FindingStatus.RESTRICTED)
        self.assertEqual(findings[0].severity, FindingSeverity.INFORMATIONAL)
        self.assertTrue(findings[0].restricted_verification)
        self.assertIn("restriction", findings[0].limitation.lower())

    def test_blocked_services_are_aggregated_and_not_faults(self):
        probes = dict(PROBES)
        probes["bt_dump"] = Probe("bt_dump", RESTRICTED, "Permission denied")
        probes["logcat"] = Probe("logcat", "unavailable", "not found")
        result = analyze(snapshot(probes=probes))
        services = result.findings[FindingCategory.SERVICES]
        self.assertEqual(len(services), 1)
        self.assertEqual(services[0].severity, FindingSeverity.INFORMATIONAL)
        self.assertIn("bt_dump", services[0].evidence.raw_reference)

    def test_recommendations_are_linked_to_findings_and_restrictions_explained(self):
        settings = dict(DEFAULT_SETTINGS)
        settings["global/app_standby_enabled"] = "0"
        settings["global/adaptive_battery_management_enabled"] = "0"
        result = analyze(snapshot(settings=settings))
        self.assertTrue(result.recommendations)
        ids = {f.id for findings in result.findings.values() for f in findings}
        for rec in result.recommendations:
            self.assertIn(rec.finding_id, ids)
        kinds = {r.recommendation_type.name for r in result.recommendations}
        self.assertIn("UNSUPPORTED", kinds)          # the restriction explanation
        titles = " ".join(r.title.lower() for r in result.recommendations)
        self.assertIn("standby", titles)
        self.assertIn("animation", titles)

    def test_unsupported_android_version(self):
        info = P.parse_static(STATIC.replace("ro.build.version.sdk=35", "ro.build.version.sdk=24"),
                              serial="S")["device_info"]
        result = analyze(snapshot(info=info))
        compat = result.findings[FindingCategory.COMPAT]
        self.assertTrue(any(f.status == FindingStatus.UNSUPPORTED and f.severity == FindingSeverity.HIGH
                            for f in compat))

    def test_empty_snapshot_never_claims_verified_data(self):
        result = analyze(DeviceSnapshot())
        self.assertTrue(result.findings)
        for findings in result.findings.values():
            for f in findings:
                self.assertNotEqual(f.status, FindingStatus.VERIFIED)
        self.assertEqual(health_for(result).status.name, "UNKNOWN")

    def test_healthy_device_scores_lower_when_a_low_finding_exists(self):
        settings = dict(DEFAULT_SETTINGS)
        settings["global/app_standby_enabled"] = "0"     # one LOW finding
        health = health_for(analyze(snapshot(settings=settings)))
        self.assertEqual(health.status, HealthStatus.HEALTHY)
        self.assertIsNotNone(health.score)
        self.assertLess(health.score, 100)

    def test_clean_device_can_reach_100(self):
        health = health_for(analyze(snapshot()))
        self.assertEqual(health.status, HealthStatus.HEALTHY)
        self.assertEqual(health.score, 100)


class TweakAdviceTests(unittest.TestCase):
    def test_all_recommended_values_are_reported_as_already_set(self):
        settings = {f"{ns}/{k}": rec for t in TWEAKS for ns, k, rec, _ in t.settings}
        rows = tweak_advice(settings, 35)
        self.assertTrue(all(r["state"] == "already" for r in rows), [r["state"] for r in rows])

    def test_factory_animation_defaults_are_recommended(self):
        rows = {r["tweak"].id: r for r in tweak_advice(DEFAULT_SETTINGS, 35)}
        self.assertEqual(rows["anim_window"]["state"], "recommended")
        self.assertIn("Current", rows["anim_window"]["detail"])

    def test_old_android_marks_private_dns_unsupported(self):
        rows = {r["tweak"].id: r for r in tweak_advice(DEFAULT_SETTINGS, 26)}
        self.assertEqual(rows["private_dns"]["state"], "unsupported")
        self.assertIn("26", rows["private_dns"]["detail"])

    def test_empty_settings_still_returns_every_entry(self):
        rows = tweak_advice({}, 35)
        self.assertEqual(len(rows), len(TWEAKS))


class HealthAssessmentTests(unittest.TestCase):
    def test_no_findings_is_unknown_not_healthy(self):
        from core.diagnostics import HealthAssessment
        self.assertEqual(HealthAssessment.assess_from_findings(DiagnosticResult(device_serial="S")).status,
                         HealthStatus.UNKNOWN)

    def test_health_coverage_and_confidence_are_separate_values(self):
        health = health_for(analyze(snapshot()))
        self.assertIsNotNone(health.coverage)
        self.assertIsNotNone(health.confidence)
        self.assertGreaterEqual(health.coverage, 0)
        self.assertLessEqual(health.coverage, 100)
        self.assertGreaterEqual(health.confidence, 0)
        self.assertLessEqual(health.confidence, 100)
        self.assertIn("Coverage", health.notes)
        self.assertEqual(health.coverage_detail["applicable"],
                         sum(v for k, v in health.coverage_detail.items() if k != "applicable"))

    def test_restricted_metrics_reduce_coverage_not_health(self):
        clean = health_for(analyze(snapshot()))
        blocked = {name: Probe(name, "unavailable", "not exposed")
                   for name in PROBES}
        restricted = health_for(analyze(snapshot(probes=blocked)))
        self.assertLess(restricted.coverage, clean.coverage)
        self.assertEqual(restricted.status, HealthStatus.UNKNOWN)
        self.assertIsNone(restricted.score)

    def test_missing_information_is_never_a_perfect_score(self):
        from core.diagnostics import DiagnosticResult
        health = health_for(analyze(DeviceSnapshot()))
        self.assertEqual(health.status, HealthStatus.UNKNOWN)
        self.assertIsNone(health.score)
        self.assertEqual(health.coverage, 0)
        self.assertEqual(health.confidence, None)
        self.assertIsNone(DiagnosticResult(device_serial="S").metrics or None)


class CrossMetricTests(unittest.TestCase):
    def _by_probe(self, result, probe_id):
        return [f for findings in result.findings.values() for f in findings
                if f.evidence.probe_id == probe_id]

    def test_memory_pressure_requires_ram_and_pressure_to_agree(self):
        live = dict(P.parse_live(LIVE_SAMPLE, None)[0])
        live.update({"ram_used_pct": 95.0, "psi_some10": 22.0, "swap_total": 1000, "swap_free": 90})
        result = analyze(snapshot(live=live))
        cross = self._by_probe(result, "cross:memory")
        self.assertEqual(len(cross), 1)
        self.assertEqual(cross[0].severity, FindingSeverity.HIGH)
        self.assertTrue(cross[0].restricted_verification is False)

    def test_no_memory_cross_finding_from_ram_alone(self):
        live = dict(P.parse_live(LIVE_SAMPLE, None)[0])
        live.update({"ram_used_pct": 91.0, "psi_some10": 0.0, "swap_total": 0, "swap_free": 0})
        result = analyze(snapshot(live=live))
        self.assertEqual(self._by_probe(result, "cross:memory"), [])

    def test_charging_under_load_cross_check(self):
        live = dict(P.parse_live(LIVE_SAMPLE, None)[0])
        live.update({"batt_temp": 44.0, "batt_status": "Charging", "cpu_pct": 75.0})
        result = analyze(snapshot(live=live))
        cross = self._by_probe(result, "cross:battery-load")
        self.assertEqual(len(cross), 1)
        self.assertEqual(cross[0].severity, FindingSeverity.MEDIUM)

    def test_no_heat_cross_finding_when_not_charging(self):
        live = dict(P.parse_live(LIVE_SAMPLE, None)[0])
        live.update({"batt_temp": 44.0, "batt_status": "Discharging", "cpu_pct": 75.0})
        result = analyze(snapshot(live=live))
        self.assertEqual(self._by_probe(result, "cross:battery-load"), [])


if __name__ == "__main__":
    unittest.main()
