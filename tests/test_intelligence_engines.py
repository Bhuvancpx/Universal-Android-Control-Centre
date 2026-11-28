"""Tests for the Phase 2 intelligence stack.

Every device input is simulated (the engines are pure), so no phone and no ADB is used. UI tests
run offscreen with the project design system applied, like the other UI suites.
"""
import json
import os
import tempfile
import types
import unittest
from dataclasses import replace
from datetime import date
from types import SimpleNamespace
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core import optimization_intel
from core import parsers as P
from core.capability_registry import (
    CapabilityStatus,
    SPECS,
    _status_from_probes,
    build_registry,
)
from core.device import DeviceInfo
from core.device_profile import (
    PROFILE_SECTIONS,
    Provenance,
    android_go_state,
    build_profile,
    security_patch_age_days,
    soc_provenance,
)
from core.diagnostics import FindingSeverity
from core.tweaks import Tweak
from core.diagnostic_reasoning import (
    compare_history,
    detect_contradictions,
    group_root_causes,
    reason,
)
from core.diagnostics import DiagnosticResult
from core.diagnostics_engine import analyze
from core.explanations import explain_correlation, explain_finding, explain_result
from core.insights import generate
from core.intelligence import DeviceIntelligence
from core.manufacturer_intel import identify
from core.optimization_intel import RiskClass, build_recommendations
from core.probes import FAILED, OK, RESTRICTED, UNAVAILABLE, Probe
from core.report import build_report, render_html, render_txt
from tests.test_core import LIVE_SAMPLE
from tests.test_diagnostics_engine import DEFAULT_SETTINGS, STATIC, snapshot

_QT_APP = None


def qapp():
    global _QT_APP
    from PySide6.QtWidgets import QApplication
    _QT_APP = QApplication.instance() or _QT_APP or QApplication([])
    return _QT_APP


def pump(app, seconds: float):
    import time
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


def live(**overrides):
    data = dict(P.parse_live(LIVE_SAMPLE, None)[0])
    data.update(overrides)
    return data


def stress_snapshot():
    """A device whose measurements genuinely agree on several problems."""
    device = snapshot(live=live(ram_used_pct=96.0, psi_some10=25.0, cpu_pct=80.0,
                                batt_status="Discharging", batt_temp=43.0,
                                disk=(51000000, 49500000, 300000), zone_max=52.0,
                                thermal_status=3))
    return replace(device, net={"rssi": -78, "ping": {"loss": 25, "avg": 220}})


def stress_intel(history=None):
    device = stress_snapshot()
    result = analyze(device)
    return DeviceIntelligence.build(result=result, snap=device, adapter=device.adapter,
                                    history=history, settings={}, sdk=35)


# ---------------------------------------------------------------------------
# Structured device profile
# ---------------------------------------------------------------------------

class DeviceProfileTests(unittest.TestCase):
    def setUp(self):
        self.device = snapshot()
        self.profile = build_profile(self.device.info, self.device.live, self.device.parsed)

    def test_every_required_section_is_present(self):
        for name in ("Identity", "Software", "CPU", "GPU", "Memory", "Storage", "Display",
                     "Battery", "Thermal"):
            self.assertIn(name, PROFILE_SECTIONS)
            self.assertTrue(self.profile.section(name), name)

    def test_reported_fields_carry_reported_provenance(self):
        field = self.profile.get("model")
        self.assertEqual(field.value, "Redmi A5")
        self.assertIs(field.provenance, Provenance.REPORTED)
        self.assertIn("ro.product.model", field.source)

    def test_live_measurements_are_observed(self):
        for key in ("ram_used_pct", "storage_free", "battery_level", "hottest_zone"):
            self.assertIs(self.profile.get(key).provenance, Provenance.OBSERVED, key)

    def test_missing_values_are_never_labelled_reported(self):
        for key in ("build_fingerprint", "security_patch", "display_resolution"):
            field = self.profile.get(key)
            self.assertFalse(field.available, key)
            self.assertIn(field.provenance, (Provenance.UNKNOWN, Provenance.UNAVAILABLE), key)
            self.assertEqual(field.display, "unknown")

    def test_display_is_reported_when_wm_reports_it(self):
        parsed = P.parse_static(STATIC + "@@display\nPhysical size: 720x1600\n"
                                "Physical density: 320\n", serial="S")
        profile = build_profile(parsed["device_info"], {}, parsed)
        self.assertEqual(profile.get("display_resolution").value, "720x1600 px")
        self.assertIs(profile.get("display_resolution").provenance, Provenance.REPORTED)
        self.assertEqual(profile.get("display_density").value, "320 dpi")

    def test_blocked_gpu_is_unavailable_not_guessed(self):
        info = replace(self.device.info, gpu_renderer="not exposed to shell")
        profile = build_profile(info, {}, {})
        self.assertIs(profile.get("gpu_renderer").provenance, Provenance.UNAVAILABLE)
        self.assertIn("SurfaceFlinger", profile.get("gpu_renderer").note)

    def test_unavailable_thermal_service_is_explicit(self):
        profile = build_profile(self.device.info, live(thermal_status=None), {})
        self.assertIs(profile.get("thermal_status").provenance, Provenance.UNAVAILABLE)

    def test_missing_input_builds_an_unknown_profile(self):
        profile = build_profile(None, {}, {})
        self.assertEqual(profile.coverage_pct, 0)
        self.assertTrue(profile.missing())
        self.assertTrue(all(f.provenance in (Provenance.UNKNOWN, Provenance.UNAVAILABLE)
                            for f in profile.fields.values()))

    def test_coverage_and_serialisation(self):
        payload = self.profile.to_dict()
        json.dumps(payload)
        self.assertEqual(payload["serial"], "S")
        self.assertGreater(payload["coverage_pct"], 50)
        self.assertEqual(sum(payload["provenance_counts"].values()),
                         len(self.profile.fields))
        self.assertIn("Identity", payload["sections"])

    def test_security_patch_age_is_parsed_not_guessed(self):
        self.assertEqual(security_patch_age_days("2024-01-01", today=date(2026, 1, 1)), 731)
        self.assertIsNone(security_patch_age_days("not-a-date"))
        self.assertIsNone(security_patch_age_days(None))


# ---------------------------------------------------------------------------
# Capability registry
# ---------------------------------------------------------------------------

