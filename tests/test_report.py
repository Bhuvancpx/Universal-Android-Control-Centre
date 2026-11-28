"""Report generation tests: JSON structure, TXT/HTML content, escaping and resources,
and intelligence ownership contract (reuse vs. fallback build)."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core import APP_VERSION
from core.report import build_report, generate_reports, render_html, render_txt, write_report
from core.diagnostics_engine import analyze, health_for
from tests.test_diagnostics_engine import snapshot


class ReportIntelligenceContractTests(unittest.TestCase):
    """Verify the intelligence ownership contract in build_report().

    When intelligence is passed it is reused; when it is None the function falls back to
    building intelligence from the raw data it already holds. Those two paths are asserted
    by spying on ``DeviceIntelligence.build`` rather than by comparing report output.
    """

    def setUp(self):
        self.snap = snapshot()
        self.result = analyze(self.snap)

    def test_supplied_intelligence_is_reused_and_not_rebuilt(self):
        intel = mock.MagicMock()
        with mock.patch("core.report.DeviceIntelligence.build") as build:
            build_report(self.snap.info, self.result, self.snap.live, [],
                        self.snap.adapter, self.snap.caps,
                        intelligence=intel)
        build.assert_not_called()

    def test_missing_intelligence_triggers_a_fallback_build(self):
        with mock.patch("core.report.DeviceIntelligence.build", return_value=mock.MagicMock()) as build:
            build_report(self.snap.info, self.result, self.snap.live, [],
                        self.snap.adapter, self.snap.caps,
                        intelligence=None)
        build.assert_called_once()


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.snap = snapshot()
        self.result = analyze(self.snap)
        self.report = build_report(self.snap.info, self.result, self.snap.live, [],
                                   self.snap.adapter, self.snap.caps)

    def test_report_contains_the_required_sections(self):
        r = self.report
        for key in ("application", "generated_at", "generated_at_local", "device", "android",
                    "hardware", "health", "summary", "findings", "recommendations",
                    "restricted_and_unavailable", "metrics", "limitations"):
            self.assertIn(key, r)
        self.assertEqual(r["application"]["version"], APP_VERSION)
        self.assertEqual(r["device"]["model"], "Redmi A5")
        self.assertEqual(r["android"]["sdk"], 35)
        self.assertTrue(r["generated_at"])
        self.assertTrue(r["findings"])

    def test_restricted_metrics_are_listed_separately(self):
        statuses = {row["status"] for row in self.report["restricted_and_unavailable"]}
        self.assertTrue(statuses & {"UNAVAILABLE", "NOT_PROBED", "UNSUPPORTED"})
        for row in self.report["restricted_and_unavailable"]:
            self.assertTrue(row["limitation"] or row["explanation"])

    def test_health_and_summary_match_the_findings(self):
        self.assertEqual(self.report["health"]["status"],
                         health_for(self.result).status.name)
        counted = sum(v for k, v in self.report["summary"].items() if k != "total")
        self.assertEqual(counted, len(self.report["findings"]))

    def test_json_round_trip_keeps_findings(self):
        payload = json.loads(json.dumps(self.report))
        self.assertEqual(len(payload["findings"]), len(self.report["findings"]))
        first = payload["findings"][0]
        for key in ("category", "severity", "confidence", "status", "finding", "explanation",
                    "evidence", "impact", "reversible", "limitation"):
            self.assertIn(key, first)

    def test_txt_report_has_all_sections(self):
        txt = render_txt(self.report)
        for section in ("DEVICE", "ANDROID", "HARDWARE", "HEALTH", "FINDINGS",
                        "RECOMMENDATIONS", "RESTRICTED / UNAVAILABLE METRICS", "LIMITATIONS"):
            self.assertIn(section, txt)
        self.assertIn("Redmi A5", txt)
        self.assertIn(APP_VERSION, txt)
        self.assertIn("Unisoc T7250", txt)          # vendor-published, labelled separately

    def test_html_is_escaped_and_complete(self):
        self.report["device"]["title"] = "<script>alert(1)</script>"
        html = render_html(self.report)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("<h2>Findings</h2>", html)
        self.assertIn("<h2>Restricted / unavailable metrics</h2>", html)
        self.assertIn("</html>", html)

    def test_generate_all_formats(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = generate_reports(tmp, self.report)
            self.assertEqual([p.suffix for p in paths], [".txt", ".json", ".html"])
            for p in paths:
                self.assertTrue(p.exists() and p.stat().st_size > 500, p)

    def test_serial_is_sanitised_in_the_filename(self):
        self.report["device"]["serial"] = "192.168.1.5:5555"
        with tempfile.TemporaryDirectory() as tmp:
            path = write_report(tmp, self.report, "txt")
        self.assertIn("192.168.1.5_5555", path.name)
        self.assertNotIn(":", path.name)

    def test_unsupported_format_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                write_report(tmp, self.report, "pdf")


class EmptyReportTests(unittest.TestCase):
    def test_report_without_device_or_findings_still_renders(self):
        report = build_report(None, __import__("core.diagnostics", fromlist=["DiagnosticResult"])
                              .DiagnosticResult(device_serial=""), {}, [])
        self.assertFalse(report["device"]["reported"])
        txt = render_txt(report)
        self.assertIn("No device information was collected.", txt)
        self.assertIn("LIMITATIONS", txt)
        self.assertTrue(render_html(report))


if __name__ == "__main__":
    unittest.main()
