"""Diagnostics page: read-only diagnostic checks covering ADB connectivity,
device identification, battery, storage, memory and Android system information.

Each check displays Pass / Warning / Failure / Unavailable. Missing information
is Unavailable, never Failure. The page includes an overall summary, run control,
per-check explanations, diagnostic history and report generation using the existing
Engine.report_html infrastructure.

Runs offscreen and is unit-testable: the page is driven by core.diagnostics
fixtures and never contacts a real device.
"""
from __future__ import annotations
import os
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QLabel, QPushButton, QVBoxLayout, QWidget,
                              QHBoxLayout, QFrame, QGroupBox, QListWidget,
                              QListWidgetItem, QFileDialog, QMessageBox)
import time
from core import diagnostics as D
from core import parsers as P
from ..components.card import Card
from ..components.pills import Pill
from ..widgets import run_async

HISTORY_LIMIT = 50
MAX_HISTORY_ROWS = 200


def _verdict_style(verdict):
    """Return (color_hex, label) for a verdict."""
    styles = {
        D.PASS: ("#3BD68B", "Pass"),
        D.WARN: ("#F2B44B", "Warning"),
        D.FAIL: ("#F26D6D", "Failure"),
        D.UNAVAILABLE: ("#8A93A6", "Unavailable"),
    }
    return styles.get(verdict, styles[D.UNAVAILABLE])


