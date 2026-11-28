"""Device intelligence: correlations between measurements, with evidence and unknowns.

The page never reads the device and never analyses anything itself: it renders a
:class:`core.correlation_engine.CorrelationReport` that the main window produced from the last
diagnostic result, and asks for a re-analysis (of already-collected data) through a signal.
"""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from core.correlation_engine import (
    CATEGORY_LABELS,
    CorrelationConfidence,
    CorrelationReport,
    CorrelationSeverity,
)
from .. import theme
from ..widgets import (Badge, Card, ResponsiveGrid, ScoreCard, button, fill_table, fit_table, hbox,
                       label, make_table, scrollable, vbox)

SEVERITY_ORDER = [CorrelationSeverity.CRITICAL, CorrelationSeverity.HIGH,
                  CorrelationSeverity.MEDIUM, CorrelationSeverity.LOW,
                  CorrelationSeverity.INFORMATIONAL]
SEVERITY_TONE = {
    CorrelationSeverity.CRITICAL: "bad",
    CorrelationSeverity.HIGH: "warn",
    CorrelationSeverity.MEDIUM: "warn",
    CorrelationSeverity.LOW: "info",
    CorrelationSeverity.INFORMATIONAL: "muted",
}
CONFIDENCE_TONE = {
    CorrelationConfidence.HIGH: "ok",
    CorrelationConfidence.MEDIUM: "info",
    CorrelationConfidence.LOW: "muted",
}
EMPTY_MESSAGE = ("No meaningful relationships were identified from the available diagnostic data. "
                 "A correlation needs at least two readable signals that agree; run diagnostics on a "
                 "connected device, or check the Diagnostics page for restricted metrics.")
NOT_ANALYSED = ("Run diagnostics to collect the data this page correlates. Nothing is measured "
                "here: the analysis only uses results that already exist.")


class CorrelationCard(Card):
    """One correlation: title, severity and confidence badges, evidence and next step."""

    def __init__(self, correlation, parent=None):
        super().__init__("", parent)
        self.correlation = correlation
        head = QHBoxLayout()
        head.setSpacing(8)
        self.title = label(correlation.title, "h2")
        self.title.setWordWrap(True)
        self.sev_badge = Badge(correlation.severity.name.title(),
                               SEVERITY_TONE.get(correlation.severity, "muted"))
        self.sev_badge.setToolTip("Severity: how much it matters if the relationship is real.")
        self.conf_badge = Badge(f"{correlation.confidence.name.title()} confidence",
                                CONFIDENCE_TONE.get(correlation.confidence, "muted"))
        self.conf_badge.setToolTip("Confidence: how well the readable evidence supports the "
                                   "relationship. Severity and confidence are independent.")
        head.addWidget(self.title, 1)
        head.addWidget(self.sev_badge, 0)
        head.addWidget(self.conf_badge, 0)
        self.add(head)

        self.meta = label(f"{CATEGORY_LABELS.get(correlation.category, correlation.category.name)}"
                          + (" · historical session" if correlation.stale else ""), "faint")
        self.add(self.meta)
        self.explanation = label(correlation.explanation, "note")
        self.add(self.explanation)

        self.evidence = label(
            "Supporting evidence\n" + "\n".join(
                f"• {e.label}: {e.value}" + ("" if e.measured else "  (context, not a verification)")
                for e in correlation.evidence), "note")
        self.add(self.evidence)

        if correlation.missing_evidence:
            self.missing = label(
                "What is still unknown\n" + "\n".join(f"• {m}" for m in correlation.missing_evidence),
                "faint")
            self.add(self.missing)

        if correlation.recommended_investigation:
            self.investigate = label(
                "Recommended investigation\n" + "\n".join(
                    f"• {step}" for step in correlation.recommended_investigation), "note")
            self.add(self.investigate)


