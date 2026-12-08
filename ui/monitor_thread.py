from __future__ import annotations
import logging, threading, time
from PySide6.QtCore import QThread, Signal
from core.adb import locate_adb
from core import parsers as P

log = logging.getLogger("rac.monitor")


class Monitor(QThread):
    sample = Signal(dict)
    static = Signal(dict)
    status = Signal(str, str)   # level (ok|warn|err), text

    def __init__(self, adb, interval=2.0):
        super().__init__()
        self.adb, self.interval, self._run = adb, interval, True
        self._wake = threading.Event()

    def stop(self):
        self._run = False

    def nudge(self):
        """Ask the loop to take its next sample immediately (Refresh action)."""
        self._wake.set()

    def _sleep(self, s):
        end = time.time() + s
        while self._run and time.time() < end:
            if self._wake.wait(min(0.1, max(0.0, end - time.time()))):
                self._wake.clear()
                return

    def run(self):
        have_static, prev, transport = False, None, None
        while self._run:
            t0 = time.time()
            try:
                if not self.adb.path:
                    self.adb.path = locate_adb(self.adb.user_path)
                    if not self.adb.path:
                        self.status.emit("err", "adb.exe not found - use 'Set adb.exe…'")
                        self._sleep(3); continue
                devs = self.adb.devices()
                ready = [d for d in devs if d[1] == "device"]
                if not ready:
                    self.adb.serial, have_static, prev, transport = None, False, None, None
                    unauth = any(d[1] == "unauthorized" for d in devs)
                    self.status.emit("warn", "Unauthorized: accept the USB-debugging prompt on the phone" if unauth
                                     else "No device: connect the phone with USB debugging on")
                    self._sleep(2.5); continue
                if self.adb.serial not in [d[0] for d in ready]:
                    self.adb.serial, have_static, prev = ready[0][0], False, None
                    self.adb.transport = _transport_from_line(ready[0][2])
                if not have_static:
                    self.static.emit(P.parse_static(self.adb.sh(P.STATIC, check=False).out))
                    have_static = True
                self._transport = self.adb.transport
                r = self.adb.sh(P.LIVE, timeout=20, check=False)
                data, prev = P.parse_live(r.out, prev)
                self.sample.emit(data)
                self.status.emit("ok", f"Connected: {self.adb.serial}")
            except Exception as e:
                log.exception("monitor loop error")
                self.status.emit("err", f"ADB error: {str(e)[:80]}")
            self._sleep(max(0.2, self.interval - (time.time() - t0)))


def _transport_from_line(line):
    """Extract the transport type from an 'adb devices -l' line.

    ADB devices -l emits tokens like 'usb:1-2.3' or 'transport:192.168.1.5:5555'
    for network-connected devices. Return the transport value or None.
    """
    for token in line.split():
        if token.startswith("usb:") or token.startswith("transport:"):
            return token.split(":", 1)[1]
    return None