class CapabilityRegistryTests(unittest.TestCase):
    def test_every_probe_capability_has_a_spec(self):
        ids = [spec.id for spec in SPECS]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertGreaterEqual(len(ids), 18)

    def test_all_probes_ok_is_supported(self):
        probes = {"proc_stat": Probe("proc_stat", OK, "cpu 1"), "meminfo": Probe("meminfo", OK, "MemTotal")}
        registry = build_registry(probes=probes)
        self.assertIs(registry.get("cpu_telemetry").status, CapabilityStatus.SUPPORTED)
        self.assertIs(registry.get("memory_telemetry").status, CapabilityStatus.SUPPORTED)

    def test_no_probe_is_not_tested_never_supported(self):
        registry = build_registry(probes={})
        self.assertEqual(registry.supported, 0)
        self.assertEqual(registry.count(CapabilityStatus.NOT_TESTED), len(registry.records))
        self.assertEqual(registry.coverage_pct, 0)
        self.assertIs(registry.get("cpu_telemetry").status, CapabilityStatus.NOT_TESTED)

    def test_restricted_probe_is_reported_as_restricted(self):
        registry = build_registry(probes={"cpufreq": Probe("cpufreq", RESTRICTED, "Permission denied")})
        record = registry.get("cpu_frequency")
        self.assertIs(record.status, CapabilityStatus.RESTRICTED)
        self.assertIn("restricted", record.evidence)

    def test_missing_tool_is_unavailable(self):
        registry = build_registry(probes={"psi": Probe("psi", UNAVAILABLE, "No such file")})
        self.assertIs(registry.get("memory_pressure").status, CapabilityStatus.UNAVAILABLE)

    def test_failed_probe_is_unknown_not_unavailable(self):
        registry = build_registry(probes={"meminfo": Probe("meminfo", FAILED, "boom")})
        self.assertIs(registry.get("memory_telemetry").status, CapabilityStatus.UNKNOWN)

    def test_two_probe_capability_is_partial_when_one_works(self):
        registry = build_registry(probes={"audio_flinger": Probe("audio_flinger", OK, "x"),
                                          "audio_policy": Probe("audio_policy", RESTRICTED, "denied")})
        self.assertIs(registry.get("audio_stack").status, CapabilityStatus.PARTIALLY_SUPPORTED)

    def test_default_snapshot_builds_from_real_probe_results(self):
        registry = build_registry(snapshot())
        self.assertGreater(registry.supported, 0)
        self.assertIs(registry.get("cpu_frequency").status, CapabilityStatus.RESTRICTED)
        self.assertTrue(registry.matrix_rows())
        self.assertGreaterEqual(len(registry.records), len(SPECS))

    def test_adapter_capabilities_are_folded_in(self):
        registry = build_registry(snapshot())
        self.assertTrue(any(r.source == "adapter" for r in registry.records))
        self.assertEqual(sum(registry.counts().values()), len(registry.records))

    def test_serialisation_is_json_safe(self):
        registry = build_registry(snapshot())
        payload = json.loads(json.dumps(registry.to_dict()))
        self.assertIn("records", payload)
        self.assertEqual(payload["counts"]["SUPPORTED"], registry.supported)


# ---------------------------------------------------------------------------
# Manufacturer intelligence
# ---------------------------------------------------------------------------

class ManufacturerIntelligenceTests(unittest.TestCase):
    def test_brand_selects_the_profile(self):
        device = snapshot()
        info = replace(device.info, manufacturer="Samsung", brand="samsung", props={})
        intel = identify(info, None)
        self.assertEqual(intel.id, "samsung")
        self.assertFalse(intel.is_generic)
        self.assertTrue(intel.restrictions)

    def test_adapter_identity_is_evidence(self):
        device = snapshot()
        intel = identify(device.info, device.adapter)
        self.assertEqual(intel.id, "xiaomi")
        self.assertIn("adapter", intel.matched_by)

    def test_oem_property_detects_without_brand(self):
        from core.device import DeviceInfo
        info = DeviceInfo(manufacturer="Unknown", brand="Unknown",
                          props={"ro.nothing.os.version": "3.0"})
        intel = identify(info, None)
        self.assertEqual(intel.id, "nothing")
        self.assertIn("ro.nothing.os.version", intel.oem_signals)

    def test_unknown_manufacturer_falls_back_to_generic(self):
        from core.device import DeviceInfo
        intel = identify(DeviceInfo(manufacturer="Acme", brand="Acme", props={}), None)
        self.assertTrue(intel.is_generic)
        self.assertEqual(intel.id, "generic")
        self.assertIn("No manufacturer-specific behaviour", intel.restrictions[0])

    def test_guidance_is_testable_and_serialisable(self):
        intel = identify(snapshot().info, snapshot().adapter)
        self.assertTrue(intel.guidance)
        payload = json.loads(json.dumps(intel.to_dict()))
        self.assertEqual(payload["id"], "xiaomi")
        self.assertTrue(payload["restrictions"])


# ---------------------------------------------------------------------------
# Diagnostic reasoning
# ---------------------------------------------------------------------------

class ContradictionTests(unittest.TestCase):
    def test_high_ram_without_pressure_is_reported_as_contradiction(self):
        device = snapshot(live=live(ram_used_pct=96.0, psi_some10=1.2))
        contradictions = detect_contradictions(analyze(device), device)
        self.assertEqual([c.id for c in contradictions], ["ram_without_pressure"])

    def test_missing_pressure_cannot_contradict(self):
        device = snapshot(live=live(ram_used_pct=96.0, psi_some10=None))
        self.assertFalse([c for c in detect_contradictions(analyze(device), device)
                          if c.id == "ram_without_pressure"])

    def test_warm_zone_with_no_thermal_pressure_contradicts(self):
        device = snapshot(live=live(zone_max=50.0, thermal_status=0))
        ids = [c.id for c in detect_contradictions(analyze(device), device)]
        self.assertIn("heat_without_thermal_pressure", ids)

    def test_discharging_while_powered_contradicts(self):
        device = snapshot(live=live(batt_status="Discharging", powered=["AC"]))
        ids = [c.id for c in detect_contradictions(analyze(device), device)]
        self.assertIn("battery_state_vs_power", ids)

    def test_inconsistent_disk_accounting_is_flagged(self):
        device = snapshot(live=live(disk=(1000, 800, 100)))
        ids = [c.id for c in detect_contradictions(analyze(device), device)]
        self.assertIn("disk_accounting", ids)

    def test_consistent_values_produce_nothing(self):
        device = snapshot()
        self.assertEqual(detect_contradictions(analyze(device), device), ())

    def test_missing_result_is_safe(self):
        self.assertEqual(detect_contradictions(None, None), ())


class RootCauseTests(unittest.TestCase):
    def test_shared_probe_groups_correlations(self):
        intel = stress_intel()
        rules = {c.rule_id for c in intel.reasoning.correlations.correlations}
        self.assertIn("thermal_throttling", rules)
        self.assertIn("battery_consumption", rules)
        group = next(g for g in intel.reasoning.root_causes if g.id == "shared:proc_stat")
        self.assertIn("thermal_throttling", group.rule_ids)
        self.assertIn("battery_consumption", group.rule_ids)

    def test_a_single_correlation_is_not_a_group(self):
        device = snapshot(live=live(ram_used_pct=96.0, psi_some10=25.0))
        report = reason(analyze(device), device)
        self.assertEqual(report.root_causes, ())


