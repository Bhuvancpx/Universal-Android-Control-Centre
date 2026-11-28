"""Phase 3 M0 characterization baseline (additive, device-free).

These tests pin down behaviour the Phase 3 milestones are going to change. They describe
what the code does **today**, including the known device-switch defect, so a later refactor
fails here instead of silently moving behaviour. They are intentionally not a specification
of the intended future behaviour.

Rules kept here:
  * no adb.exe, no connected phone and no physical device is required;
  * no monitor thread is started -- ``Monitor.run()`` is driven synchronously with its sleep
    replaced, so every scenario terminates after a fixed number of polls;
  * assertions describe observable contracts (return values, emitted state, file payloads),
    never mocks asserting against themselves.
"""
from __future__ import annotations

import inspect
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from core import diagnostic_history as dh
from core import insights
from core import probes as probe_module
from core.adb import Adb, AdbDevice, AdbError, Session
from core.diagnostics import HealthAssessment, HealthStatus
from core.diagnostics_engine import (
    DeviceSnapshot,
    analyze,
    health_for,
    snapshot_metrics,
)
from core.probes import FAILED, OK, RESTRICTED, UNAVAILABLE, Probe
from core.report import (
    build_report,
    generate_reports,
    render_html,
    render_txt,
    summary_counts,
    write_report,
)
from core.tweaks import (
    ACTIONS,
    SAFETY_LEVELS,
    TWEAKS,
    UNSUPPORTED,
    tweak_safety,
)
from tests.test_core import LIVE_SAMPLE
from tests.test_diagnostics_engine import STATIC, snapshot

try:  # the UI layer needs Qt, but not an application instance for these contracts
    from ui.monitor_thread import Monitor
    from ui.nav import SECTIONS

    HAS_QT = True
except Exception:  # pragma: no cover - only on machines without PySide6
    Monitor = None
    SECTIONS = None
    HAS_QT = False

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Every page the sidebar may show. Order is part of the sidebar contract.
EXPECTED_PAGE_KEYS = [
    "dashboard",
    "diagnostics", "intelligence", "hardware", "battery", "memory", "storage",
    "thermal", "network", "bluetooth", "audio",
    "apps", "system_settings", "console",
    "monitor", "optimize",
    "history", "reports",
    "settings", "about",
]


# ---------------------------------------------------------------------------
# ADB: serial selection and deferred switching
# ---------------------------------------------------------------------------
class RecordingAdb(Adb):
    """Real Adb/Session state machine with only ``_run`` simulated."""

    def __init__(self, serials=("A",), serial="A"):
        super().__init__("fake-adb")
        self.serial = serial
        self.serials = list(serials)
        self.run_calls: list[list[str]] = []
        self.fail_with: str | None = None

    def _run(self, args, stdin=None, timeout=25):
        self.run_calls.append(list(args))
        if self.fail_with:
            return 1, self.fail_with
        return 0, "ok"

    def devices(self):
        return [AdbDevice(s, "device") for s in self.serials]


