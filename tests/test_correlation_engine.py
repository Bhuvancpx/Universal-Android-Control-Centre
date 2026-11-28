"""Correlation engine and Device intelligence page tests.

Every device input is simulated (the analytic engine is pure), so no phone and no ADB are used.
The UI tests run offscreen with the project's design system applied, like the other UI suites.
"""
import math
import os
import tempfile
import types
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core import parsers as P
from core.correlation_engine import (
    SEVERITY_RANK,
    CorrelationCategory,
    CorrelationConfidence,
    CorrelationReport,
    CorrelationSeverity,
    _collect,
    battery_consumption,
    correlate,
    memory_pressure,
    storage_constraints,
)
from core.diagnostics import DiagnosticResult, FindingCategory, FindingSeverity
from core.diagnostics_engine import analyze
from core.probes import FAILED, OK, RESTRICTED, UNAVAILABLE, Probe
from core.store import Store
from tests.test_core import LIVE_SAMPLE
from tests.test_diagnostics_engine import snapshot

_QT_APP = None


def qapp():
    """One QApplication per process, with a strong reference so it is not collected."""
    global _QT_APP
    from PySide6.QtWidgets import QApplication
    _QT_APP = QApplication.instance() or _QT_APP or QApplication([])
    return _QT_APP


def base_live(**overrides):
    """The simulated live sample with individual values replaced (never merged implicitly)."""
    live = dict(P.parse_live(LIVE_SAMPLE, None)[0])
    live.update(overrides)
    return live


def snap(**overrides):
    return snapshot(live=base_live(**overrides))


def apps(count: int):
    return tuple(types.SimpleNamespace(system=False, enabled=True) for _ in range(count))


def analysed(**overrides):
    device = snap(**overrides)
    return analyze(device), device


def rules(report: CorrelationReport) -> list[str]:
    return [c.rule_id for c in report.correlations]


# ---------------------------------------------------------------------------
# Inputs and empty states
# ---------------------------------------------------------------------------

class InputTests(unittest.TestCase):
    def test_empty_diagnostic_input_produces_no_correlations(self):
        report = correlate(DiagnosticResult(device_serial="S"))
        self.assertEqual(report.correlations, ())
        self.assertIn("not confirmed diagnoses", report.notes)
        self.assertEqual(report.high_priority, 0)

    def test_none_result_is_reported_not_raised(self):
        report = correlate(None)
        self.assertEqual(report.correlations, ())
        self.assertIn("Run diagnostics first", report.notes)

    def test_default_simulated_device_has_no_correlations(self):
        """Nothing in the ordinary sample agrees with anything else, so nothing is invented."""
        report = correlate(*analysed())
        self.assertEqual(report.correlations, ())
        self.assertTrue(report.readable_signals)

    def test_missing_diagnostic_values_are_ignored(self):
        result, device = analysed(ram_used_pct=None, ram_total=None, ram_avail=None,
                                  psi_some10=None, disk=None, batt_level=None, batt_temp=None)
        report = correlate(result, device)
        self.assertEqual(report.correlations, ())
        self.assertNotIn("ram_used_pct", report.readable_signals)

    def test_unavailable_and_restricted_probes_are_not_evidence(self):
        probes = {name: Probe(name, UNAVAILABLE, "not found") for name in
                  ("meminfo", "psi", "df", "battery_dump", "thermal_zone", "ping")}
        probes["cpufreq"] = Probe("cpufreq", RESTRICTED, "Permission denied")
        device = snapshot(live=base_live(ram_used_pct=None, psi_some10=None, disk=None),
                          probes=probes)
        report = correlate(analyze(device), device)
        self.assertEqual(report.correlations, (),
                         "restricted/unavailable probes must never create a correlation")

    def test_invalid_measurements_are_ignored(self):
        """Garbage in the stored metrics must not become a correlation (or an exception)."""
        for broken in ("high", math.nan, math.inf, 150.0, -5.0, [95], {"v": 95}, True):
            with self.subTest(broken=broken):
                result = DiagnosticResult(device_serial="S")
                result.metrics = {"ram_used_pct": broken, "psi_some10": 30.0,
                                  "storage_free_gb": broken, "cpu_pct": broken}
                report = correlate(result)
                self.assertEqual(report.correlations, ())
                self.assertNotIn("ram_used_pct", report.readable_signals)

    def test_malformed_input_does_not_raise(self):
        weird = types.SimpleNamespace(metrics=["nope"], findings="nope",
                                      timestamp="yesterday", device_serial=None)
        self.assertEqual(correlate(weird).correlations, ())
        broken_metrics = types.SimpleNamespace(metrics={"ram_used_pct": object(), "cpu_pct": {}},
                                               findings={FindingCategory.ME: "not a list"},
                                               device_serial="S")
        self.assertEqual(correlate(broken_metrics).correlations, ())


