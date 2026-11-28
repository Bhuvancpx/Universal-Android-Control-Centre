"""Settings: ADB location, wireless ADB, storage locations and the application log."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QWidget,
)

from core import report_storage
from core.adb import locate_adb
from ..widgets import Badge, Card, button, hbox, label, run_async, scrollable, vbox
from .. import theme as theme_module


class SettingsPage(QWidget):
    adb_changed = Signal(str)
    connection_changed = Signal()
    report_dir_changed = Signal(str)
    status = Signal(str, str)

    def __init__(self, adb, store, parent=None):
        super().__init__(parent)
        self.adb = adb
        self.store = store

        # ---- adb location
        self.adb_path = QLineEdit(adb.path or "")
        self.adb_path.setPlaceholderText(r"C:\platform-tools\adb.exe")
        self.adb_badge = Badge("not verified", "muted")
        adb_card = Card("ADB executable")
        adb_card.add(label(
            "ADB is looked up from this setting, the ADB_PATH / ANDROID_HOME environment variables, "
            "a platform-tools folder next to main.py, and finally PATH.", "note"))
        adb_card.add(hbox(self.adb_path, button("Auto-detect", self.detect_adb, "ghost"),
                          button("Save", self.save_adb, "primary"), self.adb_badge))
        adb_card.add(label("Version: not checked yet", "note"))
        self.version_label = adb_card.body.itemAt(adb_card.body.count() - 1).widget()

        # ---- wireless adb
        self.wireless_addr = QLineEdit()
        self.wireless_addr.setPlaceholderText("phone IP:port, e.g. 192.168.1.50:5555")
        self.pair_addr = QLineEdit()
        self.pair_addr.setPlaceholderText("pairing IP:port shown on the phone")
        self.pair_code = QLineEdit()
        self.pair_code.setPlaceholderText("6-digit pairing code")
        self.wireless_note = label("Wireless debugging must be enabled in developer options (Android 11+ "
                                   "for pairing).", "note")
        wl_card = Card("Wireless ADB")
        wl_card.add(hbox(self.wireless_addr, button("Connect", self.connect_wireless, "primary"),
                         button("Disconnect", self.disconnect_wireless, "ghost")))
        wl_card.add(hbox(self.pair_addr, self.pair_code, button("Pair", self.pair_wireless)))
        wl_card.add(self.wireless_note)

        # ---- report storage
        self.report_path = QLineEdit(str(report_storage.configured_dir(store)))
        self.report_path.setPlaceholderText(r"C:\Users\you\Documents\UACC reports")
        self.report_path.setToolTip(
            "Folder for generated diagnostic reports (TXT/JSON/HTML) and recorded CSV sessions. "
            "Type or paste a path, or use Browse.")
        self.report_path.returnPressed.connect(self.save_report_dir)
        self.report_badge = Badge("default folder", "muted")
        self.report_note = label("", "note")
        report_card = Card("Report storage")
        report_card.add(label(
            "Generated diagnostic reports and recorded sessions are saved in this folder. "
            "The choice is remembered between restarts; the default stays inside the "
            "application's own data folder.", "note"))
        report_card.add(hbox(self.report_path,
                             button("Browse...", self.browse_report_dir, "ghost"),
                             button("Save", self.save_report_dir, "primary"),
                             self.report_badge))
        report_card.add(hbox(button("Open Folder", self.open_report_folder, "ghost"),
                             button("Reset to Default", self.reset_report_dir, "ghost"), None))
        report_card.add(self.report_note)

        # ---- data locations
        self.folder_label = label(str(store.dir), "mono")
        data_card = Card("Data, backups and logs")
        data_card.add(label("Per-device backups, snapshots, diagnostic sessions and logs live here:", "note"))
        data_card.add(self.folder_label)
        self.legacy_btn = button("Adopt legacy backups for this device", self.adopt_legacy, "ghost")
        self.legacy_btn.setToolTip(
            "Backups written by an older version were not tied to a device. They are quarantined; "
            "this assigns them to the selected device only after your confirmation.")
        data_card.add(hbox(button("Open folder", self.open_folder, "ghost"), self.legacy_btn, None))
        self.legacy_note = label("", "note")
        data_card.add(self.legacy_note)

        # ---- appearance / theme
        appearance_card = Card("Appearance")
        appearance_label = label("Theme:", "note")
        appearance_card.add(appearance_label)

        # Theme preview cards grid
        self._theme_buttons: list[QWidget] = []
        theme_infos = [
            ("midnight", "#0B0D12", "#12151D", "#4F7DFF", "#E8EBF2", "Midnight"),
            ("ocean", "#0C1824", "#14202e", "#00D4AA", "#C0D8FF", "Ocean"),
            ("violet", "#1A0C2E", "#25153F", "#A97FFF", "#D8C0E8", "Violet"),
            ("sage", "#181E14", "#1F281A", "#6CC26C", "#D0E8D0", "Sage"),
            ("ember", "#1A140E", "#251D0F", "#FF9500", "#E8D0A0", "Ember"),
            ("rose", "#2A0D1E", "#351520", "#E6507E", "#F8C8D0", "Rose"),
        ]

        # Load current theme index
        current_name = theme_module.current_theme.name
        theme_names_list = [t[0] for t in theme_infos]
        if current_name in theme_names_list:
            current_idx = theme_names_list.index(current_name)
        else:
            current_idx = 0

        for i, (tname, bg, surface, accent, text, tdisplay) in enumerate(theme_infos):
            btn = QPushButton()
            btn.setCheckable(True)
            btn.setFixedSize(140, 96)
            btn.setStyleSheet(f"""
                QPushButton {{
                    background: {bg};
                    border: 2px solid {"#4F7DFF" if i == current_idx else "transparent"};
                    border-radius: 8px;
                    margin: 4px;
                    color: {text};
                    font-weight: 600;
                    font-size: 11px;
                }}
                QPushButton::hover {{
                    border: 2px solid {"#4F7DFF" if i == current_idx else "#6B92FF"};
                }}
                QPushButton:checked {{
                    border: 2px solid {"#4F7DFF" if i == current_idx else "#6B92FF"};
                    background: {surface};
                }}
            """)
            # Store theme name in object for click handling
            btn.setProperty("theme_name", tname)
            btn.clicked.connect(lambda checked, name=tname: self._on_theme_selected(name))
            if i == current_idx:
                btn.setChecked(True)
            self._theme_buttons.append(btn)
            appearance_card.add(btn)

        # Also keep a hidden combo for accessibility/keyboard nav
        self.theme_combo = QComboBox()
        self.theme_combo.addItems([t[4] for t in theme_infos])
        current_name = theme_module.current_theme.name
        theme_display_names = [t[4] for t in theme_infos]
        if current_name in [t[0] for t in theme_infos]:
            idx = [t[0] for t in theme_infos].index(current_name)
            self.theme_combo.setCurrentIndex(idx)
        self.theme_combo.currentIndexChanged.connect(self._on_theme_changed_combo)

        # ---- log
        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("mono")
        self.log_view.setReadOnly(True)
        self.log_view.setPlaceholderText("Application log (app.log)")
        log_card = Card("Application log")
        log_card.add(self.log_view, 1)
        log_card.add(hbox(button("Refresh log", self.refresh_log, "ghost"),
                          button("Open log file", self.open_log, "ghost"), None))

        content = QWidget()
        root = vbox(margins=(22, 18, 22, 22), spacing=12)
        root.addWidget(adb_card)
        root.addWidget(wl_card)
        root.addWidget(report_card)
        root.addWidget(data_card)
        root.addWidget(log_card, 1)
        content.setLayout(root)
        outer = vbox()
        outer.addWidget(scrollable(content))
        self.setLayout(outer)
        self.refresh_log()

    # ----------------------------------------------------------------- adb
    def detect_adb(self):
        path = locate_adb(None)
        if path:
            self.adb_path.setText(path)
            self.status.emit("ok", f"Found adb at {path}")
        else:
            self.status.emit("err", "adb.exe was not found. Install platform-tools or set the path manually.")

    def save_adb(self):
        path = (self.adb_path.text() or "").strip().strip('"')
        if not path:
            self.status.emit("warn", "Enter a path to adb.exe first.")
            return
        p = Path(path)
        if p.is_dir():
            p = p / "adb.exe"
        if not p.is_file():
            self.status.emit("err", f"No adb executable at {p}")
            self.adb_badge.set_tone("bad", "missing")
            return
        self.adb.user_path = str(p)
        self.adb.path = str(p)
        self.store.cfg["adb_path"] = str(p)
        self.store.save_cfg()
        self.adb_path.setText(str(p))
        self.adb_badge.set_tone("ok", "saved")
        self.status.emit("ok", "ADB path saved.")
        self.adb_changed.emit(str(p))
        self.check_version()

    def check_version(self):
        if not self.adb.path:
            self.version_label.setText("Version: adb not located")
            return
        run_async(self.adb.version, self._version_done)

    def _version_done(self, res, err):
        if err is not None or res is None:
            self.version_label.setText("Version: could not run adb")
            self.adb_badge.set_tone("bad", "not working")
            return
        first = (res.out or "").strip().splitlines()
        self.version_label.setText("Version: " + (first[0] if first else "no output"))
        self.adb_badge.set_tone("ok" if res.ok else "warn", "working" if res.ok else f"exit {res.rc}")

    # ------------------------------------------------------------ wireless
    def connect_wireless(self):
        addr = (self.wireless_addr.text() or "").strip()
        if not addr:
            self.status.emit("warn", "Enter the phone address (IP:port).")
            return
        self.status.emit("info", f"Connecting to {addr}...")
        run_async(lambda: self.adb.connect(addr), self._wireless_done)

    def pair_wireless(self):
        addr = (self.pair_addr.text() or "").strip()
        code = (self.pair_code.text() or "").strip()
        if not addr or not code:
            self.status.emit("warn", "Enter the pairing address and the 6-digit code.")
            return
        self.status.emit("info", f"Pairing with {addr}...")
        run_async(lambda: self.adb.pair(addr, code), self._wireless_done)

    def disconnect_wireless(self):
        run_async(lambda: self.adb.disconnect(), self._wireless_done)

    def _wireless_done(self, res, err):
        if err is not None:
            self.status.emit("err", f"Wireless ADB failed: {err}")
            return
        self.wireless_note.setText(res.out or "no output")
        self.status.emit("ok" if res.ok else "err", res.out[:160] or "no output")
        if res.ok:
            self.connection_changed.emit()

    # ------------------------------------------------------ report storage
    def browse_report_dir(self):
        start = str(report_storage.configured_dir(self.store))
        chosen = QFileDialog.getExistingDirectory(self, "Choose the report folder", start)
        if not chosen:
            return
        self.report_path.setText(chosen)
        self.save_report_dir()

    def save_report_dir(self):
        raw = self.report_path.text()
        folder, state, message = report_storage.prepare(raw, create=False)
        if folder is None and state == report_storage.STATE_MISSING:
            wanted = report_storage.normalize(raw)
            answer = QMessageBox.question(
                self, "Create report folder",
                f"{wanted}\n\nThis folder does not exist. Create it now?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes)
            if answer == QMessageBox.StandardButton.Yes:
                folder, state, message = report_storage.prepare(raw, create=True)
        if folder is None:
            tone = "bad" if state in (report_storage.STATE_DENIED, report_storage.STATE_FILE,
                                       report_storage.STATE_DRIVE) else "warn"
            self._report_feedback(tone, message)
            self.status.emit("warn" if tone == "warn" else "err", message)
            return
        try:
            stored = report_storage.remember(self.store, folder)
        except Exception as ex:
            self._report_feedback("bad", f"Could not save the folder setting: {ex}")
            self.status.emit("err", f"Could not save the report folder: {ex}")
            return
        self.report_path.setText(str(stored))
        self._report_feedback("ok", f"Saved. {message}")
        self.status.emit("ok", f"Report folder set to {stored}")
        self.report_dir_changed.emit(str(stored))

    def reset_report_dir(self):
        try:
            folder = report_storage.forget(self.store)
        except Exception as ex:
            self._report_feedback("bad", f"Could not reset the folder setting: {ex}")
            self.status.emit("err", f"Could not reset the report folder: {ex}")
            return
        self.report_path.setText(str(folder))
        _path, state, message = report_storage.prepare(folder, create=True)
        self._report_feedback("ok", f"Reset to the default folder. {message}")
        self.status.emit("ok", f"Report folder reset to the default: {folder}")
        self.report_dir_changed.emit(str(folder))

    def open_report_folder(self):
        folder = report_storage.configured_dir(self.store)
        prepared, _state, message = report_storage.prepare(folder, create=True)
        if prepared is None:
            self._report_feedback("bad", message)
            self.status.emit("err", f"Cannot open the report folder: {message}")
            return
        if self._open_path(prepared):
            self.status.emit("ok", f"Opened {prepared}")
        else:
            self._report_feedback("bad", f"Windows could not open {prepared}.")
            self.status.emit("err", f"Could not open {prepared}")

    def _report_feedback(self, tone: str, text: str):
        labels = {"ok": "folder ready", "warn": "check folder", "bad": "folder unavailable",
                  "info": "default folder", "muted": "default folder"}
        self.report_badge.set_tone(tone, labels.get(tone, "report folder"))
        self.report_note.setText(text)

    def _refresh_report_dir(self):
        folder = report_storage.configured_dir(self.store)
        self.report_path.setText(str(folder))
        state, message = report_storage.inspect(folder)
        tone = {report_storage.STATE_OK: "ok", report_storage.STATE_MISSING: "warn",
                report_storage.STATE_DENIED: "bad", report_storage.STATE_FILE: "bad",
                report_storage.STATE_DRIVE: "bad",
                report_storage.STATE_INVALID: "warn"}.get(state, "warn")
        self._report_feedback(tone, message)

    # --------------------------------------------------------------- data
    def open_folder(self):
        if not self._open_path(Path(self.store.dir)):
            self.status.emit("err", f"Could not open {self.store.dir}")

    def open_log(self):
        if not self._open_path(Path(self.store.log_file)):
            self.status.emit("err", f"Could not open {self.store.log_file}")

    @staticmethod
    def _open_path(path: Path) -> bool:
        try:
            if sys.platform == "win32":
                os.startfile(str(path))          # noqa: S606 - user initiated
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
            return True
        except Exception:
            return False

    def adopt_legacy(self):
        serial = getattr(self.adb, "serial", None)
        if not serial:
            QMessageBox.information(self, "No device", "Select a connected device first.")
            return
        res = QMessageBox.question(
            self, "Adopt legacy backups",
            "Backups created by an older version were not tied to a device and are quarantined.\n\n"
            f"Assign them to {serial}? They will then be used only for that device.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if res != QMessageBox.StandardButton.Yes:
            return
        try:
            counts = self.store.adopt_legacy(serial)
            self.status.emit("ok", f"Adopted {counts['originals']} setting backup(s) and "
                                   f"{counts['apps']} app backup(s) for {serial}.")
        except Exception as ex:
            self.status.emit("err", f"Could not adopt backups: {ex}")
        self.refresh_state()

    # ---------------------------------------------------------------- log
    def refresh_log(self):
        try:
            self.log_view.setPlainText(self.store.tail_log(250))
        except Exception as ex:
            self.log_view.setPlainText(f"Could not read the log: {ex}")

    def refresh_state(self):
        self.legacy_btn.setEnabled(bool(self.store.has_legacy()))
        if self.store.has_legacy():
            self.legacy_note.setText(
                "Quarantined backups from an older version are present. They are not applied to any "
                "device until you adopt them above.")
        else:
            self.legacy_note.setText("No quarantined backups.")
        if self.adb.path:
            self.adb_path.setText(self.adb.path)
        self._refresh_report_dir()
        self.refresh_log()

    def _on_theme_selected(self, name: str):
        """Handle theme preview card selection."""
        try:
            theme_module.set_theme(name, cfg=self.store.cfg)
            self.store.save_cfg()
            # Update button states
            for btn in self._theme_buttons:
                tname = btn.property("theme_name")
                btn.setChecked(tname == name)
            self.status.emit("ok", f"Theme switched to {name.capitalize()}")
        except Exception as exc:
            self.status.emit("err", f"Failed to switch theme: {exc}")

    def _on_theme_changed_combo(self, index: int):
        """Handle combo box selection (keyboard accessibility)."""
        theme_names = ["midnight", "ocean", "violet", "sage", "ember", "rose"]
        name = theme_names[index] if 0 <= index < len(theme_names) else "midnight"
        self._on_theme_selected(name)

    def on_shown(self):
        self.refresh_state()
        if self.adb.path:
            self.check_version()