class AdbSerialContractTests(unittest.TestCase):
    def test_target_selection_is_stored_with_whitespace_stripped(self):
        adb = RecordingAdb()
        self.assertTrue(adb.set_serial("  R58M123ABC  "))
        self.assertEqual(adb.serial, "R58M123ABC")

    def test_empty_selection_clears_the_target(self):
        adb = RecordingAdb()
        self.assertTrue(adb.set_serial("A"))
        self.assertTrue(adb.set_serial(""))
        self.assertIsNone(adb.serial)
        # characterization: a whitespace-only serial strips to "" rather than None, so the
        # "no target" state is expressed as an empty string in that one case.
        self.assertTrue(adb.set_serial("   "))
        self.assertEqual(adb.serial, "")

    def test_begin_operation_requires_a_selected_device(self):
        adb = RecordingAdb(serial=None)
        with self.assertRaises(AdbError):
            adb.begin_operation()

    def test_shell_without_a_target_raises_instead_of_running_blind(self):
        adb = RecordingAdb(serial=None)
        with self.assertRaises(AdbError):
            adb.sh("getprop ro.product.model")
        self.assertEqual(adb.run_calls, [])

    def test_session_is_pinned_to_the_serial_it_started_on(self):
        adb = RecordingAdb(serials=("A", "B"), serial="A")
        sess = adb.begin_operation()
        self.assertIsInstance(sess, Session)
        self.assertEqual(sess.serial, "A")
        # a switch requested during the operation is deferred, not applied
        self.assertFalse(adb.set_serial("B"))
        self.assertEqual(adb.serial, "A")
        sess.sh("echo hello")
        adb.end_operation(sess)
        self.assertEqual(adb.serial, "B")
        # the session still addresses A even though the app target moved to B
        sess.sh("echo again")
        targeted = [args[1] for args in adb.run_calls if args and args[0] == "-s"]
        self.assertEqual(targeted, ["A", "A"])

    def test_switch_requested_during_an_operation_is_applied_on_completion(self):
        adb = RecordingAdb(serials=("A", "B"), serial="A")
        sess = adb.begin_operation()
        self.assertFalse(adb.set_serial("B"))
        self.assertEqual(adb.serial, "A")
        adb.end_operation(sess)
        self.assertEqual(adb.serial, "B")

    def test_clearing_the_target_during_an_operation_is_also_deferred(self):
        adb = RecordingAdb(serial="A")
        sess = adb.begin_operation()
        self.assertFalse(adb.set_serial(None))
        self.assertEqual(adb.serial, "A")
        adb.end_operation(sess)
        self.assertIsNone(adb.serial)


class AdbResultContractTests(unittest.TestCase):
    def test_timeout_is_reported_as_failure_not_raised(self):
        class TimeoutAdb(Adb):
            def _run(self, args, stdin=None, timeout=25):
                raise subprocess.TimeoutExpired(args, timeout)

        adb = TimeoutAdb("fake-adb")
        adb.serial = "A"
        result = adb.sh("sleep 99", timeout=1)
        self.assertFalse(result.ok)
        self.assertEqual(result.rc, -9)
        self.assertIn("TIMEOUT", result.out)

    def test_android_error_text_is_treated_as_failure_when_checking(self):
        class ErrorTextAdb(Adb):
            def _run(self, args, stdin=None, timeout=25):
                return 0, "java.lang.SecurityException: Permission Denial"

        adb = ErrorTextAdb("fake-adb")
        adb.serial = "A"
        self.assertFalse(adb.sh("cmd appops get x").ok)
        # check=False keeps the raw result for callers that only need the text
        self.assertTrue(adb.sh("cmd appops get x", check=False).ok)
        # a non-zero exit code fails even with check=False
        broken = RecordingAdb()
        broken.fail_with = "boom"
        self.assertFalse(broken.sh("false", check=False).ok)
        self.assertEqual(broken.sh("false", check=False).rc, 1)

    def test_unsafe_remote_paths_are_refused_before_adb_runs(self):
        adb = RecordingAdb()
        result = adb.pull("/data/../../etc/hosts", "hosts")
        self.assertFalse(result.ok)
        self.assertEqual(result.out, "unsafe remote path")
        self.assertEqual(adb.run_calls, [])


# ---------------------------------------------------------------------------
# Monitor target synchronization (characterizes the current, defective behaviour)
# ---------------------------------------------------------------------------
class MonitorFakeAdb(Adb):
    """Feeds the real Monitor loop; records which serial every shell call used."""

    def __init__(self, serials, serial=None):
        super().__init__("fake-adb")
        self.serial = serial
        self.serials = list(serials)
        self.monitor = None
        self.polls = 0
        self.tick_limit = 1
        self.shell_calls: list[str] = []

    def devices(self):
        self.polls += 1
        if self.monitor is not None and self.polls >= self.tick_limit:
            self.monitor.stop()
        return [AdbDevice(s, "device") for s in self.serials]

    def _run(self, args, stdin=None, timeout=25):
        self.shell_calls.append(self.serial)
        return 0, ""


def run_ticks(monitor: "Monitor", ticks: int = 1) -> None:
    """Run the real Monitor loop synchronously for a deterministic number of polls."""
    monitor._run = True
    monitor._sleep = lambda seconds: None
    monitor.adb.tick_limit = ticks
    monitor.adb.polls = 0
    monitor.run()