# ---------------------------------------------------------------------------
# Individual rules
# ---------------------------------------------------------------------------

class MemoryPressureTests(unittest.TestCase):
    def test_high_ram_with_psi_is_a_high_confidence_correlation(self):
        result, device = analysed(ram_used_pct=96.0, psi_some10=25.0, cpu_pct=None)
        correlation = memory_pressure(_collect(result, device))
        self.assertIsNotNone(correlation)
        self.assertEqual(correlation.title, "Potential memory pressure")
        self.assertEqual(correlation.category, CorrelationCategory.MEMORY)
        self.assertEqual(correlation.confidence, CorrelationConfidence.HIGH)
        self.assertGreaterEqual(len(correlation.evidence), 2)
        self.assertTrue(correlation.related_findings)
        self.assertEqual(correlation.id, "memory_pressure:S")

    def test_swap_and_low_available_memory_also_support_it(self):
        report = correlate(*analysed(ram_used_pct=90.0, psi_some10=None,
                                     swap_total=1427452, swap_free=100000,
                                     ram_total=2848452, ram_avail=200000))
        self.assertIn("memory_pressure", rules(report))
        correlation = next(c for c in report.correlations if c.rule_id == "memory_pressure")
        self.assertIn(correlation.severity, (CorrelationSeverity.MEDIUM, CorrelationSeverity.HIGH))

    def test_app_count_alone_is_only_weak_support(self):
        device = snapshot(live=base_live(ram_used_pct=88.0, psi_some10=None, swap_total=0,
                                         ram_total=2848452, ram_avail=2000000),
                          apps=apps(70))
        report = correlate(analyze(device), device)
        correlation = next(c for c in report.correlations if c.rule_id == "memory_pressure")
        self.assertEqual(correlation.confidence, CorrelationConfidence.LOW)

    def test_hostile_psi_measurement_prevents_the_correlation(self):
        """Measured low pressure contradicts high RAM use: no relationship is claimed."""
        result, device = analysed(ram_used_pct=99.0, psi_some10=0.4)
        self.assertNotIn("memory_pressure", rules(correlate(result, device)))


class StorageConstraintTests(unittest.TestCase):
    def test_low_free_space_with_high_utilisation_is_critical(self):
        result, device = analysed(disk=(51000000, 49500000, 300000))
        report = correlate(result, device)
        correlation = next(c for c in report.correlations if c.rule_id == "storage_constraints")
        self.assertEqual(correlation.severity, CorrelationSeverity.CRITICAL)
        # Free space and utilisation come from the same df row, so this is medium, not high.
        self.assertEqual(correlation.confidence, CorrelationConfidence.MEDIUM)
        self.assertIn("cache", " ".join(correlation.missing_evidence).lower())

    def test_healthy_storage_is_not_correlated(self):
        report = correlate(*analysed())
        self.assertNotIn("storage_constraints", rules(report))

    def test_cache_consumption_is_named_as_unknown(self):
        result, device = analysed(disk=(51000000, 48000000, 1000000))
        correlation = storage_constraints(_collect(result, device))
        self.assertIsNotNone(correlation)
        self.assertTrue(any("cache" in item.lower() for item in correlation.missing_evidence))


class ThermalTests(unittest.TestCase):
    def test_android_reporting_severe_heat_is_high_confidence(self):
        report = correlate(*analysed(zone_max=52.0, thermal_status=3))
        correlation = next(c for c in report.correlations if c.rule_id == "thermal_throttling")
        self.assertIn("reported", correlation.title.lower())
        self.assertEqual(correlation.severity, CorrelationSeverity.HIGH)
        self.assertEqual(correlation.confidence, CorrelationConfidence.HIGH)

    def test_temperature_alone_does_not_claim_throttling(self):
        """A hot zone with no load and no thermal status is not a throttling correlation."""
        report = correlate(*analysed(zone_max=52.0, thermal_status=1, cpu_pct=None))
        self.assertNotIn("thermal_throttling", rules(report))

    def test_heat_under_load_is_low_confidence_and_says_throttling_is_unconfirmed(self):
        report = correlate(*analysed(zone_max=48.0, thermal_status=None, cpu_pct=75.0))
        correlation = next(c for c in report.correlations if c.rule_id == "thermal_throttling")
        self.assertEqual(correlation.confidence, CorrelationConfidence.LOW)
        self.assertIn("NOT confirmed", correlation.explanation)
        self.assertTrue(any("thermal status" in m.lower() for m in correlation.missing_evidence))


