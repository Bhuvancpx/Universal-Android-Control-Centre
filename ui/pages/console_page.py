"""ADB console: run a shell command on the selected device, with presets and risk confirmation."""
from __future__ import annotations

import re

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QLineEdit, QMessageBox, QPlainTextEdit, QWidget

from ..widgets import Badge, Card, button, hbox, label, run_async, vbox

PRESETS = [
    ("Device properties", "getprop | sort | head -n 60"),
    ("Battery dump", "dumpsys battery"),
    ("Battery stats summary", "dumpsys batterystats --charged | head -n 60"),
    ("Memory info", "dumpsys meminfo | head -n 40"),
    ("CPU info", "cat /proc/cpuinfo"),
    ("Storage usage", "df -h"),
    ("Top processes", "top -b -n 1 | head -n 25"),
    ("Installed user packages", "pm list packages -3"),
    ("Running services (shell view)", "dumpsys activity services | head -n 40"),
    ("Global settings", "settings list global | head -n 60"),
    ("Wi-Fi info", "dumpsys wifi | head -n 40"),
    ("Recent log lines", "logcat -d -t 120"),
]

RISKY = re.compile(r"\b(rm|reboot|format|wipe|mkfs|mount|dd|pm\s+(uninstall|disable|clear)|settings\s+put|"
                   r"settings\s+delete|cmd\s+appops\s+set|am\s+force-stop|stop|start)\b", re.I)


class ConsolePage(QWidget):
    status = Signal(str, str)

    def __init__(self, adb, parent=None):
        super().__init__(parent)
        self.adb = adb
        self.history = []

        self.preset = QComboBox()
        self.preset.addItem("Preset commands...", None)
        for title, cmd in PRESETS:
            self.preset.addItem(title, cmd)
        self.preset.currentIndexChanged.connect(self._use_preset)

        self.command = QLineEdit()
        self.command.setPlaceholderText("adb shell command (runs on the selected device)")
        self.command.returnPressed.connect(self.run_command)
        self.run_btn = button("Run on device", self.run_command, "primary")
        self.clear_btn = button("Clear output", self._clear, "ghost")
        self.badge = Badge("target: none", "muted")

        top = hbox(self.preset, self.command, self.run_btn, self.badge, None)
        self.output = QPlainTextEdit()
        self.output.setObjectName("mono")
        self.output.setReadOnly(True)
        self.output.setPlaceholderText("Command output appears here (stdout and stderr).")

        out_card = Card("Output")
        out_card.add(self.output, 1)

        warn = label(
            "Commands run as the unprivileged ADB shell user on exactly one device. Anything that "
            "writes settings or removes packages needs a confirmation, and this console does not "
            "replace the backed-up changes in the Optimization page.", "note")
        root = vbox(margins=(22, 18, 22, 18), spacing=12)
        root.addLayout(top)
        root.addWidget(warn)
        root.addWidget(out_card, 1)
        root.addLayout(hbox(self.clear_btn, None))
        self.setLayout(root)

    def set_target(self, serial: str | None):
        self.badge.set_tone("ok" if serial else "warn", f"target: {serial or 'none'}")

    def _use_preset(self, index: int):
        cmd = self.preset.itemData(index)
        if cmd:
            self.command.setText(cmd)

    def _clear(self):
        self.output.clear()

    def run_command(self):
        cmd = (self.command.text() or "").strip()
        if not cmd:
            return
        serial = getattr(self.adb, "serial", None)
        if not serial:
            self.status.emit("warn", "No device selected.")
            return
        if RISKY.search(cmd):
            res = QMessageBox.question(
                self, "Confirm potentially destructive command",
                f"This command looks like it changes the device:\n\n{cmd}\n\n"
                "It is not backed up by this console. Continue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if res != QMessageBox.StandardButton.Yes:
                self.status.emit("warn", "Command cancelled.")
                return
        self.output.appendPlainText(f"$ {cmd}")
        self.status.emit("info", "Running command on device...")

        def job():
            begin = getattr(self.adb, "begin_operation", None)
            if begin:
                sess = begin()
                try:
                    return sess.serial, getattr(sess, "epoch", 0), sess.sh(cmd, timeout=60, check=False)
                finally:
                    self.adb.end_operation(sess)
            return getattr(self.adb, "serial", None), getattr(self.adb, "selection_epoch", 0), self.adb.sh(cmd, timeout=60, check=False)

        run_async(job, self._done)

    def _done(self, res, err):
        if err is not None:
            self.output.appendPlainText(f"[error] {err}")
            self.status.emit("err", f"Command failed: {err}")
            return
        op_serial, op_epoch, cmd_res = res
        if op_serial != getattr(self.adb, "serial", None) or op_epoch != getattr(self.adb, "selection_epoch", op_epoch):
            self.output.appendPlainText(f"[stale output from {op_serial} discarded after device switch]\n")
            return
        self.history.append(cmd_res)
        self.output.appendPlainText(cmd_res.out or "(no output)")
        self.output.appendPlainText(f"[exit {cmd_res.rc} · ok={cmd_res.ok}]\n")
        self.command.clear()
        self.status.emit("ok" if cmd_res.ok else "warn",
                         f"Command finished (exit {cmd_res.rc}).")
