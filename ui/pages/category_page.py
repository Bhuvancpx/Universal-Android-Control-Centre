"""Reusable per-category diagnostics page (Hardware, Battery, Memory, ...).

One implementation powers every category view; the category set and copy are parameters, so
the pages cannot drift apart or duplicate analysis logic.
"""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget

from core.diagnostics import FindingCategory, FindingSeverity
from .. import theme
from ..widgets import (Badge, Card, Collapsible, ResponsiveSplitter, button, fill_table, fit_table,
                       hbox, label, make_table, scrollable, vbox)

SEV_ORDER = [FindingSeverity.CRITICAL, FindingSeverity.HIGH, FindingSeverity.MEDIUM,
             FindingSeverity.LOW, FindingSeverity.INFORMATIONAL]

TITLES = {
    FindingCategory.BA: "Battery",
    FindingCategory.ME: "Memory",
    FindingCategory.STORAGE: "Storage",
    FindingCategory.TH: "Thermal",
    FindingCategory.NW: "Network",
    FindingCategory.WI: "Wi-Fi",
    FindingCategory.BT: "Bluetooth",
    FindingCategory.AU: "Audio",
    FindingCategory.CPU: "CPU",
    FindingCategory.GPU: "GPU",
    FindingCategory.HW: "Hardware",
}


class CategoryPage(QWidget):
    refresh_requested = Signal()

    def __init__(self, title: str, categories: set[FindingCategory], description: str,
                 parent=None):
        super().__init__(parent)
        self.title_text = title
        self.categories = set(categories)
        self.description = description
        self._result = None
        self._shown: list = []

        head = label(title, "h1")
        sub = label(description, "note")
        self.count_badge = Badge("no data", "muted")
        self.run_btn = button("Run diagnostics", self.refresh_requested.emit, "primary",
                              "Collects a fresh read-only snapshot for every diagnostics page.")
        top = hbox(head, None, self.count_badge, self.run_btn, spacing=10)

        self.summary = label("No diagnostics have been run for this device yet.", "note")
        self.empty = label(
            "This page shows only measured data. Run diagnostics once and every category page "
            "fills in from the same evidence set.", "empty")

        self.table = make_table(["Severity", "Finding", "Status", "Confidence"])
        fit_table(self.table, stretch_col=1)
        self.table.itemSelectionChanged.connect(self._show_selected)
        table_card = Card("Findings in this category")
        table_card.add(self.summary)
        table_card.add(self.empty)
        table_card.add(self.table, 1)

        self.d_title = label("Select a finding", "h2")
        self.d_meta = label("", "note")
        self.d_explain = label("", "note")
        self.d_impact = label("", "note")
        self.d_action = label("", "note")
        self.d_limit = label("", "note")
        self.evidence = Collapsible()
        detail = Card("What it means")
        for widget in (self.d_title, self.d_meta, self.d_explain, self.d_impact,
                       self.d_action, self.d_limit, self.evidence):
            detail.add(widget)
        detail.add_stretch()

        split = ResponsiveSplitter((640, 420), threshold=900)
        split.addWidget(table_card)
        split.addWidget(scrollable(detail))

        content = QWidget()
        inner = vbox(top, split, margins=(22, 18, 22, 18), spacing=12)
        inner.setStretch(1, 1)
        content.setLayout(inner)
        outer = vbox(margins=(0, 0, 0, 0))
        outer.addWidget(scrollable(content))
        self.setLayout(outer)

    # ------------------------------------------------------------------ data
    def reset(self):
        self._result = None
        self._shown = []
        self.table.setRowCount(0)
        self.table.hide()
        self.empty.show()
        self.count_badge.set_tone("muted", "no data")
        self.summary.setText("No diagnostics have been run for this device yet.")
        self._clear_detail()

    def set_result(self, result, health=None):
        self._result = result
        findings = []
        if result is not None:
            for category, rows in result.findings.items():
                if category in self.categories:
                    findings.extend(rows)
        findings.sort(key=lambda f: (SEV_ORDER.index(f.severity), f.category.name))
        self._shown = findings
        self.table.hide()
        self.empty.hide()
        if not findings:
            self.empty.show()
            self.empty.setText("No findings in this category. "
                               "That can mean the checks passed or the metrics are restricted; "
                               "see Diagnostic intelligence for coverage.")
            self.count_badge.set_tone("ok", "0 findings")
            self.summary.setText("Everything in this category is either normal or not exposed "
                                 "to the shell user.")
            self._clear_detail()
            return
        rows = [[f.severity.name.title(), f.detected_condition,
                 f.status.name.replace("_", " ").title(), f.confidence.name.title()]
                for f in findings]
        colors = {(i, 0): theme.SEVERITY_COLORS.get(f.severity.name, theme.MUTED)
                  for i, f in enumerate(findings)}
        fill_table(self.table, rows, colors)
        self.table.show()
        problems = [f for f in findings if f.severity != FindingSeverity.INFORMATIONAL]
        restricted = sum(1 for f in findings if f.restricted_verification)
        verb = "involves" if restricted == 1 else "involve"
        self.summary.setText(
            f"{len(findings)} findings · {len(problems)} need attention · "
            f"{restricted} {verb} Android restrictions")
        tone = ("bad" if any(f.severity == FindingSeverity.CRITICAL for f in findings) else
                "warn" if any(f.severity == FindingSeverity.HIGH for f in findings) else
                "info" if problems else "ok")
        self.count_badge.set_tone(tone, f"{len(findings)} findings")
        self.table.selectRow(0)

    def _set(self, widget, text: str):
        widget.setText(text)
        widget.setVisible(bool(text))

    def _clear_detail(self):
        self.d_title.setText("Select a finding")
        self.d_meta.setText("")
        self.d_explain.setText("")
        for widget in (self.d_impact, self.d_action, self.d_limit):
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
        self.d_meta.setText(" · ".join([
            TITLES.get(f.category, f.category.name.title()),
            f.severity.name,
            f.status.name.replace("_", " ").title(),
            f"{f.confidence.name.lower()} confidence",
        ]))
        self.d_explain.setText(f.explanation or "No explanation was recorded for this finding.")
        self._set(self.d_impact, f"Impact: {f.impact}" if f.impact else "")
        actions = "; ".join(f.recommended_actions)
        reversible = ("reversible" if f.reversible else
                      "not reversible" if f.reversible is False else "reversibility not applicable")
        self.d_action.setText(f"Suggested action: {actions} ({reversible})"
                              if actions else f"No action required ({reversible}).")
        self.d_action.setVisible(True)
        limits = []
        if f.limitation:
            limits.append(f"Limitation: {f.limitation}")
        if f.possible_causes:
            limits.append("Possible causes: " + "; ".join(f.possible_causes))
        self._set(self.d_limit, "\n".join(limits))
        self.evidence.set_text(f"probe: {f.evidence.probe_id}\nraw reference: "
                               f"{f.evidence.raw_reference or 'none stored'}")