@unittest.skipUnless(HAS_QT, "PySide6 is not installed in this environment")
class MonitorTargetSyncTests(unittest.TestCase):
    def make(self, serials, serial=None):
        adb = MonitorFakeAdb(serials, serial=serial)
        monitor = Monitor(adb, interval=0.5)
        adb.monitor = monitor
        return adb, monitor

    def test_select_device_normalizes_the_target(self):
        adb, monitor = self.make(["A"])
        monitor.select_device("  A  ")
        self.assertEqual(monitor._target_serial, "A")
        monitor.select_device("")
        self.assertIsNone(monitor._target_serial)

    def test_single_ready_device_is_adopted_when_nothing_is_selected(self):
        adb, monitor = self.make(["A"], serial=None)
        run_ticks(monitor, 1)
        self.assertEqual(monitor._target_serial, "A")
        self.assertEqual(adb.serial, "A")

    def test_several_devices_without_a_target_are_never_guessed(self):
        adb, monitor = self.make(["A", "B"], serial=None)
        run_ticks(monitor, 1)
        self.assertIsNone(monitor._target_serial)
        self.assertIsNone(adb.serial)
        self.assertEqual(adb.shell_calls, [], "the monitor must not sample an arbitrary phone")

    def test_monitor_target_wins_over_the_adb_serial(self):
        adb, monitor = self.make(["A", "B"], serial="A")
        monitor.select_device("B")
        run_ticks(monitor, 1)
        self.assertEqual(adb.serial, "B")
        self.assertEqual(set(adb.shell_calls), {"B"})

    def test_unplugging_the_target_falls_back_to_the_only_remaining_device(self):
        # Implicitly adopted device falls back when replaced by a single ready device;
        # explicitly selected devices never silently substitute another phone.
        adb, monitor = self.make(["A"], serial=None)
        run_ticks(monitor, 1)
        self.assertEqual(adb.serial, "A")
        adb.serials = ["B"]
        run_ticks(monitor, 1)
        self.assertEqual(monitor._target_serial, "B")
        self.assertEqual(adb.serial, "B")

        monitor.select_device("A")
        adb.serials = ["B"]
        run_ticks(monitor, 1)
        self.assertEqual(monitor._target_serial, "A")
        self.assertIsNone(adb.serial)

    def test_no_ready_device_clears_the_adb_target_but_not_the_monitor_target(self):
        adb, monitor = self.make([], serial="A")
        monitor.select_device("A")
        run_ticks(monitor, 1)
        self.assertIsNone(adb.serial)
        # current behaviour: the monitor keeps its remembered target for a replug
        self.assertEqual(monitor._target_serial, "A")

    def test_deferred_switch_is_reverted_by_the_stale_monitor_target(self):
        """M2 verification of the M0 deferred-switch regression scenario.

        Even if a switch to B is requested while an operation on A is active, once the
        operation finishes and ADB switches to B, subsequent monitor polls must stay on B
        and never pull the app back to A.
        """
        adb, monitor = self.make(["A", "B"], serial="A")
        monitor.select_device("A")
        operation = adb.begin_operation()

        self.assertFalse(adb.set_serial("B"))
        self.assertEqual(adb.serial, "A")

        run_ticks(monitor, 1)
        self.assertEqual(adb.serial, "A", "a running operation keeps the old target")
        self.assertEqual(set(adb.shell_calls), {"A"})

        adb.end_operation(operation)
        self.assertEqual(adb.serial, "B", "the deferred switch is applied")

        run_ticks(monitor, 1)
        self.assertEqual(
            adb.serial, "B",
            "M2 fixed behaviour: the monitor honors the deferred switch to B",
        )
        self.assertEqual(adb.shell_calls[-1], "B")

    def test_monitor_does_not_switch_while_an_operation_is_pinned(self):
        adb, monitor = self.make(["A", "B"], serial="A")
        operation = adb.begin_operation()          # pinned to A
        monitor.select_device("B")
        run_ticks(monitor, 1)
        self.assertEqual(adb.serial, "A")
        self.assertEqual(set(adb.shell_calls), {"A"})
        adb.end_operation(operation)
        self.assertEqual(adb.serial, "B")
        run_ticks(monitor, 1)
        self.assertEqual(set(adb.shell_calls[-2:]), {"B"})