class DiagnosticsPage(QWidget):
    """Read-only diagnostics page.

    Reuses the application's existing Adb instance (passed by MainWindow) so
    diagnostics always runs against the currently connected device and does not
    create independent Adb handles. Refresh and diagnostics share the same
    static/live scripts; the page guards against concurrent runs.
    """
    run_requested = Signal()

    def __init__(self, parent=None, adb=None, store=None):
        super().__init__(parent)
        self.setObjectName("page")
        self.diag = None
        self._running = False
        self._adb = adb
        self._store = store
        self._history_runs = []
        self._history_list = None
        self._history_detail = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(12)

        outer.addWidget(self._header())
        outer.addWidget(self._summary_card())
        outer.addWidget(self._controls())
        outer.addWidget(self._results_card())
        outer.addWidget(self._history_card())
        outer.addStretch(1)

        self._apply_empty_state()
        self._load_history()

    # ------------------------------------------------------------ header
    def _header(self):
        card = Card(padding=(18, 14, 18, 14), spacing=6)
        title = QLabel("Diagnostics")
        title.setObjectName("cardTitle")
        sub = QLabel(
            "Read-only checks covering ADB connectivity, device identification, "
            "battery, storage, memory and Android system information."
        )
        sub.setObjectName("sub")
        sub.setWordWrap(True)
        card.add(title)
        card.add(sub)
        return card

    # ------------------------------------------------------------ summary
    def _summary_card(self):
        card = Card()
        self._summary_title = QLabel("Overall result")
        self._summary_title.setObjectName("cardTitle")
        self._summary_verdict = QLabel("—")
        self._summary_verdict.setObjectName("big")
        self._summary_text = QLabel("")
        self._summary_text.setObjectName("sub")
        self._summary_text.setWordWrap(True)
        card.add(self._summary_title)
        card.add(self._summary_verdict)
        card.add(self._summary_text)
        self._summary_pill = Pill("", "muted")
        card.add(self._summary_pill)
        return card

    # ------------------------------------------------------------ controls
    def _controls(self):
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        self._run_btn = QPushButton("Run diagnostics")
        self._run_btn.setObjectName("primary")
        self._run_btn.setCursor(Qt.PointingHandCursor)
        self._run_btn.clicked.connect(self._run)
        h.addWidget(self._run_btn)
        self._export_btn = QPushButton("Export report…")
        self._export_btn.setObjectName("secondary")
        self._export_btn.setCursor(Qt.PointingHandCursor)
        self._export_btn.clicked.connect(self._export_report)
        h.addWidget(self._export_btn)
        h.addStretch(1)
        return row

    # ------------------------------------------------------------ results
    def _results_card(self):
        card = Card(spacing=8)
        self._results_title = QLabel("Check results")
        self._results_title.setObjectName("cardTitle")
        self._results_title.setStyleSheet("color: #8A93A6; font-size: 11px; font-weight: 600;")
        card.add(self._results_title)
        self._results_body = card.body
        self._results_body.setSpacing(6)
        self._check_widgets = []
        self._results_body.addWidget(_empty_results_label())
        return card

    # ------------------------------------------------------------ history
    def _history_card(self):
        card = Card(spacing=8)
        hist_title = QLabel("Diagnostic history")
        hist_title.setObjectName("cardTitle")
        hist_title.setStyleSheet("color: #8A93A6; font-size: 11px; font-weight: 600;")
        card.add(hist_title)
        self._history_list = QListWidget()
        self._history_list.setMaximumHeight(140)
        self._history_list.setSpacing(2)
        self._history_list.setObjectName("historyList")
        self._history_list.itemClicked.connect(self._show_history_item)
        card.body.addWidget(self._history_list)
        self._history_detail = QLabel("")
        self._history_detail.setObjectName("sub")
        self._history_detail.setWordWrap(True)
        self._history_detail.setStyleSheet("color: #8A93A6; font-size: 11px;")
        card.body.addWidget(self._history_detail)
        clear_btn = QPushButton("Clear history")
        clear_btn.setObjectName("dangerText")
        clear_btn.setCursor(Qt.PointingHandCursor)
        clear_btn.setFixedHeight(22)
        clear_btn.clicked.connect(self._clear_history)
        card.body.addWidget(clear_btn)
        return card

    # ------------------------------------------------------------ state
    def _apply_empty_state(self):
        self._summary_verdict.setText("Not run")
        self._summary_text.setText("Connect the device and press Run diagnostics.")
        self._summary_pill.set_tone("muted")
        self._summary_pill.set_text("Not run")
        self._clear_checks()
        self._history_detail.setText("")

    def _clear_checks(self):
        for w in self._check_widgets:
            self._results_body.removeWidget(w)
            w.deleteLater()
        self._check_widgets.clear()
        self._results_body.addWidget(_empty_results_label())

    def _run(self):
        if self._running:
            return
        adb = self._adb
        if adb is None:
            from core.adb import Adb
            adb = Adb()
        if not adb.path or not adb.serial:
            self._summary_verdict.setText("No device")
            self._summary_text.setText("Connect the phone and accept USB debugging first.")
            self._summary_pill.set_tone("muted")
            self._summary_pill.set_text("No device")
            return
        self._running = True
        self._run_btn.setEnabled(False)
        self._run_btn.setText("Running…")
        self._summary_verdict.setText("Running")
        self._summary_text.setText("Running diagnostic checks…")
        self._summary_pill.set_tone("info")
        self._summary_pill.set_text("Running")

        def done(res, err):
            self._running = False
            self._run_btn.setEnabled(True)
            self._run_btn.setText("Run diagnostics")
            if err:
                self._summary_verdict.setText("Error")
                self._summary_text.setText(f"Diagnostics failed: {err}")
                self._summary_pill.set_tone("danger")
                self._summary_pill.set_text("Error")
                self._clear_checks()
                return
            if res is None:
                self._apply_empty_state()
                return
            self.diag = res
            self._show_results(res)
            self._save_run(res)

        run_async(self._run_diagnostics, done)

    def _run_diagnostics(self):
        """Run diagnostics using the shared Adb instance.

        Uses the same STATIC and LIVE scripts as the rest of the application;
        does not create a new Adb handle.

        If the device disconnects mid-run, returns None so the UI can show the
        disconnected state instead of a partial or broken result.
        """
        adb = self._adb
        if adb is None:
            from core.adb import Adb
            adb = Adb()
        serial_at_start = adb.serial
        transport_at_start = adb.transport
        try:
            sample, _ = P.parse_live(adb.sh(P.LIVE, check=False).out, None)
        except Exception:
            return None
        # Re-check the device is still connected after the live script
        if adb.serial != serial_at_start or not adb.serial:
            return None
        try:
            parsed_static = P.parse_static(adb.sh(P.STATIC, check=False).out)
        except Exception:
            return None
        info = D.build_device_info_from_parser(parsed_static, adb.serial, adb.transport)
        return D.build_diagnostics(
            connected=True,
            serial=adb.serial,
            transport=adb.transport,
            message=None,
            sample=sample,
            parsed_static=parsed_static,
            info=info,
        )

    def _show_results(self, diag):
        self._summary_verdict.setText(diag.summary_text)
        self._summary_text.setText(diag.summary_detail)
        tone = D.VERDICT_TONE.get(diag.summary_verdict, "muted")
        self._summary_pill.set_tone(tone)
        self._summary_pill.set_text(diag.summary_text)

        self._clear_checks()
        for check in diag.checks:
            w = _CheckWidget(check)
            self._check_widgets.append(w)
            self._results_body.addWidget(w)
        self._results_body.addStretch(1)

    # ------------------------------------------------------------ history persistence
    def _save_run(self, diag: D.Diagnostics) -> None:
        """Persist a completed run to the Store, silently ignoring errors."""
        if self._store is None:
            return
        try:
            run = diag.to_run()
            self._store.save_diagnostic_run(run)
            self._load_history()
        except Exception:
            pass

    def _load_history(self) -> None:
        """Reload the history list from the Store."""
        if self._store is None:
            self._history_runs = []
        else:
            try:
                self._history_runs = self._store.load_diagnostic_runs()
            except Exception:
                self._history_runs = []
        self._refresh_history_list()

    def _refresh_history_list(self) -> None:
        if self._history_list is None:
            return
        self._history_list.clear()
        for run in self._history_runs:
            ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(run.run_time))
            label = f"{ts} — {run.summary_text}"
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, run)
            tone = D.VERDICT_TONE.get(run.verdict, "muted")
            color = {
                D.PASS: "#3BD68B",
                D.WARN: "#F2B44B",
                D.FAIL: "#F26D6D",
                D.UNAVAILABLE: "#8A93A6",
            }.get(run.verdict, "#8A93A6")
            from PySide6.QtGui import QColor
            item.setForeground(QColor(color))
            self._history_list.addItem(item)
        if self._history_list.count() == 0:
            empty = QLabel("No diagnostic runs saved yet.")
            empty.setStyleSheet("color: #8A93A6; font-size: 12px;")
            empty.setWordWrap(True)
            self._history_list.setItemWidget(
                self._history_list.addItem(""), empty
            )

    def _show_history_item(self, item: QListWidgetItem) -> None:
        run = item.data(Qt.UserRole)
        if not isinstance(run, D.DiagnosticRun):
            return
        self._show_history_run(run)

    def _show_history_run(self, run: D.DiagnosticRun) -> None:
        """Display a previously saved run in the results area."""
        self._summary_verdict.setText(run.summary_text)
        self._summary_text.setText(run.summary_detail)
        tone = D.VERDICT_TONE.get(run.verdict, "muted")
        self._summary_pill.set_tone(tone)
        self._summary_pill.set_text(run.summary_text)

        ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(run.run_time))
        self._history_detail.setText(
            f"Saved {ts} | Serial: {run.serial or 'n/a'} | "
            f"Model: {run.model or 'n/a'} | Verdict: {run.verdict}"
        )

        self._clear_checks()
        for c in run.checks:
            check = D.Check(
                category=c.get("category", ""),
                name=c.get("name", ""),
                verdict=c.get("verdict", D.UNAVAILABLE),
                text=c.get("text", ""),
                explanation=c.get("explanation", ""),
                detail=c.get("detail", ""),
            )
            w = _CheckWidget(check)
            self._check_widgets.append(w)
            self._results_body.addWidget(w)
        self._results_body.addStretch(1)

    def _clear_history(self) -> None:
        if self._store is None:
            return
        self._store.clear_diagnostic_history()
        self._load_history()
        self._history_detail.setText("")

    # ------------------------------------------------------------ report export
    def _export_report(self) -> None:
        """Generate and save a standalone HTML diagnostic report."""
        diag = self.diag
        if diag is None:
            # Try loading the most recent run from history
            if self._history_runs:
                diag = self._history_runs[0]
            else:
                QMessageBox.information(
                    self, "No report", "Run diagnostics first to generate a report."
                )
                return

        run = diag if isinstance(diag, D.DiagnosticRun) else diag.to_run()

        try:
            html = D.diagnostics_html(run)
        except Exception as e:
            QMessageBox.critical(
                self, "Report error", f"Failed to build report: {e}"
            )
            return

        # Use existing reports directory from Store if available
        report_dir = None
        if self._store is not None:
            try:
                report_dir = self._store.dir / "reports"
            except Exception:
                pass
        if report_dir is None:
            report_dir = os.path.join(
                os.environ.get("APPDATA", os.path.expanduser("~")),
                "UniversalAndroidControlCentre", "reports",
            )

        try:
            os.makedirs(report_dir, exist_ok=True)
        except Exception as e:
            QMessageBox.critical(
                self, "Export error",
                f"Cannot create reports folder: {e}"
            )
            return

        ts = time.strftime("%Y%m%d_%H%M%S", time.localtime(run.run_time))
        default_name = f"diagnostics_{ts}.html"
        path, _ = QFileDialog.getSaveFileName(
            self, "Export diagnostic report",
            os.path.join(report_dir, default_name),
            "HTML files (*.html);;All files (*.*)",
        )
        if not path:
            return

        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(html)
            QMessageBox.information(
                self, "Report exported",
                f"Report saved to:\n{path}"
            )
            self._summary_text.setText(
                f"Report exported to {path}"
            )
        except Exception as e:
            QMessageBox.critical(
                self, "Export error",
                f"Failed to write report: {e}"
            )


