"""Diagnostic intelligence: summary indicators, filterable findings and an evidence panel."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QLineEdit, QWidget

from core.diagnostics import FindingCategory, FindingSeverity, FindingStatus
from .. import theme
from ..widgets import (Badge, Card, Collapsible, ResponsiveGrid, ResponsiveSplitter, ScoreCard,
                       button, fill_table, fit_table, hbox, label, make_table, scrollable, vbox)

SEV_ORDER = [FindingSeverity.CRITICAL, FindingSeverity.HIGH, FindingSeverity.MEDIUM,
             FindingSeverity.LOW, FindingSeverity.INFORMATIONAL]
ISSUE_LEVELS = (FindingSeverity.CRITICAL, FindingSeverity.HIGH,
                FindingSeverity.MEDIUM, FindingSeverity.LOW)
CATEGORY_LABELS = {
    FindingCategory.HW: "Hardware", FindingCategory.SW: "System configuration",
    FindingCategory.NW: "Network", FindingCategory.TH: "Thermal", FindingCategory.BA: "Battery",
    FindingCategory.ME: "Memory", FindingCategory.AU: "Audio", FindingCategory.WI: "Wi-Fi",
    FindingCategory.BT: "Bluetooth", FindingCategory.STORAGE: "Storage",
    FindingCategory.CPU: "CPU", FindingCategory.GPU: "GPU", FindingCategory.APPS: "Apps",
    FindingCategory.SERVICES: "Android services", FindingCategory.COMPAT: "Compatibility",
}


class DiagnosticsPage(QWidget):
    run_requested = Signal()
    cancel_requested = Signal()
    report_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._findings: list = []
        self._shown: list = []
        self._result = None

        title = label("Diagnostic intelligence", "h1")
        title.setWordWrap(False)          # keep the heading on one line next to the action buttons
        sub = label("Evidence-based analysis: what was measured, what it means and what Android "
                    "would not let this tool verify.", "note")
        self.run_btn = button("Run diagnostics", self.run_requested.emit, "primary",
                              "Read-only: properties, one live sample and capability probes.")
        self.cancel_btn = button("Cancel", self.cancel_requested.emit, "ghost",
                                 "Cancel the running diagnostics pass cleanly.")
        self.cancel_btn.hide()
        self.report_btn = button("Generate report", self.report_requested.emit, "ghost")
        self.state_badge = Badge("Not run", "muted")
        top = hbox(title, None, self.state_badge, self.run_btn, self.cancel_btn, self.report_btn, spacing=10)
        self.summary = label("Run diagnostics to collect findings for the selected device.", "note")

        # headline indicators
        self.c_health = ScoreCard(
            "Device health", "not run", "measured problems only",
            hint="0-100 score from the severity of measured findings. Unavailable metrics are "
                 "never scored as healthy, so missing evidence cannot raise the score.")
        self.c_coverage = ScoreCard(
            "Diagnostic coverage", "-", "no probes have run yet", "%",
            hint="Share of capability probes with usable data. Restricted and failed probes are "
                 "reported as not assessed - never as verified.")
        self.c_confidence = ScoreCard(
            "Confidence", "-", "no evidence collected yet", "%",
            hint="How verifiable the evidence is (verified > reported > estimated). Independent "
                 "of device health.")
        self.c_issues = ScoreCard(
            "Issues", "-", "actionable findings by severity",
            hint="Critical, high, medium and low findings from the last run; informational "
                 "findings are listed below but not counted.")
        grid = ResponsiveGrid((self.c_health, self.c_coverage, self.c_confidence, self.c_issues),
                              min_column=156)
        self.explain = label(
            "Device health scores measured problems only; diagnostic coverage is the share of "
            "probes that returned usable data (restricted and failed probes are not assessed); "
            "confidence describes how verifiable the evidence is. The three numbers are "
            "independent and are never adjusted to look better.", "note")

        # filters
        self.sev_filter = QComboBox()
        self.sev_filter.addItem("All severities", None)
        for sev in SEV_ORDER:
            self.sev_filter.addItem(sev.name.title(), sev.name)
        self.cat_filter = QComboBox()
        self.cat_filter.addItem("All categories", None)
        for cat in sorted(FindingCategory, key=lambda c: CATEGORY_LABELS.get(c, c.name)):
            self.cat_filter.addItem(CATEGORY_LABELS.get(cat, cat.name.title()), cat.name)
        self.status_filter = QComboBox()
        self.status_filter.addItem("All statuses", None)
        for status in FindingStatus:
            self.status_filter.addItem(status.name.replace("_", " ").title(), status.name)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter findings...")
        self.search.setClearButtonEnabled(True)
        for widget in (self.sev_filter, self.cat_filter, self.status_filter, self.search):
            if isinstance(widget, QComboBox):
                widget.currentIndexChanged.connect(lambda _i: self._render())
            else:
                widget.textChanged.connect(lambda _t: self._render())
        self.showing = label("", "faint")
        filters = hbox(self.sev_filter, self.cat_filter, self.status_filter, self.search,
                       None, self.showing, spacing=8)

        # findings table and detail
        self.table = make_table(["Severity", "Category", "Finding", "Status", "Confidence"])
        fit_table(self.table, stretch_col=2)
        self.table.itemSelectionChanged.connect(self._show_selected)
        table_card = Card("Findings")
        table_card.add(self.table, 1)

        self.d_title = label("Select a finding", "h2")
        self.d_meta = label("", "note")
        self.d_explain = label("", "note")
        self.d_impact = label("", "note")
        self.d_causes = label("", "note")
        self.d_actions = label("", "note")
        self.d_limit = label("", "note")
        self.evidence = Collapsible()
        detail_card = Card("Explanation and evidence")
        for widget in (self.d_title, self.d_meta, self.d_explain, self.d_impact,
                       self.d_causes, self.d_actions, self.d_limit, self.evidence):
            detail_card.add(widget)
        detail_card.add_stretch()

        split = ResponsiveSplitter((660, 400), threshold=900)
        split.addWidget(table_card)
        split.addWidget(scrollable(detail_card))

        self.recs = label("Recommendations appear here after a run.", "note")
        rec_card = Card("Recommendations")
        rec_card.add(self.recs)

        self.intel_summary = label(
            "Correlations, contradictions and insights appear here after a run.", "note")
        intel_card = Card("Intelligence summary")
        intel_card.add(self.intel_summary)

        explain_card = Card("What each number measures")
        explain_card.add(self.explain)

        content = QWidget()
        root = vbox(top, self.summary, grid, explain_card, filters, split, rec_card, intel_card,
                    margins=(22, 18, 22, 18), spacing=12)
        root.setStretch(5, 1)
        content.setLayout(root)
        outer = vbox(margins=(0, 0, 0, 0))
        outer.addWidget(scrollable(content))
        self.setLayout(outer)

    # -------------------------------------------------------------- lifecycle
    def reset(self):
        self._findings = []
        self._shown = []
        self._result = None
        self.table.setRowCount(0)
        self.state_badge.set_tone("muted", "Not run")
        self.summary.setText("Run diagnostics to collect findings for the selected device.")
        self.recs.setText("Recommendations appear here after a run.")
        self.intel_summary.setText(
            "Correlations, contradictions and insights appear here after a run.")
        for card in (self.c_coverage, self.c_confidence, self.c_issues):
            card.set_value(None, "no diagnostics yet")
        self.c_coverage.set_value(None, "no probes ran - nothing was assessed")
        self.c_confidence.set_value(None, "no evidence collected yet")
        self.c_health.set_value("not run", "Run diagnostics to measure this device.", tone="muted")
        self._clear_detail()
        self.showing.setText("")

    def set_running(self, running: bool):
        self.run_btn.setEnabled(not running)
        self.run_btn.setText("Running diagnostics..." if running else "Run diagnostics")
        self.cancel_btn.setVisible(running)
        self.cancel_btn.setEnabled(running)
        if running:
            self.state_badge.set_tone("info", "Probing device")
            self.summary.setText("Collecting properties, a live sample and capability probes. "
                                 "This can take up to a minute on a phone.")

    def set_progress(self, percent: int, message: str = ""):
        self.state_badge.set_tone("info", f"Probing {percent}%")
        if message:
            self.summary.setText(message)

    def set_cancelled(self, reason: str = ""):
        self.run_btn.setEnabled(True)
        self.run_btn.setText("Run diagnostics")
        self.cancel_btn.hide()
        self.state_badge.set_tone("warn", "Cancelled")
        self.summary.setText(f"Diagnostics cancelled: {reason}" if reason else "Diagnostics cancelled.")

    def set_error(self, message: str):
        self.cancel_btn.hide()
        self.state_badge.set_tone("bad", "Failed")
        self.summary.setText(message)

    # ------------------------------------------------------------------ data
    def set_intelligence(self, intelligence):
        """Summarise what the reasoning and insight engines concluded for this session."""
        reasoning = getattr(intelligence, "reasoning", None)
        insights = getattr(intelligence, "insights", None)
        if reasoning is None and insights is None:
            self.intel_summary.setText(
                "Correlations, contradictions and insights appear here after a run.")
            return
        correlations = (reasoning.correlations.correlations if reasoning else ()) or ()
        high = (reasoning.correlations.high_priority if reasoning else 0) or 0
        bits = [f"{len(correlations)} correlation{'s' if len(correlations) != 1 else ''}"
                + (f" ({high} high priority)" if high else "")]
        if reasoning is not None and reasoning.contradictions:
            bits.append(f"{len(reasoning.contradictions)} contradiction(s) between readable values")
        if reasoning is not None and reasoning.root_causes:
            bits.append(f"{len(reasoning.root_causes)} shared measurement source(s)")
        if insights is not None:
            bits.append(f"{len(insights.insights)} insight(s)")
            if insights.insights:
                top = insights.insights[0]
                bits.append(f"Top insight: [{top.priority}] {top.title} - {top.summary}")
        self.intel_summary.setText("\n".join(bits) +
                                   "\nOpen Device intelligence for evidence, unknown data and "
                                   "the recommendations with their risk class.")

    def set_result(self, result, health=None):
        self._result = result
        findings = [f for findings in result.findings.values() for f in findings]
        findings.sort(key=lambda f: (SEV_ORDER.index(f.severity), f.category.name))
        self._findings = findings
        status = health.status.name.lower() if health else "unknown"
        tone = theme.HEALTH_TONE.get(status, "muted")
        score = getattr(health, "score", None)
        self.state_badge.set_tone(tone, f"Health: {status}"
                                   + (f" ({score})" if score is not None else ""))

        coverage = getattr(health, "coverage", None)
        conf = getattr(health, "confidence", None)
        detail = getattr(health, "coverage_detail", {}) or {}
        self.c_health.set_value(score if score is not None else status.upper(),
                                f"{status.upper()}" + (" · not scorable from the evidence"
                                                       if score is None else " · measured problems only"),
                                tone=tone, suffix="/100" if score is not None else "")
        if coverage is not None:
            self.c_coverage.set_value(
                coverage,
                f"{detail.get('restricted', 0)} restricted · {detail.get('failed', 0)} failed · "
                f"{detail.get('unknown', 0)} not assessed",
                tone="ok" if coverage >= 80 else "warn" if coverage >= 50 else "bad")
            self.c_coverage.setToolTip(
                f"{coverage}% of capability probes returned usable data: "
                f"{detail.get('verified', 0)} verified, {detail.get('reported', 0)} reported, "
                f"{detail.get('estimated', 0)} estimated. Restricted and failed probes are not "
                "counted as assessed.")
        else:
            self.c_coverage.set_value(None, "no probes ran - nothing was assessed")
        if conf is not None:
            self.c_confidence.set_value(conf, "verified and reported evidence only",
                                        tone="ok" if conf >= 85 else "warn" if conf >= 60 else "bad")
        else:
            self.c_confidence.set_value(None, "no evidence collected")
        issues = sum(len(result.get_findings_by_severity(sev)) for sev in ISSUE_LEVELS)
        i_tone = ("bad" if result.get_findings_by_severity(FindingSeverity.CRITICAL) else
                  "warn" if result.get_findings_by_severity(FindingSeverity.HIGH) else
                  "info" if issues else "ok")
        self.c_issues.set_value(issues, "actionable findings", tone=i_tone)

        restricted = sum(1 for f in findings if f.restricted_verification)
        verb = "involves" if restricted == 1 else "involve"
        self.summary.setText(
            f"{len(findings)} findings · {restricted} {verb} Android restrictions (not faults) · "
            f"{detail.get('verified', 0)} verified, {detail.get('reported', 0)} reported, "
            f"{detail.get('estimated', 0)} estimated · "
            f"run at {result.timestamp.strftime('%Y-%m-%d %H:%M:%S')}")
        recs = result.recommendations
        self.recs.setText("\n".join(f"• {r.title} — {r.description}" for r in recs[:8])
                          if recs else
                          "No recommendations: nothing was detected that warrants a change.")
        self._render()

    def _visible(self):
        sev = self.sev_filter.currentData()
        cat = self.cat_filter.currentData()
        status = self.status_filter.currentData()
        text = self.search.text().strip().lower()
        out = []
        for f in self._findings:
            if sev and f.severity.name != sev:
                continue
            if cat and f.category.name != cat:
                continue
            if status and f.status.name != status:
                continue
            if text and text not in (f.detected_condition + " " + f.explanation).lower():
                continue
            out.append(f)
        return out

    def _render(self):
        rows, colors, shown = [], {}, []
        for f in self._visible():
            rows.append([f.severity.name.title(),
                         CATEGORY_LABELS.get(f.category, f.category.name.title()),
                         f.detected_condition,
                         f.status.name.replace("_", " ").title(),
                         f.confidence.name.title()])
            colors[(len(rows) - 1, 0)] = theme.SEVERITY_COLORS.get(f.severity.name, theme.MUTED)
            colors[(len(rows) - 1, 3)] = theme.STATUS_COLORS.get(f.status.name, theme.MUTED)
            shown.append(f)
        fill_table(self.table, rows, colors)
        self._shown = shown
        self.showing.setText(f"{len(shown)} of {len(self._findings)}")
        if shown:
            self.table.selectRow(0)
        else:
            self._clear_detail()
            self.d_title.setText("No findings match these filters")
            self.d_title.setVisible(True)

    def _set(self, widget, text: str):
        widget.setText(text)
        widget.setVisible(bool(text))

    def _clear_detail(self):
        for widget in (self.d_title, self.d_meta, self.d_explain, self.d_impact,
                       self.d_causes, self.d_actions, self.d_limit):
            widget.setText("")
            widget.setVisible(False)
        self.evidence.set_text("")
        self.evidence.set_open(False)

    def _show_selected(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self._shown):
            return
        f = self._shown[row]
        self.d_title.setText(f.detected_condition)
        bits = [CATEGORY_LABELS.get(f.category, f.category.name.title()),
                f.severity.name,
                f.status.name.replace("_", " ").title(),
                f"{f.confidence.name.lower()} confidence"]
        if f.restricted_verification:
            bits.append("Android restriction - verification incomplete")
        self.d_meta.setText(" · ".join(bits))
        self.d_explain.setText(f.explanation or "No further explanation recorded.")
        causes = "; ".join(f.possible_causes)
        actions = list(f.recommended_actions)
        reversible = ("reversible" if f.reversible else
                      "not reversible" if f.reversible is False else "reversibility not applicable")
        self.d_actions.setText(("Recommendation: " + "; ".join(actions) + f"  ({reversible})")
                               if actions else f"No action required ({reversible}).")
        for widget in (self.d_title, self.d_meta, self.d_explain, self.d_impact,
                       self.d_causes, self.d_actions, self.d_limit):
            widget.setVisible(True)
        self._set(self.d_impact, f"Possible impact: {f.impact}" if f.impact else "")
        self._set(self.d_causes, f"Possible causes: {causes}" if causes else "")
        self._set(self.d_limit, f"Diagnostic limitation: {f.limitation}" if f.limitation else "")
        self.evidence.set_text(
            f"probe: {f.evidence.probe_id or 'none'}\n"
            f"raw reference: {f.evidence.raw_reference or 'none stored'}\n"
            f"detected at: {f.evidence.detected_at.isoformat()}"
            + (f"\npossible causes: {causes}" if causes else ""))
