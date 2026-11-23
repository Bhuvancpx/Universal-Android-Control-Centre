"""Background polling thread with multi-device detection, dynamic target selection,
and non-blocking vitals streaming."""
from __future__ import annotations
import logging, time
from PySide6.QtCore import QThread, Signal
from core.adb import locate_adb
from core import parsers as P

log = logging.getLogger("rac.monitor")


class Monitor(QThread):
    sample = Signal(dict)
    static = Signal(dict)
    status = Signal(str, str)          # level (ok|warn|err), text
    devices_changed = Signal(list)     # list of AdbDevice objects

    def __init__(self, adb, interval=2.0):
        super().__init__()
        self.adb = adb
        self.interval = interval
        self._run = True
        self._target_serial: str | None = None
        self._known_serials: list[str] = []

    def stop(self):
        self._run = False

    def select_device(self, serial: str | None):
        """Request switching the active monitor device."""
        self._target_serial = serial.strip() if serial else None

    def _sleep(self, s):
        end = time.time() + s
        while self._run and time.time() < end:
            time.sleep(0.1)

    def run(self):
        have_static, prev = False, None
        last_dev_check = 0.0

        while self._run:
            t0 = time.time()
            try:
                # 1. Ensure ADB binary is located
                if not self.adb.path:
                    self.adb.path = locate_adb(self.adb.user_path)
                    if not self.adb.path:
                        self.status.emit("err", "adb.exe not found - use 'Set adb.exe…'")
                        self._sleep(3)
                        continue

                # 2. Check connected devices
                devs = self.adb.devices()
                current_serials = [d.serial for d in devs]
                if current_serials != self._known_serials or (time.time() - last_dev_check > 5):
                    self._known_serials = current_serials
                    last_dev_check = time.time()
                    self.devices_changed.emit(devs)

                ready = [d for d in devs if d.is_ready]

                if not ready:
                    self.adb.set_serial(None)
                    have_static, prev = False, None
                    unauth = any(d.state == "unauthorized" for d in devs)
                    offline = any(d.state == "offline" for d in devs)
                    if unauth:
                        self.status.emit("warn", "Device unauthorized: accept USB debugging RSA prompt on phone")
                    elif offline:
                        self.status.emit("warn", "Device offline: reconnect USB cable or toggle debugging")
                    else:
                        self.status.emit("warn", "No Android device detected: connect via USB or Wireless ADB")
                    self._sleep(2.0)
                    continue

                # 3. Determine active device
                ready_serials = [d.serial for d in ready]
                if self._target_serial and self._target_serial in ready_serials:
                    active_serial = self._target_serial
                elif len(ready) == 1:
                    active_serial = ready[0].serial
                    self._target_serial = active_serial
                elif self.adb.serial in ready_serials:
                    active_serial = self.adb.serial
                else:
                    active_serial = ready[0].serial
                    self._target_serial = active_serial

                # If device switched, reset static info and prev CPU state
                # (set_serial defers the switch while an apply/restore is in flight)
                if self.adb.serial != active_serial:
                    if self.adb.set_serial(active_serial):
                        have_static = False
                        prev = None

                # 4. Fetch static info once per device connection
                if not have_static:
                    static_res = self.adb.sh(P.STATIC, check=False)
                    info = P.parse_static(static_res.out, serial=self.adb.serial)
                    self.static.emit(info)
                    have_static = True

                # 5. Fetch live vitals
                r = self.adb.sh(P.LIVE, timeout=20, check=False, quiet=True)
                data, prev = P.parse_live(r.out, prev)
                self.sample.emit(data)
                self.status.emit("ok", f"Connected: {self.adb.serial}")

            except Exception as e:
                log.exception("monitor loop error")
                self.status.emit("err", f"ADB error: {str(e)[:80]}")

            self._sleep(max(0.2, self.interval - (time.time() - t0)))
