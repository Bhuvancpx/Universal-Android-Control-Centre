"""About page: versions, data location and the diagnostic methodology in plain language."""
from __future__ import annotations

import platform
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QWidget

from core import APP_NAME, APP_VERSION
from core.adb import AdbError
from ..widgets import Badge, Card, button, hbox, label, scrollable, vbox


class AboutPage(QWidget):
    def __init__(self, adb, store, parent=None):
        super().__init__(parent)
        self.adb = adb
        self.store = store

        title = label(APP_NAME, "h1")
        version = Badge(f"version {APP_VERSION}", "info")
        top = hbox(title, version, None)

        what = Card("What this application does")
        what.add(label(
            "Reads Android device state over ADB (no root), turns it into evidence-based findings "
            "and keeps every change reversible. It never invents a metric: when Android denies a "
            "probe to the shell user, the result is marked restricted and lowers diagnostic "
            "coverage instead of counting as healthy.", "note"))

        method = Card("Diagnostic methodology")
        method.add(label(
            "• Health: scored from measured findings only; a LOW finding counts half, a CRITICAL "
            "or insufficient evidence produces no score.\n"
            "• Coverage: share of applicable checks with usable evidence. Restricted, failed and "
            "not-assessed checks reduce it.\n"
            "• Confidence: reliability of the conclusions, weighted by how each finding was "
            "obtained (verified, reported, estimated).\n"
            "• Cross-metric checks only fire when independent measurements agree, so a single "
            "noisy sample cannot produce a warning.", "note"))

        self.adb_row = label("ADB: checking...", "note")
        self.env_row = label(
            f"Python {platform.python_version()} · {platform.system()} {platform.release()} · "
            f"data folder {self.store.dir}", "note")
        runtime = Card("Runtime")
        runtime.add(self.adb_row)
        runtime.add(self.env_row)
        open_btn = button("Open data folder", self._open_data, "ghost")
        runtime.add(hbox(open_btn, None))

        limits = Card("Honest limitations")
        limits.add(label(
            "• Everything runs as the unprivileged ADB shell user; root-only data is unavailable.\n"
            "• FPS, audio quality and real power draw cannot be measured over ADB, so they are "
            "not reported.\n"
            "• Capability and device behaviour are verified with simulated ADB output in the test "
            "suite; verify against your own phone with the first diagnostics run.", "note"))

        body = vbox(what, method, runtime, limits, None, spacing=12)
        content = QWidget()
        content.setLayout(body)
        outer = vbox(top, scrollable(content), margins=(22, 18, 22, 18), spacing=14)
        self.setLayout(outer)

    def on_shown(self):
        try:
            res = self.adb.version() if getattr(self.adb, "path", None) else None
            version = (res.out or "").splitlines()[0].strip() if res is not None and res.ok else None
        except AdbError:
            version = None
        if version:
            self.adb_row.setText(f"ADB: {version} · {self.adb.path}")
        elif getattr(self.adb, "path", None):
            self.adb_row.setText(f"ADB configured at {self.adb.path} (version not readable)")
        else:
            self.adb_row.setText("ADB: not found. Set the path in Settings to use device features.")

    def _open_data(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self.store.dir))))