class IntelligencePage(QWidget):
    """Correlation overview, severity filter and correlation cards."""

    refresh_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._report: CorrelationReport | None = None
        self._cards: list[CorrelationCard] = []
        self._intel = None

        title = label("Device intelligence", "h1")
        sub = label("Relationships between the values UACC already measured. These are correlations, "
                    "not confirmed diagnoses: each card states its evidence and what could not be "
                    "verified.", "note")
        self.refresh_btn = button("Analyse latest results", self.refresh_requested.emit, "primary",
                                  "Re-analyses the last diagnostic result. No ADB command is run.")
        self.state_badge = Badge("Not analysed", "muted")
        top = hbox(title, None, self.state_badge, self.refresh_btn, spacing=10)
        self.summary = label(NOT_ANALYSED, "note")

        self.c_total = ScoreCard("Correlations", "-", "relationships identified",
                                 hint="One card per relationship between at least two readable "
                                      "signals. A single value is never turned into a correlation.")
        self.c_high = ScoreCard("High priority", "-", "critical and high severity",
                                hint="Severity describes how much the relationship matters if it is "
                                     "real. It is independent of confidence.")
        self.c_medium = ScoreCard("Medium priority", "-", "medium severity",
                                  hint="Worth investigating, but not an emergency.")
        self.c_info = ScoreCard("Informational", "-", "low and informational",
                                hint="Context and observation-only relationships, including reduced "
                                     "diagnostic coverage.")
        self.c_insights = ScoreCard("Insights", "-", "no analysis yet",
                                    hint="Actionable insights derived from the profile, capabilities, "
                                         "findings, correlations and session history.")
        self.c_caps = ScoreCard("Capabilities", "-", "no probe has run",
                                hint="Capabilities whose probes returned usable data. Restricted and "
                                     "untested capabilities are counted separately and never as working.")
        grid = ResponsiveGrid((self.c_total, self.c_high, self.c_medium, self.c_info,
                               self.c_insights, self.c_caps), min_column=156)

        self.filter = QComboBox()
        self.filter.addItem("All findings", None)
        for sev in SEVERITY_ORDER:
            self.filter.addItem(sev.name.title(), sev.name)
        self.filter.currentIndexChanged.connect(lambda _i: self._render())
        self.showing = label("", "faint")
        self.intel_state = label("", "faint")
        filters = hbox(self.filter, None, self.showing, self.intel_state, spacing=8)

        self.empty = label(EMPTY_MESSAGE, "empty")
        self.cards_host = QWidget()
        self.cards_layout = QVBoxLayout(self.cards_host)
        self.cards_layout.setContentsMargins(0, 0, 0, 0)
        self.cards_layout.setSpacing(10)

        self.insight_body = label("", "note")
        insights_card = Card("What the engines concluded")
        insights_card.add(self.insight_body)

        self.cap_badge = Badge("not probed", "muted")
        self.cap_table = make_table(["Capability", "Status", "Evidence"])
        fit_table(self.cap_table, stretch_col=2)
        cap_card = Card("Capability intelligence")
        cap_card.add(hbox(self.cap_badge, None, spacing=8))
        cap_card.add(self.cap_table)

        self.profile_body = label("", "note")
        self.mfr_body = label("", "note")
        profile_card = Card("Structured profile and manufacturer")
        profile_card.add(self.profile_body)
        profile_card.add(self.mfr_body)

        self.reasoning_body = label("", "note")
        reasoning_card = Card("Contradictions, shared sources and history")
        reasoning_card.add(self.reasoning_body)

        note_card = Card("How to read this page")
        note_card.add(label(
            "Severity and confidence are separate: a high-confidence correlation can still be "
            "informational, and a severe-sounding relationship with weak evidence is reported as "
            "low confidence. Missing, restricted, unavailable or stale data is listed as unknown and "
            "is never counted as support. This page changes nothing on the device; every step it "
            "suggests is informational and under your control.", "note"))

        content = QWidget()
        root = vbox(top, self.summary, grid, filters, self.empty, self.cards_host,
                    insights_card, cap_card, profile_card, reasoning_card, note_card,
                    margins=(22, 18, 22, 18), spacing=12)
        content.setLayout(root)
        outer = vbox(margins=(0, 0, 0, 0))
        outer.addWidget(scrollable(content))
        self.setLayout(outer)
        self._show_empty(NOT_ANALYSED)

    # ------------------------------------------------------------------ state
    def report(self) -> CorrelationReport | None:
        return self._report

    def cards(self) -> list[CorrelationCard]:
        return list(self._cards)

    def on_shown(self):
        """Re-render the stored report; never triggers collection or analysis."""
        self._render()

    def reset(self):
        self._report = None
        self._intel = None
        self.state_badge.set_tone("muted", "Not analysed")
        self.summary.setText(NOT_ANALYSED)
        for card in (self.c_total, self.c_high, self.c_medium, self.c_info, self.c_insights,
                     self.c_caps):
            card.set_value(None, "no diagnostic result analysed")
        self._clear_cards()
        self._show_empty(NOT_ANALYSED)
        self._render_intelligence()

    def set_report(self, report: CorrelationReport | None):
        self._report = report
        self._rebuild_cards()
        self._render()

    # ------------------------------------------------------- intelligence data
    def set_intelligence(self, intelligence):
        """Attach the aggregate analysis that the main window built from stored results."""
        self._intel = intelligence
        reasoning = getattr(intelligence, "reasoning", None)
        self.set_report(reasoning.correlations if reasoning is not None else None)
        self._render_intelligence()

    def intelligence(self):
        return self._intel

    def _render_intelligence(self):
        intel = self._intel
        if intel is None:
            self.intel_state.setText("")
            self.c_insights.set_value(None, "no analysis yet")
            self.c_caps.set_value(None, "no probe has run")
            self.insight_body.setText("Run diagnostics to build insights from the device profile, "
                                      "capability probes, findings and correlations.")
            self.cap_table.setRowCount(0)
            self.cap_badge.set_tone("muted", "not probed")
            self.profile_body.setText("")
            self.mfr_body.setText("")
            self.reasoning_body.setText("")
            return

        insights = getattr(intel, "insights", None)
        if insights is not None:
            self.c_insights.set_value(
                len(insights.insights),
                f"{insights.high_priority} high priority · from {len(insights.engines)} engines",
                tone="bad" if insights.high_priority else "ok" if insights.insights else "muted")
            if insights.insights:
                self.insight_body.setText("\n".join(
                    f"[{i.priority}] {i.title} - {i.summary}"
                    for i in insights.insights[:6]))
            else:
                self.insight_body.setText(insights.notes)
        else:
            self.c_insights.set_value(None, "insights unavailable")
            self.insight_body.setText("")

        caps = getattr(intel, "capabilities", None)
        if caps is not None and caps.records:
            self.c_caps.set_value(caps.supported,
                                  f"supported · {caps.partial} partial · {caps.blocked} blocked",
                                  tone="ok" if caps.supported else "warn")
            self.cap_badge.set_tone("info", f"{caps.coverage_pct}% usable coverage")
            rows = [[r.name, r.label, r.evidence] for r in caps.records
                    if r.status.name != "NOT_TESTED"][:16]
            fill_table(self.cap_table, rows or [["No capability probe returned data", "not tested",
                                                 "Run diagnostics on a connected device"]])
        else:
            self.c_caps.set_value(None, "no capability data")
            self.cap_badge.set_tone("muted", "not probed")
            self.cap_table.setRowCount(0)

        profile = getattr(intel, "profile", None)
        if profile is not None and profile.fields:
            missing = profile.missing()
            self.profile_body.setText(
                f"Profile coverage {profile.coverage_pct}% · {profile.known_count} of "
                f"{len(profile.fields)} fields known · {len(profile.unavailable())} blocked by "
                "Android/OEM"
                + ("\nNot available: " + ", ".join(f.label for f in missing[:6])
                   if missing else "\nEvery profile field is readable."))
        else:
            self.profile_body.setText("No structured device profile is available.")

        manufacturer = getattr(intel, "manufacturer", None)
        if manufacturer is not None:
            signals = ", ".join(f"{k}={v}" for k, v in list(manufacturer.oem_signals.items())[:3])
            self.mfr_body.setText(
                f"Manufacturer: {manufacturer.name} ({manufacturer.adapter_name})\n"
                f"Detected by {manufacturer.matched_by}"
                + (f" · {signals}" if signals else "")
                + "\n" + (manufacturer.restrictions[0] if manufacturer.restrictions else
                          "No manufacturer-specific restriction is assumed."))
        else:
            self.mfr_body.setText("")

        reasoning = getattr(intel, "reasoning", None)
        bits: list[str] = []
        if reasoning is not None:
            if reasoning.contradictions:
                bits.append("Contradictions between readable values:\n" + "\n".join(
                    f"- {c.title}: {c.explanation}" for c in reasoning.contradictions[:3]))
            if reasoning.root_causes:
                bits.append("Shared measurement sources:\n" + "\n".join(
                    f"- {g.title} ({', '.join(g.rule_ids)})" for g in reasoning.root_causes[:3]))
            history = reasoning.history
            if history.compared:
                deltas = "; ".join(
                    f"{d['label']} {d['delta']:+g}{d['unit']}"
                    for d in list(history.metric_deltas.values())[:4])
                bits.append("Compared with the previous session: "
                            + (deltas or "no comparable metric")
                            + (f" · new correlations: {', '.join(history.new_rules)}"
                               if history.new_rules else ""))
            else:
                bits.append(history.notes)
        self.reasoning_body.setText("\n\n".join(bits) if bits else
                                    "No contradiction or shared source was found in this session.")
        self.intel_state.setText("full analysis" if reasoning is not None else "")

    # ----------------------------------------------------------------- render
    def _visible(self):
        if self._report is None:
            return []
        name = self.filter.currentData()
        severity = CorrelationSeverity[name] if name else None
        return self._report.by_severity(severity)

    def _clear_cards(self):
        self._cards = []
        while self.cards_layout.count():
            item = self.cards_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def _rebuild_cards(self):
        self._clear_cards()
        if self._report is None:
            return
        for correlation in self._report.correlations:
            card = CorrelationCard(correlation)
            self._cards.append(card)
            self.cards_layout.addWidget(card)
        self.cards_layout.addStretch(1)

    def _show_empty(self, text: str):
        self.empty.setText(text)
        self.empty.setVisible(bool(text))

    def _render(self):
        report = self._report
        if report is None:
            self._show_empty(NOT_ANALYSED)
            self.showing.setText("")
            return
        total = len(report.correlations)
        high = report.high_priority
        medium = report.count(CorrelationSeverity.MEDIUM)
        self.c_total.set_value(total, "relationships identified",
                               tone="ok" if total else "muted")
        self.c_high.set_value(high, "critical and high severity", tone="bad" if high else "ok")
        self.c_medium.set_value(medium, "medium severity", tone="warn" if medium else "ok")
        self.c_info.set_value(report.informational, "low and informational", tone="muted")
        self.state_badge.set_tone("info" if total else "muted",
                                  f"{total} correlation{'s' if total != 1 else ''}"
                                  if total else "No correlations")
        self.summary.setText(
            f"{total} correlation{'s' if total != 1 else ''} from the diagnostic session of "
            f"{report.generated_at.strftime('%Y-%m-%d %H:%M:%S')}"
            + (f" · {high} high priority" if high else "")
            + (f" · {len(report.readable_signals)} readable signal types"
               if report.readable_signals else "")
            + " · not a diagnosis")

        severity = CorrelationSeverity[self.filter.currentData()] if self.filter.currentData() else None
        shown = self._visible()
        for card in self._cards:
            card.setVisible(severity is None or card.correlation.severity == severity)
        self.showing.setText(f"{len(shown)} of {total}")
        if total == 0:
            self._show_empty(EMPTY_MESSAGE)
        elif not shown:
            self._show_empty("No correlations at this severity. Choose another filter.")
        else:
            self._show_empty("")
        if severity is not None:
            self.summary.setText(self.summary.text() + f" · filtered: {severity.name.title()}")