class HistoryComparisonTests(unittest.TestCase):
    def _sessions(self):
        return [
            {"saved_at": "2026-11-20T10:00:00+00:00",
             "metrics": {"ram_used_pct": 80, "storage_free_gb": 5.0},
             "result": {"timestamp": "2026-11-20T10:00:00+00:00", "findings": {}},
             "health": {"score": 50, "coverage": 70},
             "correlations": {"correlations": [{"rule_id": "memory_pressure"}]}},
            {"saved_at": "2026-11-18T10:00:00+00:00",
             "metrics": {"ram_used_pct": 70, "storage_free_gb": 6.0},
             "result": {"timestamp": "2026-11-18T10:00:00+00:00", "findings": {}},
             "health": {"score": 60, "coverage": 60},
             "correlations": {"correlations": [{"rule_id": "storage_constraints"}]}},
        ]

    def test_two_sessions_produce_metric_deltas(self):
        comparison = compare_history(self._sessions())
        self.assertTrue(comparison.compared)
        self.assertEqual(comparison.metric_deltas["ram_used_pct"]["delta"], 10.0)
        self.assertEqual(comparison.metric_deltas["storage_free_gb"]["delta"], -1.0)
        self.assertEqual(comparison.summary_deltas["score"]["delta"], -10)

    def test_rule_changes_are_reported(self):
        comparison = compare_history(self._sessions())
        self.assertEqual(comparison.new_rules, ("memory_pressure",))
        self.assertEqual(comparison.resolved_rules, ("storage_constraints",))

    def test_one_session_is_not_a_trend(self):
        comparison = compare_history(self._sessions()[:1])
        self.assertFalse(comparison.compared)
        self.assertIn("at least two", comparison.notes)

    def test_missing_metrics_are_skipped(self):
        sessions = self._sessions()
        sessions[0]["metrics"].pop("ram_used_pct")
        self.assertNotIn("ram_used_pct", compare_history(sessions).metric_deltas)

    def test_reason_end_to_end_carries_history_and_contradictions(self):
        report = reason(None, None, history=self._sessions())
        self.assertFalse(report.has_data)
        self.assertTrue(report.history.compared)
        self.assertIn("No diagnostic result", report.correlations.notes)
        payload = json.loads(json.dumps(report.to_dict()))
        self.assertIn("history", payload)


# ---------------------------------------------------------------------------
# Explanations
# ---------------------------------------------------------------------------

class ExplanationTests(unittest.TestCase):
    def setUp(self):
        self.device = stress_snapshot()
        self.result = analyze(self.device)
        self.report = reason(self.result, self.device)
        self.explanations = explain_result(self.result, self.report)

    def test_every_finding_and_correlation_is_explained_once(self):
        findings = sum(len(v) for v in self.result.findings.values())
        self.assertEqual(len(self.explanations), findings + len(self.report.findings))
        self.assertEqual(len({e.id for e in self.explanations}), len(self.explanations))

    def test_explanation_answers_the_six_questions(self):
        finding = next(f for v in self.result.findings.values() for f in v)
        explanation = explain_finding(finding)
        self.assertTrue(explanation.what_happened)
        self.assertTrue(explanation.why_it_matters)
        self.assertTrue(explanation.evidence)
        self.assertTrue(explanation.confidence)
        self.assertTrue(explanation.severity)
        self.assertTrue(explanation.next_steps)

    def test_correlation_explanation_lists_missing_evidence(self):
        correlation = self.report.findings[0]
        explanation = explain_correlation(correlation)
        self.assertEqual(explanation.kind, "correlation")
        self.assertIn("not proof", explanation.why_it_matters)
        self.assertTrue(explanation.unknown)
        self.assertTrue(explanation.evidence)

    def test_limitation_becomes_unknown_not_omitted(self):
        finding = next(f for v in self.result.findings.values() for f in v if f.limitation)
        self.assertIn(finding.limitation, explain_finding(finding).unknown)

    def test_empty_input_yields_no_explanations(self):
        self.assertEqual(explain_result(None, None), ())


# ---------------------------------------------------------------------------
# Insights engine
# ---------------------------------------------------------------------------