class BatteryTests(unittest.TestCase):
    def test_discharging_under_load_correlates(self):
        report = correlate(*analysed(batt_status="Discharging", cpu_pct=78.0, batt_temp=42.0))
        correlation = next(c for c in report.correlations if c.rule_id == "battery_consumption")
        self.assertEqual(correlation.category, CorrelationCategory.BATTERY)
        self.assertIn(correlation.severity, (CorrelationSeverity.LOW, CorrelationSeverity.MEDIUM))
        self.assertTrue(any("drain" in m.lower() for m in correlation.missing_evidence))

    def test_charging_device_has_no_drain_correlation(self):
        report = correlate(*analysed(batt_status="Charging", cpu_pct=95.0, batt_temp=44.0))
        self.assertNotIn("battery_consumption", rules(report))

    def test_no_drain_rate_is_invented_when_current_is_measured(self):
        result, device = analysed(batt_status="Discharging", cpu_pct=70.0, cur_ma=850.0)
        correlation = battery_consumption(_collect(result, device))
        self.assertIsNotNone(correlation)
        self.assertNotIn("%/h", correlation.explanation)
        self.assertTrue(any("current_now" in item for item in correlation.missing_evidence))


class NetworkTests(unittest.TestCase):
    def _snapshot(self, **net):
        return replace(snap(), net=net)

    def test_packet_loss_correlates(self):
        device = self._snapshot(rssi=-70, ping={"loss": 25, "avg": 220})
        report = correlate(analyze(device), device)
        correlation = next(c for c in report.correlations if c.rule_id == "network_instability")
        self.assertEqual(correlation.category, CorrelationCategory.NETWORK)
        self.assertEqual(correlation.severity, CorrelationSeverity.MEDIUM)

    def test_adb_problems_are_not_network_evidence(self):
        """Probe failures must not be read as internet problems."""
        failing = {name: Probe(name, FAILED, "device offline") for name in
                   ("uid", "proc_stat", "meminfo")}
        device = replace(snapshot(probes=failing), net={})
        report = correlate(analyze(device), device)
        self.assertNotIn("network_instability", rules(report))

    def test_healthy_ping_does_not_correlate(self):
        device = self._snapshot(rssi=-55, ping={"loss": 0, "avg": 18})
        self.assertNotIn("network_instability", rules(correlate(analyze(device), device)))

    def test_unmeasured_packet_loss_is_not_assumed(self):
        device = self._snapshot(rssi=-80)
        self.assertNotIn("network_instability", rules(correlate(analyze(device), device)))


class SystemStabilityTests(unittest.TestCase):
    def test_repeated_tool_failures_are_informational_not_a_device_fault(self):
        failing = {name: Probe(name, FAILED, "device offline") for name in
                   ("uid", "proc_stat", "meminfo", "psi")}
        device = snapshot(probes=failing)
        report = correlate(analyze(device), device)
        correlation = next(c for c in report.correlations if c.rule_id == "system_stability")
        self.assertEqual(correlation.severity, CorrelationSeverity.INFORMATIONAL)
        self.assertIn("not evidence that the device is unstable", correlation.explanation)
        self.assertIn("uid", correlation.related_probes)

    def test_a_single_failure_is_not_a_pattern(self):
        one = {name: Probe(name, FAILED, "one off") for name in ("uid",)}
        device = snapshot(probes={**one, "meminfo": Probe("meminfo", OK, "MemTotal: 1 kB")})
        self.assertNotIn("system_stability", rules(correlate(analyze(device), device)))


# ---------------------------------------------------------------------------
# Cross-cutting behaviour
# ---------------------------------------------------------------------------

