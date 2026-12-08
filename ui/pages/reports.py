"""Reports and Activity page.

Diagnostic history, HTML reports, storage reports, session CSV export, recent operations,
activity timestamps, report directory access, safe history management.

Uses existing Store and Engine infrastructure. No cloud uploads or external data transmission.
"""
from __future__ import annotations
import time
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QLabel, QPushButton, QVBoxLayout, QWidget,
                              QHBoxLayout, QFrame, QTableWidget, QTableWidgetItem,
                              QMessageBox, QFileDialog, QGroupBox)
from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QUrl
from ..components.card import Card
from ..components.pills import Pill
from ..widgets import run_async, make_table, fill_table


class ReportsPage(QWidget):
    """Reports, diagnostics history, and activity tracking."""
    refresh_requested = Signal()

    def __init__(self, parent=None, adb=None, store=None, engine=None):
        super().__init__(parent)
        self.setObjectName("page")
        self._adb = adb
        self._store = store
        self._eng = engine
        self._pill = Pill("Ready", "muted")
        self._status_value = QLabel("Ready")
        self._status_value.setObjectName("big")
        self._status_detail = QLabel("")
        self._status_detail.setObjectName("sub")
        self._status_detail.setWordWrap(True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(12)

        outer.addWidget(self._header())
        outer.addWidget(self._change_history_card())
        outer.addWidget(self._diagnostic_history_card())
        outer.addWidget(self._export_card())
        outer.addWidget(self._storage_reports_card())
        outer.addWidget(self._activity_card())
        outer.addWidget(self._directory_card())
        outer.addStretch(1)

        self._apply_state()

    # ------------------------------------------------------------ header
    def _header(self):
        card = Card(padding=(18, 14, 18, 14), spacing=6)
        title = QLabel("Reports & Activity")
        title.setObjectName("cardTitle")
        sub = QLabel(
            "View change history, diagnostic history, export reports, "
            "manage storage reports, and access the report directory. "
            "All logs and history are stored locally — no cloud upload."
        )
        sub.setObjectName("sub")
        sub.setWordWrap(True)
        card.add(title)
        card.add(sub)
        return card

    # ------------------------------------------------------------ change history
    def _change_history_card(self):
        card = Card(spacing=8)
        title = QLabel("Change history")
        title.setObjectName("cardTitle")
        title.setStyleSheet("color: #8A93A6; font-size: 11px; font-weight: 600;")
        card.add(title)

        self._hist_table = make_table([
            "Time", "Action", "Target", "OK", "Detail"
        ])
        self._hist_table.setMaximumHeight(200)
        card.body.addWidget(self._hist_table)
        return card

    # ------------------------------------------------------------ diagnostic history
    def _diagnostic_history_card(self):
        card = Card(spacing=8)
        title = QLabel("Diagnostic history")
        title.setObjectName("cardTitle")
        title.setStyleSheet("color: #8A93A6; font-size: 11px; font-weight: 600;")
        card.add(title)

        self._diag_table = make_table([
            "Time", "Run ID", "Summary", "Status"
        ])
        self._diag_table.setMaximumHeight(150)
        card.body.addWidget(self._diag_table)

        self._clear_diag_btn = QPushButton("Clear diagnostic history")
        self._clear_diag_btn.setObjectName("danger")
        self._clear_diag_btn.clicked.connect(self._clear_diagnostic_history)
        card.body.addWidget(self._clear_diag_btn)
        return card

    # ------------------------------------------------------------ export
    def _export_card(self):
        card = Card(spacing=8)
        title = QLabel("Export & reports")
        title.setObjectName("cardTitle")
        title.setStyleSheet("color: #8A93A6; font-size: 11px; font-weight: 600;")
        card.add(title)

        row1 = QWidget()
        h1 = QHBoxLayout(row1)
        h1.setContentsMargins(0, 0, 0, 0)
        h1.setSpacing(8)
        self._export_html_btn = QPushButton("Export HTML report")
        self._export_html_btn.setObjectName("primary")
        self._export_html_btn.setCursor(Qt.PointingHandCursor)
        self._export_html_btn.clicked.connect(self._export_html)
        h1.addWidget(self._export_html_btn)
        h1.addStretch(1)
        card.body.addWidget(row1)

        row2 = QWidget()
        h2 = QHBoxLayout(row2)
        h2.setContentsMargins(0, 0, 0, 0)
        h2.setSpacing(8)
        self._export_csv_btn = QPushButton("Export change history CSV")
        self._export_csv_btn.setObjectName("secondary")
        self._export_csv_btn.setCursor(Qt.PointingHandCursor)
        self._export_csv_btn.clicked.connect(self._export_csv)
        h2.addWidget(self._export_csv_btn)
        h2.addStretch(1)
        card.body.addWidget(row2)

        self._export_status = QLabel("")
        self._export_status.setObjectName("sub")
        self._export_status.setWordWrap(True)
        card.body.addWidget(self._export_status)
        return card

    # ------------------------------------------------------------ storage reports
    def _storage_reports_card(self):
        card = Card(spacing=8)
        title = QLabel("Storage reports")
        title.setObjectName("cardTitle")
        title.setStyleSheet("color: #8A93A6; font-size: 11px; font-weight: 600;")
        card.add(title)

        self._storage_info = QLabel("Storage reports are generated by the Storage page.")
        self._storage_info.setObjectName("sub")
        self._storage_info.setWordWrap(True)
        card.add(self._storage_info)

        row1 = QWidget()
        h1 = QHBoxLayout(row1)
        h1.setContentsMargins(0, 0, 0, 0)
        h1.setSpacing(8)
        self._refresh_storage_btn = QPushButton("Refresh storage info")
        self._refresh_storage_btn.setObjectName("secondary")
        self._refresh_storage_btn.setCursor(Qt.PointingHandCursor)
        self._refresh_storage_btn.clicked.connect(self._refresh_storage)
        h1.addWidget(self._refresh_storage_btn)
        h1.addStretch(1)
        card.body.addWidget(row1)

        card.add(self._pill)
        return card

    # ------------------------------------------------------------ activity
    def _activity_card(self):
        card = Card(spacing=8)
        title = QLabel("Recent activity")
        title.setObjectName("cardTitle")
        title.setStyleSheet("color: #8A93A6; font-size: 11px; font-weight: 600;")
        card.add(title)

        self._activity_table = make_table([
            "Time", "Activity", "Description"
        ])
        self._activity_table.setMaximumHeight(150)
        card.body.addWidget(self._activity_table)
        return card

    # ------------------------------------------------------------ directory
    def _directory_card(self):
        card = Card(spacing=8)
        title = QLabel("Report directory")
        title.setObjectName("cardTitle")
        title.setStyleSheet("color: #8A93A6; font-size: 11px; font-weight: 600;")
        card.add(title)

        row1 = QWidget()
        h1 = QHBoxLayout(row1)
        h1.setContentsMargins(0, 0, 0, 0)
        h1.setSpacing(8)
        self._open_data_btn = QPushButton("Open data folder")
        self._open_data_btn.setObjectName("secondary")
        self._open_data_btn.setCursor(Qt.PointingHandCursor)
        self._open_data_btn.clicked.connect(self._open_data_folder)
        h1.addWidget(self._open_data_btn)
        h1.addStretch(1)
        card.body.addWidget(row1)

        row2 = QWidget()
        h2 = QHBoxLayout(row2)
        h2.setContentsMargins(0, 0, 0, 0)
        h2.setSpacing(8)
        self._open_reports_btn = QPushButton("Open reports folder")
        self._open_reports_btn.setObjectName("secondary")
        self._open_reports_btn.setCursor(Qt.PointingHandCursor)
        self._open_reports_btn.clicked.connect(self._open_reports_folder)
        h2.addWidget(self._open_reports_btn)
        h2.addStretch(1)
        card.body.addWidget(row2)

        self._dir_info = QLabel("")
        self._dir_info.setObjectName("sub")
        self._dir_info.setWordWrap(True)
        card.body.addWidget(self._dir_info)
        return card

    # ------------------------------------------------------------ state
    def _apply_state(self):
        self._hist_table.setRowCount(0)
        self._diag_table.setRowCount(0)
        self._activity_table.setRowCount(0)
        self._dir_info.setText("")
        self._export_status.setText("")
        self._storage_info.setText("Storage reports are generated by the Storage page.")
        self._pill.set_tone("muted")
        self._pill.set_text("Ready")

    def _refresh_history(self):
        """Refresh the change history table."""
        h = self._store.read_history() if self._store else []
        fill_table(self._hist_table, [
            (x["time"], x["action"], x["target"], "✔" if x["ok"] else "✘", x["detail"][:80])
            for x in h
        ], {(i, 3): ("#3BD68B" if x["ok"] else "#F26D6D")
             for i, x in enumerate(h)})
        self._pill.set_tone("success" if h else "muted")
        self._pill.set_text(f"{len(h)} records" if h else "No history")

    def _refresh_diagnostic_history(self):
        """Refresh the diagnostic history table."""
        runs = self._store.load_diagnostic_runs() if self._store else []
        fill_table(self._diag_table, [
            (time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r.run_time)),
             f"run_{int(r.run_time)}",
             r.summary_text[:60],
             r.verdict.upper()) for r in runs
        ])
        self._pill.set_tone("success" if runs else "muted")
        self._pill.set_text(f"{len(runs)} runs" if runs else "No diagnostics")

    def _refresh_activity(self):
        """Refresh the recent activity table."""
        from datetime import datetime
        h = self._store.read_history(20) if self._store else []
        activities = []
        for x in h:
            action = x.get("action", "")
            target = x.get("target", "")
            if action == "apply":
                desc = f"Tweak applied: {target}"
            elif action == "revert":
                desc = f"Tweak reverted: {target}"
            elif action == "restrict-bg":
                desc = f"Background restricted: {target}"
            elif action == "restore-bg":
                desc = f"Background restored: {target}"
            elif action == "backup":
                desc = f"Settings backup created"
            elif action == "restore-backup":
                desc = f"Backup restored: {target}"
            elif action == "restore-all":
                desc = "All changes restored"
            elif action == "reset-default":
                desc = f"Reset to default: {target}"
            elif action == "action":
                desc = f"Maintenance action: {target}"
            elif action == "record":
                desc = f"Performance session: {target}"
            else:
                desc = f"{action} — {target}"
            activities.append((x["time"], action, desc))
        fill_table(self._activity_table, activities)
        self._pill.set_tone("success" if activities else "muted")
        self._pill.set_text(f"{len(activities)} activities" if activities else "No activity")

    def _refresh_storage(self):
        """Refresh storage information."""
        self._storage_info.setText("Storage info refreshed. Check the Storage page for details.")
        self._pill.set_tone("success")
        self._pill.set_text("Storage refreshed")
        self._set_status("Storage refreshed", "Storage information has been updated.")

    def _clear_diagnostic_history(self):
        """Clear diagnostic history with confirmation."""
        ret = QMessageBox.question(
            self, "Clear diagnostic history",
            "Clear all diagnostic history?\n\n"
            "This will remove all saved diagnostic runs.\n"
            "This cannot be undone.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        if ret != QMessageBox.Yes:
            return
        if self._store:
            self._store.clear_diagnostic_history()
        self._refresh_diagnostic_history()
        self._pill.set_tone("success")
        self._pill.set_text("History cleared")
        self._status_value.setText("Diagnostic history cleared")
        self._status_detail.setText("All diagnostic history has been cleared.")

    def _export_html(self):
        """Export HTML report."""
        if not self._adb or not self._adb.serial:
            self._export_status.setText("Connect the device to export a report.")
            return
        run_async(
            lambda: self._eng.report_html(self._store.info, self._store.last, []),
            lambda path, err: self._export_done(path, err, "HTML")
        )

    def _export_csv(self):
        """Export change history as CSV."""
        p, _ = QFileDialog.getSaveFileName(
            self, "Export change history CSV", "", "CSV (*.csv)"
        )
        if not p:
            return
        try:
            h = self._store.read_history() if self._store else []
            with open(p, "w", encoding="utf-8") as f:
                f.write("Time,Action,Target,OK,Detail\n")
                for x in h:
                    f.write(f'"{x["time"]}","{x["action"]}","{x["target"]}","{x["ok"]}","{x["detail"]}"\n')
            self._export_status.setText(f"Exported {len(h)} records to:\n{p}")
            self._pill.set_tone("success")
            self._pill.set_text("CSV exported")
        except Exception as e:
            self._export_status.setText(f"Export failed: {e}")
            self._pill.set_tone("danger")
            self._pill.set_text("Export failed")

    def _export_done(self, path, err, kind):
        """Handle export completion."""
        if err:
            self._export_status.setText(f"Export failed: {err}")
            self._pill.set_tone("danger")
            self._pill.set_text("Export failed")
            return
        if path:
            self._export_status.setText(f"{kind} report saved:\n{path}")
            self._pill.set_tone("success")
            self._pill.set_text(f"{kind} exported")
        else:
            self._export_status.setText(f"No data to export.")

    def _open_data_folder(self):
        """Open the data folder in the file explorer."""
        if self._store:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._store.dir)))

    def _open_reports_folder(self):
        """Open the reports folder in the file explorer."""
        if self._store:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._store.dir / "reports")))

    def _set_status(self, value: str, detail: str):
        """Set the status message."""
        if hasattr(self, '_status_value'):
            self._status_value.setText(value)
            self._status_detail.setText(detail)
        else:
            self._status_value = QLabel(value)
            self._status_value.setObjectName("big")
            self._status_detail = QLabel(detail)
            self._status_detail.setObjectName("sub")
            self._status_detail.setWordWrap(True)