class InsightTests(unittest.TestCase):
    def test_no_data_reports_that_nothing_can_be_derived(self):
        report = generate()
        self.assertEqual(report.insights, ())
        self.assertIn("No insights could be derived", report.notes)

    def test_default_snapshot_produces_profile_and_go_insights(self):
        intel = DeviceIntelligence.build(result=analyze(snapshot()), snap=snapshot(),
                                         settings=DEFAULT_SETTINGS, sdk=35)
        ids = [i.id for i in intel.insights.insights]
        self.assertIn("go_edition_profile", ids)
        self.assertIn("profile_coverage", ids)
        self.assertIn("manufacturer:xiaomi", ids)

    def test_low_coverage_is_not_described_as_faulty(self):
        intel = DeviceIntelligence.build(snap=snapshot())
        insight = next(i for i in intel.insights.insights if i.id == "capability_coverage")
        self.assertIn("capabilities", insight.summary.lower())
        self.assertTrue(insight.evidence)

    def test_old_security_patch_is_flagged_with_its_date(self):
        device = snapshot()
        device.info.props["ro.build.version.security_patch"] = "2020-01-01"
        intel = DeviceIntelligence.build(snap=device)
        insight = next(i for i in intel.insights.insights if i.id == "security_patch_age")
        self.assertEqual(insight.priority, "HIGH")
        self.assertIn("2020-01-01", insight.evidence[0])

    def test_recent_security_patch_is_not_flagged(self):
        from datetime import datetime, timezone
        device = snapshot()
        device.info.props["ro.build.version.security_patch"] = datetime.now(
            timezone.utc).date().isoformat()
        intel = DeviceIntelligence.build(snap=device)
        self.assertNotIn("security_patch_age", [i.id for i in intel.insights.insights])

    def test_findings_and_correlations_become_prioritised_insights(self):
        intel = stress_intel()
        priorities = [i.priority for i in intel.insights.insights]
        self.assertIn("CRITICAL", priorities)
        self.assertEqual(priorities, sorted(priorities, key=lambda p: {
            "CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3, "INFORMATIONAL": 4}[p]))
        self.assertTrue(any(i.id.startswith("correlation:") for i in intel.insights.insights))

    def test_recurring_findings_come_from_history(self):
        session = {"saved_at": "2026-11-20T10:00:00+00:00",
                   "metrics": {},
                   "result": {"timestamp": "2026-11-20T10:00:00+00:00",
                              "findings": {"ME": [
                                  {"detected_condition": "RAM high",
                                   "severity": "HIGH", "category": "ME"}]}}}
        history = [session, dict(session), dict(session)]
        report = generate(history=history)
        ids = [i.id for i in report.insights]
        self.assertTrue(any(i.startswith("recurring:") for i in ids), ids)

    def test_insights_serialise(self):
        intel = stress_intel()
        payload = json.loads(json.dumps(intel.insights.to_dict()))
        self.assertTrue(payload["insights"])
        self.assertIn("engines", payload)


# ---------------------------------------------------------------------------
# Optimization intelligence
# ---------------------------------------------------------------------------

class OptimizationIntelligenceTests(unittest.TestCase):
    def test_tweaks_are_mapped_to_risk_classes(self):
        report = build_recommendations(settings=DEFAULT_SETTINGS, sdk=35)
        by_id = {r.id: r for r in report.recommendations}
        self.assertIs(by_id["tweak:anim_window"].risk, RiskClass.SAFE)
        self.assertIs(by_id["tweak:private_dns"].risk, RiskClass.MODERATE)

    def test_every_recommendation_is_fully_structured(self):
        report = build_recommendations(settings=DEFAULT_SETTINGS, sdk=35)
        self.assertTrue(report.recommendations)
        for rec in report.recommendations:
            self.assertTrue(rec.title)
            self.assertTrue(rec.evidence)
            self.assertTrue(rec.expected_benefit)
            self.assertTrue(rec.potential_drawback)
            self.assertTrue(rec.compatibility)
            self.assertIsInstance(rec.risk, RiskClass)
            self.assertTrue(rec.requires_permission)
            self.assertTrue(rec.requires_confirmation or rec.action_kind == "manual")

    def test_setting_changes_always_require_confirmation(self):
        report = build_recommendations(settings=DEFAULT_SETTINGS, sdk=35)
        for rec in report.recommendations:
            if rec.action_kind == "setting":
                self.assertTrue(rec.requires_confirmation, rec.id)
                self.assertTrue(rec.reversible, rec.id)

    def test_unsupported_android_versions_are_not_recommended(self):
        report = build_recommendations(settings=DEFAULT_SETTINGS, sdk=20)
        ids = {r.id for r in report.recommendations}
        self.assertNotIn("tweak:private_dns", ids)
        self.assertNotIn("tweak:app_standby", ids)
        self.assertIn("tweak:anim_window", ids)

    def test_values_already_at_recommended_are_not_recommended(self):
        settings = dict(DEFAULT_SETTINGS)
        for key in ("window_animation_scale", "transition_animation_scale",
                    "animator_duration_scale"):
            settings[f"global/{key}"] = "0.5"
        ids = {r.id for r in build_recommendations(settings=settings, sdk=35).recommendations}
        self.assertNotIn("tweak:anim_window", ids)
        self.assertNotIn("tweak:anim_animator", ids)

    def test_findings_produce_evidence_based_recommendations(self):
        device = stress_snapshot()
        result = analyze(device)
        report = build_recommendations(settings={}, sdk=35, result=result)
        finding_recs = [r for r in report.recommendations if r.id.startswith("finding:")]
        self.assertTrue(finding_recs)
        self.assertTrue(any(r.risk is RiskClass.MODERATE for r in finding_recs))

    def test_no_root_or_destructive_action_is_ever_proposed(self):
        intel = stress_intel()
        forbidden = ("root", "su ", "rm -rf", "format", "wipe", "factory reset")
        for rec in intel.optimization.recommendations:
            text = " ".join((rec.title, rec.requires_permission,
                             rec.expected_benefit)).lower()
            for word in forbidden:
                self.assertNotIn(word, text, rec.id)
            self.assertNotIn("bypass", text, rec.id)

    def test_finding_and_correlation_insights_are_not_duplicated(self):
        intel = stress_intel()
        ids = [r.id for r in intel.optimization.recommendations]
        finding_ids = {i for i in ids if i.startswith("finding:")}
        for rec_id in ids:
            if rec_id.startswith("insight:finding:"):
                # Restated only when no finding recommendation covers the same finding.
                self.assertNotIn(rec_id[len("insight:"):], finding_ids, rec_id)
        # Relationships are reported on the Intelligence page, never as optimization actions.
        self.assertFalse([i for i in ids if i.startswith("insight:correlation:")])
        self.assertEqual(len(ids), len(set(ids)))

    def test_report_serialises_with_counts(self):
        report = build_recommendations(settings=DEFAULT_SETTINGS, sdk=35)
        payload = json.loads(json.dumps(report.to_dict()))
        self.assertEqual(sum(payload["counts"].values()), len(payload["recommendations"]))


# ---------------------------------------------------------------------------
# Aggregate intelligence
# ---------------------------------------------------------------------------

class DeviceIntelligenceTests(unittest.TestCase):
    def test_empty_build_stays_truthful(self):
        intel = DeviceIntelligence.build()
        self.assertFalse(intel.has_result)
        self.assertEqual(intel.insight_count, 0)
        self.assertTrue(intel.notes)
        self.assertIn("No diagnostic result", intel.notes)

    def test_build_returns_every_engine(self):
        intel = stress_intel()
        self.assertIsNotNone(intel.profile)
        self.assertIsNotNone(intel.capabilities)
        self.assertIsNotNone(intel.manufacturer)
        self.assertIsNotNone(intel.reasoning)
        self.assertIsNotNone(intel.insights)
        self.assertIsNotNone(intel.optimization)
        self.assertTrue(intel.explanations)
        self.assertTrue(intel.has_result)

    def test_malformed_snapshot_does_not_raise(self):
        intel = DeviceIntelligence.build(result=None, snap=object())
        self.assertIsInstance(intel, DeviceIntelligence)

    def test_payload_is_json_serialisable(self):
        payload = json.loads(json.dumps(stress_intel().to_dict()))
        for key in ("device_profile", "capabilities", "manufacturer", "reasoning",
                    "insights", "optimization", "explanations"):
            self.assertIn(key, payload)


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------

class ReportIntelligenceTests(unittest.TestCase):
    def setUp(self):
        device = stress_snapshot()
        result = analyze(device)
        self.intel = DeviceIntelligence.build(result=result, snap=device,
                                              adapter=device.adapter, settings={}, sdk=35)
        self.report = build_report(device.info, result, device.live, [], device.adapter,
                                   device.caps, intelligence=self.intel)

    def test_required_sections_exist(self):
        for key in ("executive_summary", "device_profile", "capability_matrix", "correlations",
                    "contradictions", "root_causes", "historical_comparison", "explanations",
                    "insights", "optimization_intelligence", "missing_evidence"):
            self.assertIn(key, self.report)
        self.assertTrue(self.report["executive_summary"]["key_points"])
        self.assertTrue(self.report["executive_summary"]["not_a_diagnosis"])

    def test_report_is_json_serialisable_and_keeps_old_sections(self):
        payload = json.loads(json.dumps(self.report))
        for key in ("device", "android", "hardware", "health", "findings", "recommendations",
                    "restricted_and_unavailable", "metrics", "limitations"):
            self.assertIn(key, payload)

    def test_txt_includes_the_new_sections(self):
        txt = render_txt(self.report)
        for section in ("EXECUTIVE SUMMARY", "DEVICE PROFILE (with provenance)",
                        "CAPABILITY MATRIX", "CORRELATIONS", "DEVICE INSIGHTS",
                        "OPTIMIZATION INTELLIGENCE", "MISSING EVIDENCE",
                        "HISTORICAL COMPARISON"):
            self.assertIn(section, txt)
        self.assertIn("Redmi A5", txt)

    def test_html_includes_the_new_sections(self):
        html = render_html(self.report)
        for heading in ("<h2>Device profile (with provenance)</h2>", "<h2>Capability matrix</h2>",
                        "<h2>Correlations</h2>", "<h2>Device insights</h2>",
                        "<h2>Optimization intelligence</h2>", "<h2>Missing evidence</h2>"):
            self.assertIn(heading, html)
        self.assertIn("</html>", html)

    def test_report_without_intelligence_builds_its_own(self):
        device = snapshot()
        result = analyze(device)
        report = build_report(device.info, result, device.live, [])
        self.assertEqual(report["device_profile"]["fields"]["model"]["value"], "Redmi A5")
        self.assertIsNotNone(report["capability_matrix"])


# ---------------------------------------------------------------------------
# UI integration
# ---------------------------------------------------------------------------

class IntelligenceUiTests(unittest.TestCase):
    def setUp(self):
        self.app = qapp()
        self.intel = stress_intel()

    def _page(self, page):
        """Own a page for this test only, and destroy it when the test ends."""
        from tests.qt_lifecycle import release_window
        self.addCleanup(release_window, page, self.app)
        return page

    def test_intelligence_page_shows_insights_and_capabilities(self):
        from ui.pages.intelligence_page import IntelligencePage
        page = self._page(IntelligencePage())
        page.set_intelligence(self.intel)
        self.assertIs(page.intelligence(), self.intel)
        self.assertEqual(page.c_insights.value.text(), str(len(self.intel.insights.insights)))
        self.assertGreater(page.cap_table.rowCount(), 0)
        self.assertIn("Xiaomi", page.mfr_body.text())
        self.assertIn("Profile coverage", page.profile_body.text())
        page.reset()
        self.assertIsNone(page.intelligence())
        self.assertEqual(page.cap_table.rowCount(), 0)

    def test_device_page_profile_tab_uses_provenance(self):
        from ui.pages.device_info import DeviceInfoPage
        page = self._page(DeviceInfoPage())
        page.set_intelligence(self.intel)
        rows = {(page.t_profile.item(r, 0).text(), page.t_profile.item(r, 2).text())
                for r in range(page.t_profile.rowCount())}
        self.assertTrue(any("Model" in field and "Reported" in prov for field, prov in rows), rows)
        self.assertTrue(any("Observed" in prov for _field, prov in rows), rows)

    def test_dashboard_shows_the_insight_summary(self):
        from ui.pages.dashboard import DashboardPage
        page = self._page(DashboardPage())
        page.update_intelligence(None)
        self.assertIn("Run diagnostics", page.intel_summary.text())
        page.update_intelligence(self.intel)
        self.assertIn("insight", page.intel_badge.full_text())
        self.assertIn("Capabilities:", page.intel_summary.text())
        page.update_intelligence(None)
        self.assertIn("no analysis", page.intel_badge.full_text())

    def test_optimization_page_shows_risk_classes(self):
        from ui.pages.optimize_page import OptimizePage
        page = self._page(OptimizePage(None))
        page.set_intelligence(self.intel.optimization)
        self.assertGreater(page.intel_table.rowCount(), 0)
        risks = {page.intel_table.item(r, 0).text()
                 for r in range(page.intel_table.rowCount())}
        self.assertTrue(risks & {"SAFE", "LOW", "MODERATE", "RESTRICTED"}, risks)
        self.assertIn("recommendation", page.intel_badge.full_text())


class MainWindowIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.app = qapp()
        self.tmp = tempfile.TemporaryDirectory()
        self.appdata = mock.patch.dict(os.environ, {"APPDATA": self.tmp.name})
        self.appdata.start()
        from core.store import Store
        from tests.test_ui_smoke import UiFakeAdb
        from ui.main_window import MainWindow
        self.store = Store(Path(self.tmp.name) / "state")
        self.win = MainWindow(UiFakeAdb(), self.store)

    def tearDown(self):
        # deleteLater() only queues destruction for an event loop, and
        # processEvents() does not deliver DeferredDelete, so the window used to
        # survive the whole run; destroy it here instead.
        from tests.qt_lifecycle import release_window
        win, self.win = self.win, None
        release_window(win, self.app)
        # MainWindow also builds an unparented ConnectivityPage (never added to its layout).
        release_window(getattr(win, "connect_page", None), self.app)
        self.appdata.stop()
        self.tmp.cleanup()

    def _run(self):
        self.win.on_static(P.parse_static(STATIC, serial="S"))
        self.win.run_diagnostics()
        for _ in range(120):
            pump(self.app, 0.1)
            if self.win.diag_result is not None:
                return
        self.fail("diagnostics did not finish")

    def test_diagnostics_publish_intelligence_to_every_page(self):
        self._run()
        self.assertIsNotNone(self.win.intelligence)
        self.assertIsNotNone(self.win.intelligence.profile)
        self.assertIn("insight", self.win.dashboard.intel_badge.full_text())
        self.assertGreater(self.win.device_page.t_profile.rowCount(), 0)
        self.assertGreater(self.win.opt_page.intel_table.rowCount(), 0)
        self.assertTrue(self.win.report_page.intel_summary.text())

    def test_refresh_rebuilds_without_reading_the_device(self):
        self._run()
        with mock.patch.object(self.win.adb, "_run", side_effect=AssertionError("ADB used")):
            self.win.refresh_intelligence()
        self.assertIn("insight", self.win.statusBar().currentMessage())

    def test_saved_session_carries_correlations_for_history(self):
        self._run()
        sessions = list((Path(self.store.dir) / "diagnostics" / "S").glob("session_*.json"))
        self.assertTrue(sessions)
        payload = json.loads(sessions[0].read_text(encoding="utf-8"))
        self.assertIn("correlations", payload)

    def test_report_uses_the_intelligence_payload(self):
        self._run()
        self.win.generate_report("json")
        files = sorted((Path(self.store.dir) / "reports").glob("diagnostic_*.json"))
        self.assertTrue(files)
        payload = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertIn("device_profile", payload)
        self.assertIn("capability_matrix", payload)
        self.assertIn("executive_summary", payload)

    def test_device_switch_clears_intelligence_everywhere(self):
        self._run()
        self.win._reset_device_views()
        self.assertIsNone(self.win.intelligence)
        self.assertIn("no analysis", self.win.dashboard.intel_badge.full_text())
        self.assertEqual(self.win.device_page.t_profile.rowCount(), 0)
        self.assertEqual(self.win.opt_page.intel_table.rowCount(), 0)


class HistoryUiTests(unittest.TestCase):
    def setUp(self):
        self.app = qapp()

    def test_history_page_shows_correlation_changes(self):
        from core.store import Store
        from ui.pages.history_page import HistoryPage
        with tempfile.TemporaryDirectory() as tmp:
            page = HistoryPage(Store(Path(tmp) / "state"))
            page.set_intelligence(stress_intel())
            self.assertIn("two saved sessions", page.correlation_changes.text())
            history = [
                {"saved_at": "2026-11-20T10:00:00+00:00", "metrics": {"cpu_pct": 40},
                 "correlations": {"correlations": [{"rule_id": "memory_pressure"}]},
                 "result": {"timestamp": "2026-11-20T10:00:00+00:00", "findings": {}}},
                {"saved_at": "2026-11-18T10:00:00+00:00", "metrics": {"cpu_pct": 30},
                 "correlations": {"correlations": []},
                 "result": {"timestamp": "2026-11-18T10:00:00+00:00", "findings": {}}},
            ]
            intel = DeviceIntelligence.build(history=history)
            page.set_intelligence(intel)
            self.assertIn("memory_pressure", page.correlation_changes.text())
            # deleteLater() alone leaves the page alive until shutdown.
            from tests.qt_lifecycle import release_window
            release_window(page, self.app)



# ---------------------------------------------------------------------------
# Phase 1 regressions: verified logic fixes
# ---------------------------------------------------------------------------

class AndroidGoStateTests(unittest.TestCase):
    """The three Android Go states must never collapse into one another."""

    def _profile(self, low_ram):
        info = DeviceInfo(manufacturer="Xiaomi", brand="Redmi", model="Redmi A5")
        info.is_low_ram = low_ram
        return build_profile(info, {}, {})

    def test_low_ram_true_is_yes(self):
        field = self._profile(True).get("android_go")
        self.assertEqual(field.value, "yes")
        self.assertIs(field.provenance, Provenance.REPORTED)
        self.assertTrue(field.available)

    def test_low_ram_false_is_no(self):
        field = self._profile(False).get("android_go")
        self.assertEqual(field.value, "no")
        self.assertIs(field.provenance, Provenance.REPORTED)

    def test_low_ram_unknown_is_not_reported_as_no(self):
        field = self._profile(None).get("android_go")
        self.assertIsNone(field.value)
        self.assertIs(field.provenance, Provenance.UNKNOWN)
        self.assertFalse(field.available)
        self.assertEqual(field.display, "unknown")
        self.assertIn("not reported", field.note)
        self.assertIsNone(field.to_dict()["value"])

    def test_state_helper_handles_malformed_values(self):
        self.assertEqual(android_go_state("true"), ("yes", Provenance.REPORTED))
        self.assertEqual(android_go_state("false"), ("no", Provenance.REPORTED))
        self.assertEqual(android_go_state(""), (None, Provenance.UNKNOWN))
        self.assertEqual(android_go_state(object()), (None, Provenance.UNKNOWN))

    def test_serialised_payload_keeps_the_three_states(self):
        for low_ram, expected in ((True, "yes"), (False, "no"), (None, None)):
            payload = json.loads(json.dumps(self._profile(low_ram).to_dict()))
            self.assertEqual(payload["fields"]["android_go"]["value"], expected)


class CapabilityPrecedenceTests(unittest.TestCase):
    """Status precedence must reflect whether the capability itself is usable."""

    KEYS = ("core_probe", "detail_probe")
    OPTIONAL = ("detail_probe",)

    def status(self, core, detail):
        probes = {}
        if core is not None:
            probes["core_probe"] = Probe("core_probe", core, "core")
        if detail is not None:
            probes["detail_probe"] = Probe("detail_probe", detail, "detail")
        return _status_from_probes(probes, self.KEYS, self.OPTIONAL)[0]

    def test_all_probes_ok_is_supported(self):
        self.assertIs(self.status(OK, OK), CapabilityStatus.SUPPORTED)

    def test_ok_with_unavailable_detail_is_partial(self):
        self.assertIs(self.status(OK, UNAVAILABLE), CapabilityStatus.PARTIALLY_SUPPORTED)

    def test_restricted_core_with_ok_detail_is_restricted(self):
        """A blocked required probe blocks the capability; it is not partial support."""
        self.assertIs(self.status(RESTRICTED, OK), CapabilityStatus.RESTRICTED)

    def test_ok_core_with_restricted_detail_is_partial(self):
        self.assertIs(self.status(OK, RESTRICTED), CapabilityStatus.PARTIALLY_SUPPORTED)

    def test_all_restricted_is_restricted(self):
        self.assertIs(self.status(RESTRICTED, RESTRICTED), CapabilityStatus.RESTRICTED)

    def test_all_unavailable_is_unavailable(self):
        self.assertIs(self.status(UNAVAILABLE, UNAVAILABLE), CapabilityStatus.UNAVAILABLE)

    def test_unknown_evidence_is_unknown(self):
        self.assertIs(self.status(FAILED, FAILED), CapabilityStatus.UNKNOWN)
        self.assertIs(self.status(FAILED, OK), CapabilityStatus.UNKNOWN)

    def test_no_evidence_is_not_tested(self):
        self.assertIs(self.status(None, None), CapabilityStatus.NOT_TESTED)

    def test_partial_probe_set_is_partial_not_supported(self):
        self.assertIs(self.status(OK, None), CapabilityStatus.PARTIALLY_SUPPORTED)

    def test_audio_stack_uses_the_same_precedence(self):
        partial = build_registry(probes={
            "audio_flinger": Probe("audio_flinger", OK, "x"),
            "audio_policy": Probe("audio_policy", RESTRICTED, "denied")})
        self.assertIs(partial.get("audio_stack").status,
                      CapabilityStatus.PARTIALLY_SUPPORTED)
        blocked = build_registry(probes={
            "audio_flinger": Probe("audio_flinger", RESTRICTED, "denied"),
            "audio_policy": Probe("audio_policy", OK, "x")})
        self.assertIs(blocked.get("audio_stack").status, CapabilityStatus.RESTRICTED)


class RamContradictionWordingTests(unittest.TestCase):
    def _contradiction(self):
        device = snapshot(live=live(ram_used_pct=96.0, psi_some10=1.2))
        return next(c for c in detect_contradictions(analyze(device), device)
                    if c.id == "ram_without_pressure")

    def test_it_is_informational_not_alarming(self):
        self.assertEqual(self._contradiction().severity, "INFORMATIONAL")

    def test_wording_explains_cached_memory(self):
        contradiction = self._contradiction()
        text = (contradiction.title + " " + contradiction.explanation).lower()
        self.assertIn("cached", text)
        self.assertIn("does not indicate a memory problem", text)
        self.assertIn("not a fault", text)
        self.assertIn("expected on android", text)

    def test_it_stays_a_context_signal_with_its_readings(self):
        contradiction = self._contradiction()
        self.assertIn("PSI some avg10", " ".join(contradiction.signals))
        self.assertIn("cached", " ".join(contradiction.signals).lower())


class MalformedOptimizationInputTests(unittest.TestCase):
    """One malformed entry must never abort the recommendation pipeline."""

    def _valid_tweak(self):
        return Tweak("anim_window", "Window animation scale 0.5x", "Responsiveness",
                     (("global", "window_animation_scale", "0.5", "1.0"),),
                     "Halves window open/close animation time.", "UI feels faster.",
                     safety="Safe")

    def test_missing_attributes_are_skipped(self):
        with mock.patch.object(optimization_intel, "TWEAKS",
                               (SimpleNamespace(), self._valid_tweak())):
            report = build_recommendations(settings={}, sdk=35)
        self.assertEqual([r.id for r in report.recommendations], ["tweak:anim_window"])

    def test_malformed_settings_rows_are_skipped(self):
        broken = [
            SimpleNamespace(id="short_rows", title="Short", purpose="p", impact="i",
                            settings=(("global", "key"),), safety="Safe", min_sdk=0,
                            downside=""),
            SimpleNamespace(id="no_settings", title="None", purpose="p", impact="i",
                            settings=None, safety="Safe", min_sdk=0, downside=""),
            SimpleNamespace(id="string_settings", title="String", purpose="p", impact="i",
                            settings="global/key", safety="Safe", min_sdk=0, downside=""),
            SimpleNamespace(id="bad_types", title="Bad", purpose="p", impact="i",
                            settings=((1, 2, "3", None),), safety="Safe", min_sdk=0,
                            downside=""),
        ]
        with mock.patch.object(optimization_intel, "TWEAKS",
                               tuple(broken) + (self._valid_tweak(),)):
            report = build_recommendations(settings={}, sdk=35)
        self.assertEqual([r.id for r in report.recommendations], ["tweak:anim_window"])

    def test_malformed_settings_mapping_does_not_crash(self):
        with mock.patch.object(optimization_intel, "TWEAKS", (self._valid_tweak(),)):
            for settings in ([], "nope", {1: "x"}, None):
                report = build_recommendations(settings=settings, sdk=35)
                self.assertTrue(report.recommendations, settings)

    def test_malformed_findings_and_insights_are_skipped(self):
        result = SimpleNamespace(findings={"ME": ["not a finding", None, SimpleNamespace()]})
        insights = SimpleNamespace(insights=[None, SimpleNamespace(), 42])
        report = build_recommendations(settings={}, sdk=35, result=result, insights=insights)
        self.assertIsInstance(report.recommendations, tuple)

    def test_a_valid_tweak_still_produces_a_complete_recommendation(self):
        with mock.patch.object(optimization_intel, "TWEAKS", (self._valid_tweak(),)):
            report = build_recommendations(settings={}, sdk=35)
        rec = report.recommendations[0]
        self.assertEqual(rec.risk, RiskClass.SAFE)
        self.assertTrue(rec.requires_confirmation)
        self.assertTrue(rec.evidence)
        self.assertEqual(rec.setting_keys, ("global/window_animation_scale",))


# ---------------------------------------------------------------------------
# Phase 2 regressions: secondary issues
# ---------------------------------------------------------------------------

class ManufacturerSpecificityTests(unittest.TestCase):
    def test_brand_takes_priority_over_a_disagreeing_adapter(self):
        info = DeviceInfo(manufacturer="Samsung", brand="samsung", props={})
        adapter = SimpleNamespace(adapter_id="xiaomi", manufacturer_name="Xiaomi")
        intel = identify(info, adapter)
        self.assertEqual(intel.id, "samsung")
        self.assertTrue(intel.conflicts)
        self.assertIn("Xiaomi", " ".join(intel.conflicts))

    def test_adapter_corroborates_a_successful_brand_match(self):
        device = snapshot()
        intel = identify(device.info, device.adapter)
        self.assertEqual(intel.id, "xiaomi")
        self.assertIn("manufacturer/brand", intel.matched_by)
        self.assertIn("adapter:xiaomi", intel.matched_by)
        self.assertFalse(intel.conflicts)

    def test_generic_aosp_properties_do_not_select_google(self):
        info = DeviceInfo(manufacturer="Acme", brand="Acme",
                          props={"ro.build.version.preview_sdk": "36",
                                 "ro.product.vendor.device": "acme"})
        self.assertTrue(identify(info, None).is_generic)

    def test_oem_property_still_detects_when_the_brand_is_unknown(self):
        info = DeviceInfo(manufacturer="Unknown", brand="Unknown",
                          props={"ro.miui.ui.version.name": "V14"})
        intel = identify(info, None)
        self.assertEqual(intel.id, "xiaomi")
        self.assertEqual(intel.matched_by, "OEM framework property")

    def test_brand_versus_oem_property_conflict_is_reported(self):
        info = DeviceInfo(manufacturer="Samsung", brand="samsung",
                          props={"ro.miui.ui.version.name": "V14"})
        intel = identify(info, None)
        self.assertEqual(intel.id, "samsung")
        self.assertTrue(any("OEM properties" in c for c in intel.conflicts))
        self.assertIn("conflicts", intel.to_dict())

    def test_unknown_adapter_id_is_reported_not_guessed(self):
        info = DeviceInfo(manufacturer="Acme", brand="Acme", props={})
        intel = identify(info, SimpleNamespace(adapter_id="acme", manufacturer_name="Acme"))
        self.assertTrue(intel.is_generic)


class SocProvenanceTests(unittest.TestCase):
    def test_mapping_sources_are_inferred_even_with_a_suffix(self):
        for source in ("codename-map", "codename-map:mt6765", "Codename Map",
                       "soc-lookup"):
            self.assertIs(soc_provenance(source, "MediaTek Helio G85"),
                          Provenance.INFERRED, source)

    def test_direct_reads_and_raw_identifiers_are_reported(self):
        for source in ("ro.soc.model", "raw-identifier", "device-tree", "props"):
            self.assertIs(soc_provenance(source, "Unisoc T606"), Provenance.REPORTED, source)

    def test_no_value_is_unknown(self):
        self.assertIs(soc_provenance("codename-map", None), Provenance.UNKNOWN)
        self.assertIs(soc_provenance("", ""), Provenance.UNKNOWN)

    def test_profile_uses_the_classification(self):
        info = replace(snapshot().info, soc_model="MediaTek Helio G85 (MT6768)",
                       soc_source="codename-map")
        self.assertIs(build_profile(info, {}, {}).get("soc").provenance, Provenance.INFERRED)
        direct = replace(info, soc_source="ro.soc.model")
        self.assertIs(build_profile(direct, {}, {}).get("soc").provenance, Provenance.REPORTED)


class InsightCompletenessTests(unittest.TestCase):
    @staticmethod
    def _finding(index: int, severity: FindingSeverity):
        return SimpleNamespace(
            id=f"finding-{index}", detected_condition=f"Condition {index}",
            explanation="measured", category=None, severity=severity,
            probe_identifier="meminfo", status=None, confidence=None,
            recommended_actions=("do something",), limitation="", reversible=True)

    def test_every_actionable_finding_becomes_an_insight(self):
        severities = [FindingSeverity.CRITICAL, FindingSeverity.HIGH, FindingSeverity.HIGH,
                      FindingSeverity.MEDIUM, FindingSeverity.MEDIUM, FindingSeverity.MEDIUM]
        result = SimpleNamespace(findings={"ME": [self._finding(i, sev)
                                                  for i, sev in enumerate(severities)]})
        report = generate(result=result)
        found = [i for i in report.insights if i.id.startswith("finding:")]
        self.assertEqual(len(found), len(severities))
        self.assertEqual(found[0].priority, "CRITICAL")
        self.assertLessEqual(len(report.insights), len(severities))

    def test_history_insights_use_the_same_recurrence_threshold_as_the_page(self):
        from core import insights as insight_module
        self.assertEqual(insight_module.HISTORY_WINDOW, 10)
        session = {"saved_at": "2026-11-20T10:00:00+00:00", "metrics": {},
                   "result": {"timestamp": "2026-11-20T10:00:00+00:00",
                              "findings": {"ME": [{"detected_condition": "RAM high",
                                                    "severity": "HIGH", "category": "ME"}]}}}
        twice = generate(history=[dict(session), dict(session)])
        self.assertFalse([i for i in twice.insights if i.id.startswith("recurring:")])
        thrice = generate(history=[dict(session), dict(session), dict(session)])
        self.assertTrue([i for i in thrice.insights if i.id.startswith("recurring:")])


class DeduplicationTests(unittest.TestCase):
    def test_different_findings_with_the_same_title_are_both_kept(self):
        findings = [SimpleNamespace(id="a", detected_condition="Same wording",
                                    severity=FindingSeverity.HIGH, category=None,
                                    recommended_actions=("fix",), reversible=True,
                                    status=None, confidence=None, probe_identifier="p",
                                    impact="", limitation=""),
                    SimpleNamespace(id="b", detected_condition="Same wording",
                                    severity=FindingSeverity.HIGH, category=None,
                                    recommended_actions=("fix",), reversible=True,
                                    status=None, confidence=None, probe_identifier="q",
                                    impact="", limitation="")]
        result = SimpleNamespace(findings={"ME": findings})
        ids = [r.id for r in build_recommendations(settings={}, sdk=35,
                                                   result=result).recommendations]
        self.assertIn("finding:a", ids)
        self.assertIn("finding:b", ids)

    def test_the_same_change_is_not_recommended_twice(self):
        duplicate = Tweak("anim_window_copy", "Window animation scale 0.5x (copy)",
                          "Responsiveness",
                          (("global", "window_animation_scale", "0.5", "1.0"),),
                          "Same write.", "Same effect.", safety="Safe")
        with mock.patch.object(optimization_intel, "TWEAKS",
                               (duplicate, optimization_intel.TWEAKS[0])):
            report = build_recommendations(settings={}, sdk=35)
        keys = [tuple(r.setting_keys) for r in report.recommendations]
        self.assertEqual(len(keys), len(set(keys)))


# ---------------------------------------------------------------------------
# Phase 3 regressions: correlation evidence handling
# ---------------------------------------------------------------------------

class CorrelationEvidenceTests(unittest.TestCase):
    def test_low_pressure_threshold_agrees_with_the_correlation_rule(self):
        from core.diagnostic_reasoning import RAM_DISAGREEMENT_PSI
        from core.correlation_engine import NO_PRESSURE_PSI
        self.assertEqual(RAM_DISAGREEMENT_PSI, NO_PRESSURE_PSI)

    def test_a_reading_is_never_both_refused_and_unmentioned(self):
        device = snapshot(live=live(ram_used_pct=96.0, psi_some10=1.2))
        result = analyze(device)
        ids = {c.rule_id for c in reason(result, device).findings}
        self.assertNotIn("memory_pressure", ids)
        self.assertIn("ram_without_pressure",
                      [c.id for c in detect_contradictions(result, device)])

    def test_storage_confidence_is_not_inflated_by_one_df_row(self):
        device = snapshot(live=live(disk=(51000000, 49500000, 300000)))
        result = analyze(device)
        correlation = next(c for c in reason(result, device).findings
                           if c.rule_id == "storage_constraints")
        self.assertNotEqual(correlation.confidence.name, "HIGH")

    def test_tool_failure_confidence_is_not_high(self):
        failing = {name: Probe(name, FAILED, "offline")
                   for name in ("uid", "proc_stat", "meminfo")}
        device = snapshot(probes=failing)
        correlation = next(c for c in reason(analyze(device), device).findings
                           if c.rule_id == "system_stability")
        self.assertEqual(correlation.confidence.name, "MEDIUM")
        self.assertEqual(correlation.severity.name, "INFORMATIONAL")

    def test_findings_are_tied_to_the_rule_by_category_or_probe(self):
        device = stress_snapshot()
        result = analyze(device)
        known = {f.id for bucket in result.findings.values() for f in bucket}
        for correlation in reason(result, device).findings:
            self.assertTrue(set(correlation.related_findings) <= known,
                            correlation.rule_id)


if __name__ == "__main__":
    unittest.main()