class ConfidenceAndSeverityTests(unittest.TestCase):
    def test_confidence_reflects_support_not_severity(self):
        strong = correlate(*analysed(ram_used_pct=96.0, psi_some10=25.0))
        high = next(c for c in strong.correlations if c.rule_id == "memory_pressure")
        self.assertEqual(high.severity, CorrelationSeverity.HIGH)
        self.assertEqual(high.confidence, CorrelationConfidence.HIGH)

        weak_device = snapshot(live=base_live(ram_used_pct=88.0, psi_some10=None, swap_total=0,
                                              ram_total=2848452, ram_avail=2000000),
                               apps=apps(70))
        weak = correlate(analyze(weak_device), weak_device)
        low = next(c for c in weak.correlations if c.rule_id == "memory_pressure")
        self.assertLess(SEVERITY_RANK[high.severity], SEVERITY_RANK[low.severity])
        # HIGH (rank 1) is a worse severity than LOW (rank 3); confirm the order is correct.
        self.assertEqual(low.confidence, CorrelationConfidence.LOW)

    def test_severity_levels_are_ordered_and_documented(self):
        storage = correlate(*analysed(disk=(51000000, 49500000, 300000)))
        critical = next(c for c in storage.correlations if c.rule_id == "storage_constraints")
        self.assertEqual(critical.severity, CorrelationSeverity.CRITICAL)
        self.assertNotEqual(critical.confidence, CorrelationConfidence.LOW,
                            "confidence and severity are independent dimensions")

    def test_stale_session_cannot_be_high_confidence(self):
        result, device = analysed(ram_used_pct=96.0, psi_some10=25.0)
        old = datetime.now(timezone.utc) - timedelta(hours=6)
        result.timestamp = old
        report = correlate(result, device, now=datetime.now(timezone.utc))
        correlation = next(c for c in report.correlations if c.rule_id == "memory_pressure")
        self.assertTrue(correlation.stale)
        self.assertNotEqual(correlation.confidence, CorrelationConfidence.HIGH)
        self.assertIn("historical", correlation.explanation)
        self.assertIn("older than", report.notes)

    def test_fresh_session_is_not_marked_stale(self):
        result, device = analysed(ram_used_pct=96.0, psi_some10=25.0)
        correlation = correlate(result, device).correlations[0]
        self.assertFalse(correlation.stale)


class MultipleAndDuplicatesTests(unittest.TestCase):
    def _everything(self):
        device = snapshot(
            live=base_live(ram_used_pct=96.0, psi_some10=25.0, cpu_pct=80.0,
                           batt_status="Discharging", batt_temp=43.0,
                           disk=(51000000, 49500000, 300000), zone_max=52.0,
                           thermal_status=3),
            probes={"uid": Probe("uid", FAILED, "x"), "proc_stat": Probe("proc_stat", FAILED, "x"),
                    "meminfo": Probe("meminfo", FAILED, "x")})
        return replace(device, net={"rssi": -78, "ping": {"loss": 25, "avg": 220}})

    def test_several_correlations_are_produced_together(self):
        device = self._everything()
        report = correlate(analyze(device), device)
        self.assertGreaterEqual(len(report.correlations), 5, rules(report))
        self.assertEqual({c.rule_id for c in report.correlations},
                         {"memory_pressure", "storage_constraints", "thermal_throttling",
                          "battery_consumption", "network_instability", "system_stability"})
        ranks = [SEVERITY_RANK[c.severity] for c in report.correlations]
        self.assertEqual(ranks, sorted(ranks), "most severe correlations come first")

    def test_repeated_analysis_does_not_duplicate_findings(self):
        device = self._everything()
        result = analyze(device)
        first = correlate(result, device)
        second = correlate(result, device)
        self.assertEqual([c.id for c in first.correlations], [c.id for c in second.correlations])
        self.assertEqual(len(set(rules(first))), len(rules(first)))

    def test_evidence_items_are_not_repeated(self):
        device = self._everything()
        report = correlate(analyze(device), device)
        for correlation in report.correlations:
            keys = [(e.label, e.value, e.source) for e in correlation.evidence]
            self.assertEqual(len(keys), len(set(keys)), correlation.rule_id)

    def test_related_findings_point_at_real_findings(self):
        result, device = analysed(ram_used_pct=96.0, psi_some10=25.0)
        known = {f.id for bucket in result.findings.values() for f in bucket}
        correlation = correlate(result, device).correlations[0]
        self.assertTrue(set(correlation.related_findings) <= known)

    def test_report_serialises_for_reports_and_history(self):
        result, device = analysed(ram_used_pct=96.0, psi_some10=25.0)
        payload = correlate(result, device).to_dict()
        self.assertEqual(payload["device_serial"], "S")
        self.assertEqual(payload["correlations"][0]["rule_id"], "memory_pressure")
        self.assertTrue(payload["correlations"][0]["evidence"])


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------