# ---------------------------------------------------------------------------
# Probe pipeline and diagnostic result structure
# ---------------------------------------------------------------------------
class ProbeContractTests(unittest.TestCase):
    def test_probe_catalogue_is_unique_and_scripted_once_per_probe(self):
        names = [name for name, _, _ in probe_module.PROBES]
        self.assertEqual(len(names), 28)
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(all(pattern for _, _, pattern in probe_module.PROBES))
        for name in names:
            self.assertEqual(probe_module.PROBE_SCRIPT.count(f"t {name} "), 1, name)

    def test_classification_covers_each_documented_outcome(self):
        self.assertEqual(probe_module.classify("uid", 0, "uid=2000(shell)").status, OK)
        self.assertEqual(
            probe_module.classify("uid", 0, "Permission denied").status, RESTRICTED)
        self.assertEqual(
            probe_module.classify("uid", 127, "sh: id: not found").status, UNAVAILABLE)
        self.assertEqual(probe_module.classify("uid", 1, "boom").status, FAILED)
        # a successful exit code with output the probe cannot use is still a failure
        unusable = probe_module.classify("uid", 0, "")
        self.assertEqual(unusable.status, FAILED)
        self.assertEqual(unusable.detail, "no output")

    def test_parse_probes_keeps_only_well_formed_markers(self):
        text = "\n".join([
            "@@uid|0|uid=2000(shell)",
            "@@meminfo|1|Permission denied",
            "garbage line",
            "@@broken|not-a-number|oops",
        ])
        parsed = probe_module.parse_probes(text)
        self.assertEqual(set(parsed), {"uid", "meminfo"})
        self.assertTrue(parsed["uid"].ok)
        self.assertEqual(parsed["meminfo"].status, RESTRICTED)

    def test_run_probes_uses_one_shell_call_and_returns_a_probe_map(self):
        class ProbeAdb(Adb):
            def __init__(self):
                super().__init__("fake-adb")
                self.serial = "A"
                self.scripts = []

            def _run(self, args, stdin=None, timeout=25):
                self.scripts.append((stdin or b"").decode())
                return 0, "@@uid|0|uid=2000(shell)\n@@cpufreq|1|Permission denied"

        adb = ProbeAdb()
        result = probe_module.run_probes(adb, timeout=1)
        self.assertEqual(len(adb.scripts), 1)
        self.assertEqual(set(result), {"uid", "cpufreq"})
        self.assertIsInstance(result["uid"], Probe)
        self.assertTrue(result["uid"].ok)

    def test_probe_script_contains_no_destructive_commands(self):
        script = probe_module.PROBE_SCRIPT
        for forbidden in ("reboot", "wipe", "mkfs", "factory", "pm uninstall",
                          "pm disable", "settings put", "mount -o", "flash "):
            self.assertNotIn(forbidden, script, forbidden)
        # the only write is a throw-away folder that is removed in the same command
        for line in script.splitlines():
            if "rm -rf" in line:
                self.assertIn("/data/local/tmp/rac_probe", line)
                self.assertTrue(line.startswith("t tmp_write "))