def _empty_results_label():
    label = QLabel("No checks have been run yet.")
    label.setStyleSheet("color: #8A93A6; font-size: 12px;")
    label.setWordWrap(True)
    return label


class _CheckWidget(QFrame):
    """One diagnostic check: category, name, verdict pill, text and explanation."""
    def __init__(self, check):
        super().__init__()
        self.setObjectName("card")
        self.setStyleSheet(
            "QFrame#card { background: #111827; border: 1px solid #1C2739; "
            "border-radius: 12px; }"
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(4)

        head = QHBoxLayout()
        head.setSpacing(8)

        cat = QLabel(check.category)
        cat.setStyleSheet("color: #8A93A6; font-size: 11px; font-weight: 600;")
        name = QLabel(check.name)
        name.setStyleSheet("color: #F1F5F9; font-size: 13px; font-weight: 600;")
        tone_name = {"pass": "success", "warn": "warning", "fail": "danger",
                     "unavailable": "muted"}.get(check.verdict, "muted")
        pill = Pill(check.text or "Unavailable", tone_name)

        head.addWidget(cat)
        head.addStretch(1)
        head.addWidget(name)
        head.addStretch(1)
        head.addWidget(pill)
        lay.addLayout(head)

        text = QLabel(check.text if check.text and check.text != "Unavailable" else "—")
        text.setStyleSheet("color: #F1F5F9; font-size: 13px; font-weight: 600;")
        text.setWordWrap(True)
        lay.addWidget(text)

        if check.explanation:
            exp = QLabel(check.explanation)
            exp.setStyleSheet("color: #8A93A6; font-size: 11px;")
            exp.setWordWrap(True)
            lay.addWidget(exp)

        if check.detail:
            det = QLabel(check.detail)
            det.setStyleSheet("color: #6EA8FF; font-size: 11px;")
            det.setWordWrap(True)
            lay.addWidget(det)
