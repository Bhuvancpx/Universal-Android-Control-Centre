"""Background monitor: one thread, one device, no duplicate workers.

It polls only while it is running and not paused, emits a static profile once per connected
device and a live sample per interval. Only one Monitor instance may run at a time; the window
keeps the single instance and stops it on close.
"""
from __future__ import annotations

import logging
import time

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
        self.interval = max(0.5, float(interval))
        self._run = True
        self._paused = False
        self._known_devices: list[tuple[str, str]] = []

    @property
    def _target_serial(self) -> str | None:
        req = getattr(self.adb, "requested_serial", None)
        return req if req is not None else getattr(self.adb, "serial", None)

    # ----------------------------------------------------------- controls
    def stop(self):
        self._run = False

    def pause(self):
        self._paused = True

    def resume(self):
        self._paused = False

    @property
    def paused(self) -> bool:
        return self._paused

    def set_interval(self, seconds: float):
        self.interval = max(0.5, min(60.0, float(seconds)))

    def select_device(self, serial: str | None):
        self.adb.set_serial(serial)

    def _sleep(self, seconds: float):
        end = time.time() + seconds
        while self._run and time.time() < end:
            time.sleep(0.1)

    # --------------------------------------------------------------- loop
    def run(self):
        have_static, prev, active_serial = False, None, None
        last_dev_check = 0.0

        while self._run:
            if self._paused:
                self._sleep(0.25)
                continue
            t0 = time.time()
            try:
                if not self.adb.path:
                    self.adb.path = locate_adb(self.adb.user_path)
                    if not self.adb.path:
                        self.status.emit("err", "adb.exe not found - set it in Settings")
                        self._sleep(3)
                        continue

                devs = self.adb.devices()
                current_sig = [(d.serial, d.state) for d in devs]
                if current_sig != self._known_devices or (time.time() - last_dev_check > 5):
                    self._known_devices = current_sig
                    last_dev_check = time.time()
                    self.devices_changed.emit(devs)

                reconcile = getattr(self.adb, "reconcile_devices", None)
                bound_serial = reconcile(devs) if reconcile else getattr(self.adb, "serial", None)

                if not bound_serial:
                    have_static, prev, active_serial = False, None, None
                    req = getattr(self.adb, "requested_serial", None)
                    req_dev = next((d for d in devs if d.serial == req), None) if req else None
                    ready = [d for d in devs if d.is_ready]
                    if req_dev is not None and req_dev.state == "unauthorized":
                        self.status.emit("warn", "Device unauthorized: accept the USB debugging prompt on the phone")
                    elif req_dev is not None and req_dev.state == "offline":
                        self.status.emit("warn", "Device offline: reconnect the cable or toggle USB debugging")
                    elif req is not None:
                        self.status.emit("warn", f"Selected device {req} is unavailable or disconnected")
                    elif any(d.state == "unauthorized" for d in devs):
                        self.status.emit("warn", "Device unauthorized: accept the USB debugging prompt on the phone")
                    elif any(d.state == "offline" for d in devs):
                        self.status.emit("warn", "Device offline: reconnect the cable or toggle USB debugging")
                    elif len(ready) > 1:
                        self.status.emit("warn", "Several devices connected: select the target in the device list")
                    else:
                        self.status.emit("warn", "No Android device detected: connect by USB or Wireless ADB")
                    self._sleep(2.0)
                    continue

                sess = self.adb.begin_operation()
                try:
                    if sess.serial != active_serial:
                        have_static, prev, active_serial = False, None, sess.serial

                    if not have_static:
                        static_res = sess.sh(P.STATIC, timeout=45, check=False)
                        if not self._is_stale(sess):
                            info = P.parse_static(static_res.out, serial=sess.serial)
                            self.static.emit(info)
                            have_static = True

                    r = sess.sh(P.LIVE, timeout=30, check=False, quiet=True)
                    data, prev = P.parse_live(r.out, prev)
                    if not self._is_stale(sess):
                        self.sample.emit(data)
                        self.status.emit("ok", f"Connected: {sess.serial}")
                    else:
                        have_static, prev = False, None
                finally:
                    self.adb.end_operation(sess)

            except Exception as e:                     # device unplugged mid-poll, timeout, ...
                log.exception("monitor loop error")
                self.status.emit("err", f"ADB error: {str(e)[:100]}")
                have_static, prev, active_serial = False, None, None

            self._sleep(max(0.2, self.interval - (time.time() - t0)))

    def _is_stale(self, sess) -> bool:
        if getattr(self.adb, "is_switch_pending", False):
            return True
        req = getattr(self.adb, "requested_serial", None)
        if req is not None and req != sess.serial:
            return True
        return getattr(self.adb, "serial", None) != sess.serial