class IntelligencePageTests(unittest.TestCase):
    def setUp(self):
        self.app = qapp()
        from ui.pages.intelligence_page import IntelligencePage
        self.page = IntelligencePage()

    def tearDown(self):
        self.page.deleteLater()
        self.app.processEvents()

    def _report(self, count=2):
        device = snapshot(live=base_live(ram_used_pct=96.0, psi_some10=25.0,
                                         disk=(51000000, 49500000, 300000)))
        return correlate(analyze(device), device)

    def test_page_starts_unanalysed_with_a_useful_message(self):
        self.assertIn("Run diagnostics", self.page.summary.text())
        self.assertTrue(self.page.empty.isVisibleTo(self.page))
        self.assertEqual(self.page.cards(), [])

    def test_report_builds_one_card_per_correlation(self):
        report = self._report()
        self.assertGreaterEqual(len(report.correlations), 2)
        self.page.set_report(report)
        self.assertEqual(len(self.page.cards()), len(report.correlations))
        card = self.page.cards()[0]
        self.assertTrue(card.title.text())
        self.assertIn("confidence", card.conf_badge.full_text().lower())
        self.assertIn("Supporting evidence", card.evidence.text())

    def test_overview_counts_match_the_report(self):
        report = self._report()
        self.page.set_report(report)
        self.assertEqual(self.page.c_total.value.text(), str(len(report.correlations)))
        self.assertEqual(self.page.c_high.value.text(), str(report.high_priority))

    def test_severity_filter_limits_the_cards(self):
        self.page.set_report(self._report())
        labels = [self.page.filter.itemText(i) for i in range(self.page.filter.count())]
        self.assertEqual(labels, ["All findings", "Critical", "High", "Medium", "Low",
                                  "Informational"])
        self.page.filter.setCurrentIndex(labels.index("Critical"))
        self.assertTrue(self.page.showing.text().endswith("of 2"))
        self.assertIn("filtered", self.page.summary.text())
        self.page.filter.setCurrentIndex(0)
        self.assertIn("2 of 2", self.page.showing.text())

    def test_filter_with_no_match_explains_itself(self):
        self.page.set_report(self._report())
        labels = [self.page.filter.itemText(i) for i in range(self.page.filter.count())]
        self.page.filter.setCurrentIndex(labels.index("Informational"))
        self.assertIn("No correlations at this severity", self.page.empty.text())

    def test_empty_report_uses_the_empty_state(self):
        self.page.set_report(CorrelationReport())
        self.assertEqual(self.page.cards(), [])
        self.assertIn("No meaningful relationships", self.page.empty.text())

    def test_reset_clears_everything(self):
        self.page.set_report(self._report())
        self.page.reset()
        self.assertEqual(self.page.cards(), [])
        self.assertIsNone(self.page.report())
        self.assertIn("Run diagnostics", self.page.empty.text())


class MainWindowIntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.app = qapp()
        self.tmp = tempfile.TemporaryDirectory()
        self.appdata = mock.patch.dict(os.environ, {"APPDATA": self.tmp.name})
        self.appdata.start()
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

    def test_navigation_exposes_device_intelligence(self):
        self.assertIn("intelligence", self.win.pages)
        self.assertIn("intelligence", self.win.sidebar.keys())
        self.win.show_page("intelligence")
        self.assertEqual(self.win.page_title.text(), "Device intelligence")
        self.assertIs(self.win.stack.currentWidget(), self.win.intelligence_page)

    def test_refresh_without_diagnostics_warns_and_stays_empty(self):
        self.win.refresh_intelligence()
        self.assertIn("Run diagnostics", self.win.statusBar().currentMessage())
        self.assertEqual(self.win.intelligence_page.cards(), [])

    def test_refresh_uses_stored_results_without_reading_the_device(self):
        device = snapshot(live=base_live(ram_used_pct=96.0, psi_some10=25.0,
                                         disk=(51000000, 49500000, 300000)))
        self.win.diag_result = analyze(device)
        self.win.diag_snapshot = device
        with mock.patch.object(self.win.adb, "_run", side_effect=AssertionError("ADB used")):
            self.win.refresh_intelligence()
        self.assertGreaterEqual(len(self.win.intelligence_page.cards()), 2)
        self.assertIn("correlation", self.win.statusBar().currentMessage())

    def test_device_switch_clears_the_analysis(self):
        device = snapshot(live=base_live(ram_used_pct=96.0, psi_some10=25.0))
        self.win.diag_result = analyze(device)
        self.win.diag_snapshot = device
        self.win.refresh_intelligence()
        self.assertTrue(self.win.intelligence_page.cards())
        self.win._reset_device_views()
        self.assertEqual(self.win.intelligence_page.cards(), [])
        self.assertIsNone(self.win.intelligence_page.report())


if __name__ == "__main__":
    unittest.main()
