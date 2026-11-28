"""Reports: generate TXT/JSON/HTML from the last diagnostic run and open past reports."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QGridLayout, QListWidget, QListWidgetItem, QWidget

from core import report_storage
from ..widgets import Badge, Card, button, hbox, label, vbox


class ReportsPage(QWidget):
    generate_requested = Signal(str)     # "txt" | "json" | "html" | "all"
    status = Signal(str, str)

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store

        self.badge = Badge("no report yet", "muted")
        self.info = label(
            "Reports use the last diagnostic run of the selected device. Findings that Android "
            "restricts are listed explicitly, and no value is estimated.", "note")
        self.destination = label("", "note")
        self.paths = label("", "mono")
        self.intel_summary = label(
            "Each report includes the executive summary, structured device profile with "
            "provenance, capability matrix, correlations, contradictions, insights, "
            "risk-classified recommendations and the missing evidence.", "note")

        top = QGridLayout()
        top.setHorizontalSpacing(8)
        top.setVerticalSpacing(8)
        self._generate_buttons: list = []
        for i, (text, fmt, style) in enumerate((
                ("Generate TXT", "txt", "primary"),
                ("Generate JSON", "json", ""),
                ("Generate HTML", "html", ""),
                ("Generate all three", "all", "primary"))):
            btn = button(text, lambda _checked=False, f=fmt: self.generate_requested.emit(f), style)
            self._generate_buttons.append(btn)
            top.addWidget(btn, i // 2, i % 2)
        top.addWidget(self.badge, 0, 2)

        summary = Card("Report generation")
        summary.add(self.info)
        summary.add(self.intel_summary)
        summary.add(self.destination)
        summary.add(self.paths)

        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(self._open_selected)
        browse = Card("Saved reports")
        browse.add(self.list, 1)
        browse.add(hbox(button("Refresh list", self.refresh_list, "ghost"),
                        button("Open selected", self._open_selected, "ghost"),
                        button("Open reports folder", self._open_folder, "ghost"), None))

        root = vbox(top, summary, browse, margins=(22, 18, 22, 18), spacing=12)
        root.setStretch(2, 1)
        self.setLayout(root)
        self.refresh_list()

    # ------------------------------------------------------------ interface
    def folder(self) -> Path:
        """The folder configured in Settings (defaults to the app data folder)."""
        return report_storage.configured_dir(self.store)

    def set_intelligence(self, intelligence):
        """Describe what the next report will contain, from the last analysis."""
        if intelligence is None:
            self.intel_summary.setText(
                "Run diagnostics before generating a report; the sections below are then "
                "included automatically.")
            return
        insights = getattr(intelligence, "insights", None)
        caps = getattr(intelligence, "capabilities", None)
        optimization = getattr(intelligence, "optimization", None)
        bits = [f"{len(insights.insights) if insights else 0} insights"]
        if caps is not None:
            bits.append(f"{caps.supported} supported capabilities")
        if optimization is not None:
            bits.append(f"{len(optimization.recommendations)} recommendations")
        reasoning = getattr(intelligence, "reasoning", None)
        correlations = (reasoning.correlations.correlations if reasoning else ()) or ()
        bits.append(f"{len(correlations)} correlations")
        self.intel_summary.setText(
            "This report will include the executive summary, device profile with provenance, "
            "capability matrix, correlations, contradictions, insights, risk-classified "
            "recommendations and missing evidence (" + ", ".join(bits) + ").")

    def set_busy(self, active: bool):
        """Show that an export is running and disable buttons that would duplicate it."""
        for btn in self._generate_buttons:
            btn.setEnabled(not active)
        if active:
            self.badge.set_tone("info", "generating...")

    def set_failed(self, message: str = ""):
        """Report a failed export without claiming files that were not written."""
        self.badge.set_tone("bad", "generation failed")
        if message:
            self.paths.setText(message)

    def set_generated(self, paths):
        if not paths:
            return
        self.badge.set_tone("ok", f"{len(paths)} file(s) written")
        self.paths.setText("\n".join(str(p) for p in paths))
        self.refresh_list()

    def refresh_list(self):
        self.list.clear()
        folder = self.folder()
        self.destination.setText(f"Save location: {folder}  (change it in Settings → Report storage)")
        if not folder.exists():
            self.destination.setText(f"Save location: {folder}  (folder is missing - it is created "
                                     f"on the next export)")
            return
        try:
            files = sorted(folder.glob("*"), key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            self.destination.setText(f"Save location: {folder}  (cannot be read right now)")
            return
        for f in files[:200]:
            item = QListWidgetItem(f.name)
            item.setData(Qt.UserRole, str(f))
            self.list.addItem(item)
        if not files:
            self.list.addItem("No reports yet - run diagnostics, then generate one.")

    def _selected_path(self):
        item = self.list.currentItem()
        if item is None:
            return None
        path = item.data(Qt.UserRole)
        return Path(path) if path else None

    def _open_selected(self, *_):
        path = self._selected_path()
        if path is not None and path.exists():
            self._open_path(path)

    def _open_folder(self):
        folder, _state, message = report_storage.prepare(self.folder(), create=True)
        if folder is None:
            self.status.emit("err", f"Cannot open the report folder: {message}")
            return
        self._open_path(folder)

    def _open_path(self, path: Path):
        try:
            if sys.platform == "win32":
                os.startfile(str(path))          # noqa: S606 - user-initiated
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
            self.status.emit("ok", f"Opened {path.name}")
        except Exception as ex:
            self.status.emit("err", f"Could not open {path}: {ex}")