class DiagnosticResultContractTests(unittest.TestCase):
    def test_analyze_produces_the_session_payload_shape(self):
        result = analyze(snapshot())
        self.assertIsInstance(result.findings, dict)
        self.assertTrue(result.findings)
        for category, findings in result.findings.items():
            self.assertTrue(findings, category)
            for finding in findings:
                self.assertTrue(finding.detected_condition)
                self.assertTrue(finding.evidence.probe_id)
        self.assertIsInstance(result.recommendations, list)
        self.assertTrue(result.assessment_notes.startswith("Health:"))

    def test_metrics_payload_has_the_stable_keys_the_report_and_history_read(self):
        metrics = snapshot_metrics(snapshot())
        for key in ("cpu_pct", "ram_used_pct", "ram_avail_mb", "batt_level", "batt_temp",
                    "batt_status", "zone_max", "storage_free_gb", "storage_used_pct",
                    "app_count"):
            self.assertIn(key, metrics)

    def test_coverage_counts_every_probe_once(self):
        snap = snapshot()
        result = analyze(snap)
        coverage = result.coverage_inputs
        self.assertEqual(coverage["total"], len(snap.probes))
        self.assertEqual(
            sum(coverage[k] for k in ("ok", "restricted", "unavailable", "failed")),
            coverage["total"],
        )

    def test_health_is_derived_from_the_same_result(self):
        result = analyze(snapshot())
        health = health_for(result)
        self.assertIsInstance(health, HealthAssessment)
        self.assertIsNotNone(health.status)
        self.assertIsNotNone(health.coverage)

    def test_session_dict_is_json_serializable(self):
        payload = analyze(snapshot()).to_dict()
        round_trip = json.loads(json.dumps(payload))
        for key in ("device_serial", "timestamp", "findings", "recommendations", "metrics",
                    "coverage_inputs", "assessment_notes", "session_version", "generator"):
            self.assertIn(key, round_trip)


# ---------------------------------------------------------------------------
# Session history: serialization, loading, limits
# ---------------------------------------------------------------------------
class _FakeResult:
    """Minimal result accepted by save_session (to_dict/metrics/device_serial only)."""

    def __init__(self, serial="S"):
        self.device_serial = serial
        self.metrics: dict = {}

    def to_dict(self):
        return {"device_serial": self.device_serial,
                "timestamp": "2026-01-01T00:00:00+00:00",
                "findings": {}, "recommendations": [], "metrics": {}}


class SessionSerializationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_saved_payload_has_the_documented_fields(self):
        health = HealthAssessment(status=HealthStatus.UNKNOWN)
        path = dh.save_session(self.base, _FakeResult(), health, serial="S")
        self.assertTrue(path.name.startswith("session_"))
        payload = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(payload["schema"], dh.SCHEMA)
        self.assertEqual(payload["serial"], "S")
        self.assertEqual(payload["app_version"], dh.APP_VERSION)
        self.assertIn("saved_at", payload)
        self.assertIn("health", payload)
        self.assertIn("metrics", payload)
        self.assertIn("result", payload)
        self.assertNotIn("correlations", payload, "correlations stay optional")

    def test_correlations_are_stored_when_supplied(self):
        health = HealthAssessment(status=HealthStatus.UNKNOWN)
        path = dh.save_session(self.base, _FakeResult(), health, serial="S",
                               correlations={"correlations": []})
        payload = dh.load_session(path)
        self.assertEqual(payload["correlations"], {"correlations": []})

    def test_load_session_round_trips_and_attaches_the_path(self):
        health = HealthAssessment(status=HealthStatus.UNKNOWN)
        dh.save_session(self.base, _FakeResult(), health, serial="S")
        sessions = dh.list_sessions(self.base, "S")
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0]["serial"], "S")
        self.assertTrue(sessions[0]["_path"].endswith(".json"))

    def test_session_from_another_device_is_ignored(self):
        health = HealthAssessment(status=HealthStatus.UNKNOWN)
        path = dh.save_session(self.base, _FakeResult("T"), health, serial="T")
        (path.parent).rename(self.base / "diagnostics" / dh.serial_slug("S"))
        self.assertEqual(dh.list_sessions(self.base, "S"), [])

    def test_legacy_session_without_schema_still_loads_and_compares(self):
        folder = self.base / "diagnostics" / "S"
        folder.mkdir(parents=True)
        legacy = {
            "serial": "S",
            "saved_at": "2025-01-01T00:00:00+00:00",
            "result": {"timestamp": "2025-01-01T00:00:00+00:00",
                       "findings": {"ME": [{"detected_condition": "RAM high",
                                            "severity": "HIGH", "category": "ME"}]}},
        }
        (folder / "session_legacy.json").write_text(json.dumps(legacy), encoding="utf-8")
        sessions = dh.list_sessions(self.base, "S")
        self.assertEqual(len(sessions), 1, "a legacy payload must not be rejected")
        self.assertNotIn("schema", sessions[0])
        diff = dh.compare(sessions[0], sessions[0])
        self.assertEqual(diff["new"], [])
        self.assertEqual(diff["resolved"], [])
        self.assertEqual(dh.trends(sessions), {})  # no metrics recorded, no invented trend

    def test_unreadable_session_files_are_skipped(self):
        health = HealthAssessment(status=HealthStatus.UNKNOWN)
        dh.save_session(self.base, _FakeResult(), health, serial="S")
        folder = self.base / "diagnostics" / "S"
        (folder / "session_zzz_broken.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(len(dh.list_sessions(self.base, "S")), 1)

    def test_pruning_keeps_the_newest_max_sessions(self):
        self.assertEqual(dh.MAX_SESSIONS, 60)
        health = HealthAssessment(status=HealthStatus.UNKNOWN)
        for _ in range(dh.MAX_SESSIONS + 5):
            dh.save_session(self.base, _FakeResult(), health, serial="S")
        paths = dh.list_session_paths(self.base, "S")
        self.assertEqual(len(paths), dh.MAX_SESSIONS)


class HistoryContractTests(unittest.TestCase):
    """Session-history contract as it exists today (audited for M0, not changed).

    * ``MAX_SESSIONS = 60`` per device; ``_prune`` keeps the 60 newest sessions ordered by
      their stored time (M5; it used file-name order, which could delete a session shown as
      newer), and never deletes unreadable files or another device's records.
    * Files are ``session_<timestamp>.json`` under ``diagnostics/<serial_slug>/``; the serial
      is in the path and re-checked on read, so two devices can never mix.
    * Recurrence: ``recurring(min_runs=3, window=10)`` over the newest ``window`` sessions;
      only ``ACTIONABLE`` severities count (CRITICAL/HIGH/MEDIUM/LOW, never INFORMATIONAL).
    * Different history limits coexist by design:
        - ``list_sessions`` default ``limit=50``;
        - ``latest_and_previous`` reads ``limit=2`` (comparison needs two sessions);
        - ``ui.main_window._history_sessions`` reads ``limit=6`` for the intelligence pass;
        - ``core.insights.HISTORY_WINDOW = 10`` is the recurrence window it passes on.
      Because the UI hands at most 6 sessions to the intelligence pass, the effective
      recurrence window for insights is 6 there, not 10. Recorded as a known mismatch for a
      later milestone; M0 does not standardize it.
    * ``TREND_KEYS`` tracks batt_temp, ram_used_pct, storage_free_gb, cpu_pct, batt_level.
    * Legacy sessions (no ``schema`` key, no ``metrics``/``health``) load, list and compare;
      ``trends`` simply omits metrics that were never recorded.
    """

    def session(self, findings, at="2026-11-20T10:00:00+00:00", metrics=None):
        return {"saved_at": at, "metrics": metrics or {}, "health": {},
                "result": {"timestamp": at, "findings": {"ME": findings}}}

    def finding(self, severity="HIGH"):
        return {"detected_condition": "RAM high", "severity": severity, "category": "ME"}

    def test_tracked_metrics_are_the_documented_set(self):
        self.assertEqual(set(dh.TREND_KEYS),
                         {"batt_temp", "ram_used_pct", "storage_free_gb", "cpu_pct",
                          "batt_level"})
        self.assertEqual(dh.ACTIONABLE, ("CRITICAL", "HIGH", "MEDIUM", "LOW"))

    def test_recurrence_needs_three_runs_within_the_window(self):
        params = inspect.signature(dh.recurring).parameters
        self.assertEqual(params["min_runs"].default, 3)
        self.assertEqual(params["window"].default, 10)

        twice = [self.session([self.finding()]) for _ in range(2)]
        self.assertEqual(dh.recurring(twice), [])

        thrice = [self.session([self.finding()]) for _ in range(3)]
        items = dh.recurring(thrice)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["runs"], 3)

    def test_findings_outside_the_window_do_not_count(self):
        sessions = [self.session([]) for _ in range(10)]
        sessions += [self.session([self.finding()]) for _ in range(7)]
        self.assertEqual(dh.recurring(sessions, window=10), [])
        self.assertTrue(dh.recurring(sessions, window=17))

    def test_informational_findings_never_become_recurring_problems(self):
        sessions = [self.session([self.finding("INFORMATIONAL")]) for _ in range(5)]
        self.assertEqual(dh.recurring(sessions), [])

    def test_compare_reports_only_the_documented_keys(self):
        empty = self.session([])
        populated = self.session([self.finding()], metrics={"batt_temp": 30})
        diff = dh.compare(empty, populated)
        self.assertEqual(set(diff), {"previous_at", "current_at", "new", "resolved",
                                     "changed", "metric_deltas", "summary_deltas"})
        self.assertEqual(diff["new"][0]["finding"], "RAM high")

    def test_history_limits_used_by_each_consumer_are_characterized(self):
        self.assertEqual(insights.HISTORY_WINDOW, 10)
        self.assertEqual(
            inspect.signature(dh.recurring).parameters["window"].default,
            insights.HISTORY_WINDOW,
            "insights must use the same recurrence window as the history page",
        )
        self.assertEqual(inspect.signature(dh.list_sessions).parameters["limit"].default, 50)

    def test_list_sessions_honours_its_limit(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base, health = Path(tmp.name), HealthAssessment(status=HealthStatus.UNKNOWN)
        for _ in range(8):
            dh.save_session(base, _FakeResult(), health, serial="S")
        self.assertEqual(len(dh.list_sessions(base, "S", limit=6)), 6)
        self.assertEqual(len(dh.list_sessions(base, "S", limit=2)), 2)
        latest, previous = dh.latest_and_previous(base, "S")
        self.assertIsNotNone(latest)
        self.assertIsNotNone(previous)
        self.assertNotEqual(latest["_path"], previous["_path"])


# ---------------------------------------------------------------------------
# Report structure
# ---------------------------------------------------------------------------
class ReportContractTests(unittest.TestCase):
    def setUp(self):
        self.diag_snapshot = snapshot()
        self.info = self.diag_snapshot.info
        self.result = analyze(self.diag_snapshot)
        self.report = build_report(self.info, self.result, self.diag_snapshot.live)

    def test_report_has_the_stable_top_level_keys(self):
        for key in ("report_version", "application", "generated_at", "generated_at_local",
                    "device", "android", "hardware", "health", "summary", "findings",
                    "recommendations", "restricted_and_unavailable", "metrics",
                    "capabilities", "change_history", "limitations", "extra",
                    "executive_summary"):
            self.assertIn(key, self.report)
        self.assertEqual(self.report["report_version"], "1.1")
        self.assertEqual(self.report["device"]["serial"], "S")

    def test_every_finding_row_names_its_evidence(self):
        self.assertTrue(self.report["findings"])
        for row in self.report["findings"]:
            self.assertTrue(row["evidence"]["probe"])
            self.assertTrue(row["finding"])
            self.assertIn(row["severity"], ("CRITICAL", "HIGH", "MEDIUM", "LOW",
                                            "INFORMATIONAL"))

    def test_summary_counts_match_the_findings(self):
        counts = summary_counts(self.result)
        self.assertEqual(counts["total"], len(self.report["findings"]))
        self.assertEqual(self.report["summary"]["total"], counts["total"])

    def test_executive_summary_is_explicitly_not_a_diagnosis(self):
        summary = self.report["executive_summary"]
        self.assertTrue(summary["not_a_diagnosis"])
        self.assertTrue(summary["headline"])
        self.assertIn(self.report["health"]["status"], ("HEALTHY", "WARNING", "CRITICAL",
                                                        "UNKNOWN"))

    def test_renderers_emit_their_documented_sections(self):
        txt = render_txt(self.report)
        html = render_html(self.report)
        for heading in ("EXECUTIVE SUMMARY", "DEVICE", "HEALTH", "FINDINGS", "LIMITATIONS"):
            self.assertIn(heading, txt)
        self.assertTrue(html.startswith("<!DOCTYPE html>"))
        self.assertIn("</html>", html)
        self.assertIn("diagnostic report", html)

    def test_reports_are_additive_and_never_overwrite(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        first = write_report(folder, self.report, "json")
        second = write_report(folder, self.report, "json")
        self.assertNotEqual(first, second)
        self.assertEqual(len(list(folder.glob("diagnostic_*.json"))), 2)
        written = generate_reports(folder, self.report)
        self.assertEqual(len(written), 3)
        self.assertEqual({p.suffix for p in written}, {".txt", ".json", ".html"})

    def test_unsupported_format_is_rejected(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with self.assertRaises(ValueError):
            write_report(Path(tmp.name), self.report, "pdf")


# ---------------------------------------------------------------------------
# UI page registry / navigation contract
# ---------------------------------------------------------------------------
@unittest.skipUnless(HAS_QT, "PySide6 is not installed in this environment")
class NavigationContractTests(unittest.TestCase):
    def test_sections_declare_the_expected_pages_in_order(self):
        keys = [key for _section, items in SECTIONS for key, _title in items]
        self.assertEqual(keys, EXPECTED_PAGE_KEYS)
        self.assertEqual(len(keys), len(set(keys)), "no page key may appear twice")

    def test_every_section_has_at_least_one_page(self):
        for section, items in SECTIONS:
            self.assertTrue(section)
            self.assertTrue(items, section)

    def test_the_unreachable_connectivity_page_is_not_in_navigation(self):
        keys = {key for _section, items in SECTIONS for key, _title in items}
        self.assertIn("network", keys)
        self.assertNotIn("connectivity", keys)


# ---------------------------------------------------------------------------
# Safety and compatibility contracts
# ---------------------------------------------------------------------------
class SafetyContractTests(unittest.TestCase):
    def test_write_registry_is_confined_to_settings_namespaces(self):
        self.assertTrue(TWEAKS)
        for tweak in TWEAKS:
            self.assertTrue(tweak.settings, tweak.id)
            for namespace, key, value, _default in tweak.settings:
                self.assertIn(namespace, ("global", "secure", "system"), tweak.id)
                self.assertTrue(key)
                self.assertIsInstance(value, str)
            self.assertIn(tweak.safety, SAFETY_LEVELS, tweak.id)

    def test_action_registry_cannot_grow_a_destructive_command_silently(self):
        scripts = {action.id: action.script for action in ACTIONS}
        self.assertEqual(scripts, {
            "trim_cached": "am kill-all",
            "dexopt": "cmd package bg-dexopt-job",
            "trim_storage": "sm idle-maint run",
        })
        for script in scripts.values():
            for forbidden in ("reboot", "wipe", "format", "mkfs", "rm -rf", "pm uninstall",
                              "pm clear", "settings put"):
                self.assertNotIn(forbidden, script)

    def test_android_version_gate_still_marks_tweaks_unsupported(self):
        standby = next(t for t in TWEAKS if t.id == "app_standby")
        self.assertEqual(tweak_safety(standby, 20), UNSUPPORTED)
        self.assertEqual(tweak_safety(standby, 35), standby.safety)

    def test_app_manager_refuses_system_packages_and_shell_metacharacters(self):
        from core.apps import AppManager

        class AppAdb(Adb):
            def __init__(self):
                super().__init__("fake-adb")
                self.serial = "A"
                self.scripts = []

            def _run(self, args, stdin=None, timeout=25):
                self.scripts.append((stdin or b"").decode())
                return 0, "package:android\nSuccess"

        manager = AppManager(AppAdb())
        ok, message = manager.uninstall("com.android.settings")
        self.assertFalse(ok)
        self.assertIn("refused", message.lower())
        with self.assertRaises(Exception):
            manager.uninstall("bad;rm -rf /")

    def test_diagnostics_engine_never_claims_root_or_automatic_repair(self):
        result = analyze(snapshot())
        text = " ".join(
            f"{f.detected_condition} {f.explanation} {' '.join(f.recommended_actions)}"
            for rows in result.findings.values() for f in rows
        ).lower()
        for forbidden in ("reboot the device", "factory reset", "wipe data", "root required"):
            self.assertNotIn(forbidden, text)
        self.assertTrue(any("does not use" in f.explanation.lower()
                            or "restricted" in f.detected_condition.lower()
                            for rows in result.findings.values() for f in rows))


if __name__ == "__main__":
    unittest.main()
