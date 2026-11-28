"""ADB wrapper: locates adb.exe, detects devices (USB, wireless, emulator),
manages target selection, and runs shell scripts through stdin without quoting issues."""
from __future__ import annotations
import logging, os, re, shutil, subprocess, threading, time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

log = logging.getLogger("rac.adb")
cmdlog = logging.getLogger("rac.adbcmd")   # structured ADB command log (see store.setup_logging)
SAFE_REMOTE = re.compile(r"^/[\w ./()+,@#%=~\-]+$")
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
FAIL_RE = re.compile(r"Exception|Permission Denial|Error:|Unknown (command|option)|Bad argument|Unable to|Aborting|not allowed", re.I)


class AdbError(Exception):
    pass


class ConnectionState(str, Enum):
    """Deterministic device-connection and operation-lock states."""

    NO_DEVICE = "no_device"
    DEVICE_DETECTED = "device_detected"
    DEVICE_READY = "device_ready"
    DEVICE_UNAUTHORIZED = "device_unauthorized"
    DEVICE_OFFLINE = "device_offline"
    OPERATION_ACTIVE = "operation_active"
    SWITCH_PENDING = "switch_pending"


@dataclass
class Result:
    ok: bool
    out: str
    rc: int
    ms: float = 0.0


@dataclass
class AdbDevice:
    serial: str
    state: str  # "device", "unauthorized", "offline", "recovery", etc.
    raw: str = ""
    model: str = ""
    product: str = ""
    device_name: str = ""
    transport_id: str = ""
    connection_type: str = "usb"  # "usb", "wireless", "emulator"

    # Tuple emulation for backwards compatibility: (serial, state, raw)
    def __getitem__(self, idx: int) -> str:
        return (self.serial, self.state, self.raw)[idx]

    def __iter__(self):
        return iter((self.serial, self.state, self.raw))

    def __len__(self) -> int:
        return 3

    @property
    def display_name(self) -> str:
        tag = "[WiFi] " if self.connection_type == "wireless" else ("[EMU] " if self.connection_type == "emulator" else "[USB] ")
        label = self.model or self.device_name or self.product or self.serial
        if self.model and self.model != self.serial:
            return f"{tag}{self.model} ({self.serial})"
        return f"{tag}{label}"

    @property
    def is_ready(self) -> bool:
        return self.state == "device"


def parse_device_line(line: str) -> AdbDevice | None:
    line = line.strip()
    if not line or line.startswith("*") or line.startswith("List of devices"):
        return None
    parts = line.split()
    if len(parts) < 2:
        return None
    serial, state = parts[0], parts[1]

    # Connection type detection
    if ":" in serial and re.match(r"^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}:\d+", serial):
        conn_type = "wireless"
    elif serial.startswith("emulator-"):
        conn_type = "emulator"
    else:
        conn_type = "usb"

    def _extract(key: str) -> str:
        m = re.search(rf"\b{key}:(\S+)", line)
        return m.group(1).replace("_", " ") if m else ""

    return AdbDevice(
        serial=serial,
        state=state,
        raw=line,
        model=_extract("model"),
        product=_extract("product"),
        device_name=_extract("device"),
        transport_id=_extract("transport_id"),
        connection_type=conn_type
    )


def locate_adb(user_path: str | None = None) -> str | None:
    """Find adb.exe: explicit setting, ADB_PATH, local platform-tools folder, ANDROID_HOME, PATH."""
    cands = [user_path, os.environ.get("ADB_PATH"),
             str(Path(__file__).resolve().parents[1] / "platform-tools" / "adb.exe"), shutil.which("adb")]
    for root in (os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT")):
        if root:
            cands.append(str(Path(root) / "platform-tools" / "adb.exe"))
    for c in cands:
        if not c:
            continue
        p = Path(c)
        if p.is_dir():
            p = p / "adb.exe"
        if p.is_file():
            return str(p)
    return None


class Session:
    """A handle pinned to ONE device serial. Every command issued through it goes to that
    serial even if the app's selected device changes meanwhile."""

    def __init__(self, adb: "Adb", serial: str, epoch: int = 0):
        self._adb, self.serial, self.epoch = adb, serial, epoch

    def sh(self, script: str, timeout: int = 25, check: bool = True, quiet: bool = False) -> Result:
        return self._adb._sh(self.serial, script, timeout, check, quiet)

    def pull(self, remote: str, local: str, timeout: int = 120) -> Result:
        return self._adb._transfer(self.serial, "pull", remote, local, timeout)

    def push(self, local: str, remote: str, timeout: int = 120) -> Result:
        return self._adb._transfer(self.serial, "push", local, remote, timeout)


class Adb:
    def __init__(self, path: str | None = None):
        self.path = path
        self.user_path: str | None = None
        self.serial: str | None = None
        self._tlock = threading.RLock()
        self._busy = 0                      # number of operations currently pinned to self.serial
        self._pending: tuple | None = None  # a device switch requested while an operation was running
        self._requested_serial: str | None = None
        self._explicit_selection: bool = False
        self._active_sessions: set[Session] = set()   # live pins, tracked by object identity
        self._last_devices: list[AdbDevice] = []
        self._devices_known: bool = False              # has discovery reported a list yet?
        self._state: ConnectionState = ConnectionState.NO_DEVICE
        self._epoch: int = 0
        self._scan_epoch: int = 0

    @property
    def requested_serial(self) -> str | None:
        with self._tlock:
            return self._requested_serial

    @property
    def pending_serial(self) -> str | None:
        with self._tlock:
            return self._pending[0] if self._pending is not None else None

    @property
    def connection_state(self) -> ConnectionState:
        with self._tlock:
            return self._state

    @property
    def selection_epoch(self) -> int:
        with self._tlock:
            return self._epoch

    @property
    def explicit_selection(self) -> bool:
        with self._tlock:
            return self._explicit_selection

    def begin_device_scan(self) -> int:
        """Reserve a monotonic scan token so stale async device lists are ignored."""
        with self._tlock:
            self._scan_epoch += 1
            return self._scan_epoch

    def is_scan_stale(self, scan_epoch: int | None) -> bool:
        with self._tlock:
            return scan_epoch is not None and scan_epoch < self._scan_epoch

    @property
    def is_operation_active(self) -> bool:
        with self._tlock:
            return self._busy > 0

    @property
    def is_switch_pending(self) -> bool:
        with self._tlock:
            return self._busy > 0 and self._pending is not None and self._pending[0] != self.serial

    @property
    def last_devices(self) -> list[AdbDevice]:
        with self._tlock:
            return list(self._last_devices)

    @property
    def devices_known(self) -> bool:
        """True once discovery has reported a device list (even an empty one)."""
        with self._tlock:
            return self._devices_known

    @property
    def target_device(self) -> AdbDevice | None:
        with self._tlock:
            target = self._requested_serial or self.serial
            if not target:
                return None
            return next((d for d in self._last_devices if d.serial == target), None)

    @property
    def is_target_unavailable(self) -> bool:
        with self._tlock:
            if not self._requested_serial or not self._last_devices:
                return False
            d = next((x for x in self._last_devices if x.serial == self._requested_serial), None)
            return d is None or not d.is_ready

    def _is_ready_serial(self, serial: str | None) -> bool:
        """True when discovery currently reports this serial as an authorized device.

        Caller must hold self._tlock.
        """
        return any(d.serial == serial and d.is_ready for d in self._last_devices)

    def _update_state(self) -> None:
        """Recompute deterministic connection state. Caller must hold self._tlock."""
        if self._busy > 0:
            if self._pending is not None and self._pending[0] != self.serial:
                self._state = ConnectionState.SWITCH_PENDING
            else:
                self._state = ConnectionState.OPERATION_ACTIVE
            return
        devs = self._last_devices
        target = self._requested_serial or self.serial
        if not devs:
            # Discovery reports nothing attached. A remembered or operation-pinned serial is
            # not evidence that the phone is still there, so readiness is never claimed from
            # a serial alone; the pinned/operation state is reported by the branch above.
            self._state = ConnectionState.NO_DEVICE
            return
        if target:
            d = next((x for x in devs if x.serial == target), None)
            if d is not None:
                if d.is_ready:
                    self._state = ConnectionState.DEVICE_READY
                elif d.state == "unauthorized":
                    self._state = ConnectionState.DEVICE_UNAUTHORIZED
                elif d.state == "offline":
                    self._state = ConnectionState.DEVICE_OFFLINE
                else:
                    self._state = ConnectionState.DEVICE_DETECTED
                return
            self._state = ConnectionState.DEVICE_DETECTED if devs else ConnectionState.NO_DEVICE
            return
        if any(d.is_ready for d in devs):
            self._state = ConnectionState.DEVICE_DETECTED
        elif any(d.state == "unauthorized" for d in devs):
            self._state = ConnectionState.DEVICE_UNAUTHORIZED
        elif any(d.state == "offline" for d in devs):
            self._state = ConnectionState.DEVICE_OFFLINE
        else:
            self._state = ConnectionState.DEVICE_DETECTED

    # ---------- target selection (thread-safe, deferred while an operation is running)
    def set_serial(self, serial: str | None, *, explicit: bool = True) -> bool:
        """Change the active device. Returns False (and defers the change) while an operation is
        in flight, so a running apply/restore can never straddle two phones.

        The selection epoch advances only for a meaningful transition: a repeated request for
        the device that is already targeted changes nothing and does not invalidate results.
        """
        serial = serial.strip() if serial else None
        with self._tlock:
            wanted_explicit = bool(explicit and serial)
            request_changed = (serial != self._requested_serial
                               or wanted_explicit != self._explicit_selection)
            self._requested_serial = serial
            self._explicit_selection = wanted_explicit
            if request_changed:
                self._epoch += 1                 # the user's target intent changed
            if self._busy > 0:
                if serial != self.serial:
                    self._pending = (serial,)    # a no-op request defers nothing
                else:
                    # Asking for the pinned device again cancels any deferred switch.
                    self._pending = None
                self._update_state()
                return False
            self._pending = None
            if serial != self.serial:
                self.serial = serial
                if not request_changed:
                    self._epoch += 1             # the active target changed
            self._update_state()
            return True

    def select_device(self, serial: str | None) -> bool:
        """Explicitly set the active target serial."""
        return self.set_serial(serial, explicit=True)

    def reconcile_devices(self, devs: list[AdbDevice], scan_epoch: int | None = None) -> str | None:
        """Synchronize active serial and connection state with discovered ADB devices.

        Never alters the active target while an operation is running, never overrides an
        explicit user selection, ignores stale async device scans, and never guesses when
        multiple devices are ready. Automatic fallback applies only to implicitly adopted devices.
        """
        with self._tlock:
            if scan_epoch is not None and scan_epoch < self._scan_epoch:
                return self.serial
            # Background polls (scan_epoch=None) never mint a new scan generation: doing so
            # would silently invalidate an explicit rescan that is still in flight. Only
            # begin_device_scan() advances the generation, so stale manual results stay
            # rejected while the freshest background list is always applied.
            self._devices_known = True
            self._last_devices = list(devs or [])
            if self._busy > 0:
                self._update_state()
                return self.serial
            ready = [d for d in self._last_devices if d.is_ready]
            ready_serials = [d.serial for d in ready]
            target = self._requested_serial
            if target is None and self.serial and not self._explicit_selection and self.serial in ready_serials:
                target = self.serial
                self._requested_serial = target
            if target:
                if target in ready_serials:
                    if self.serial != target:
                        self.serial = target
                        self._epoch += 1
                elif not self._explicit_selection and len(ready) == 1:
                    # Implicitly adopted single device disappeared: adopt the only remaining ready device.
                    adopted = ready[0].serial
                    self._requested_serial = adopted
                    self._explicit_selection = False
                    if self.serial != adopted:
                        self.serial = adopted
                        self._epoch += 1
                else:
                    if self.serial is not None:
                        self.serial = None
                        self._epoch += 1
            else:
                if len(ready) == 1:
                    adopted = ready[0].serial
                    self._requested_serial = adopted
                    self._explicit_selection = False
                    if self.serial != adopted:
                        self.serial = adopted
                        self._epoch += 1
                else:
                    if self.serial is not None:
                        self.serial = None
                        self._epoch += 1
            self._update_state()
            return self.serial

    def begin_operation(self) -> Session:
        with self._tlock:
            if not self.serial:
                raise AdbError("No target Android device selected")
            sess = Session(self, self.serial, epoch=self._epoch)
            self._busy += 1
            self._active_sessions.add(sess)
            self._update_state()
            return sess

    def end_operation(self, sess: Session | None = None) -> None:
        """Release exactly one pinned operation.

        Only a session that is currently pinned can release it: an omitted, foreign,
        unknown or already-ended session changes nothing. The busy count therefore cannot
        be decremented twice or driven negative, and a pending device change is applied only
        after the last valid session has ended.
        """
        with self._tlock:
            if sess not in self._active_sessions:
                return
            self._active_sessions.discard(sess)
            self._busy = max(0, self._busy - 1)
            if self._busy > 0:
                self._update_state()
                return
            if self._pending is not None:
                target, self._pending = self._pending[0], None
                if self._devices_known and not self._is_ready_serial(target):
                    # The requested phone is gone: never adopt a missing target and never
                    # substitute another device. The explicit request stays recorded so the
                    # next discovery can re-adopt it, and the UI shows it as unavailable.
                    if self.serial is not None:
                        self.serial = None
                        self._epoch += 1
                elif target != self.serial:
                    self.serial = target
                    self._epoch += 1
            if self._devices_known and self.serial and not self._is_ready_serial(self.serial):
                # The pinned phone disappeared during the operation: stop claiming it.
                self.serial = None
                self._epoch += 1
            self._update_state()

    def _run(self, args: list[str], stdin: bytes | None = None, timeout: int = 25) -> tuple[int, str]:
        if not self.path:
            raise AdbError("adb.exe not found")
        p = subprocess.run([self.path] + args, input=stdin, capture_output=True,
                           timeout=timeout, creationflags=NO_WINDOW)
        out = (p.stdout + (b"\n" + p.stderr if p.stderr else b"")).decode("utf-8", "replace")
        out = out.replace("\r\n", "\n").replace("\r", "")
        out = "\n".join(l for l in out.split("\n") if not l.startswith("* daemon"))
        return p.returncode, out

    def version(self) -> Result:
        """`adb version` output; used by the settings page to prove the binary works."""
        rc, out = self._run(["version"], timeout=15)
        return Result(rc == 0, out.strip(), rc)

    def devices(self) -> list[AdbDevice]:
        """Detect all connected Android devices with detailed classification."""
        _, out = self._run(["devices", "-l"], timeout=15)
        res = []
        for line in out.splitlines()[1:]:
            dev = parse_device_line(line)
            if dev:
                res.append(dev)
        return res

    def validate_target(self) -> bool:
        """Verify that the currently selected device is connected and authorized."""
        if not self.serial:
            return False
        ready_serials = [d.serial for d in self.devices() if d.is_ready]
        return self.serial in ready_serials

    def connect(self, host_port: str) -> Result:
        """Connect to a device over Wireless ADB (e.g. 192.168.1.50:5555)."""
        rc, out = self._run(["connect", host_port.strip()], timeout=20)
        ok = rc == 0 and "connected to" in out.lower()
        return Result(ok, out.strip(), rc)

    def disconnect(self, host_port: str | None = None) -> Result:
        """Disconnect wireless device or all wireless devices."""
        args = ["disconnect", host_port.strip()] if host_port else ["disconnect"]
        rc, out = self._run(args, timeout=15)
        return Result(rc == 0, out.strip(), rc)

    def pair(self, host_port: str, code: str) -> Result:
        """Pair with a device for wireless debugging (Android 11+)."""
        rc, out = self._run(["pair", host_port.strip(), code.strip()], timeout=20)
        ok = rc == 0 and "successfully paired" in out.lower()
        return Result(ok, out.strip(), rc)

    # ---------- command execution
    def sh(self, script: str, timeout: int = 25, check: bool = True, quiet: bool = False) -> Result:
        """Run a multi-line sh script on the explicitly selected device.

        The serial is read ONCE here, so a single call can never be split across devices.
        Never executes if no device is selected. A timeout returns ok=False (never raises).
        check=True also treats Android error text (SecurityException, Unknown command...) as failure."""
        return self._sh(self.serial, script, timeout, check, quiet)

    def _sh(self, serial, script, timeout, check, quiet) -> Result:
        if not serial:
            raise AdbError("no device selected")
        t0 = time.time()
        try:
            rc, out = self._run(["-s", serial, "shell", "sh"],
                                stdin=(script.replace("\r", "") + "\n").encode(), timeout=timeout)
        except subprocess.TimeoutExpired:
            rc, out = -9, f"TIMEOUT after {timeout}s"
        ms = (time.time() - t0) * 1000
        ok = rc == 0 and not (check and FAIL_RE.search(out))
        if not quiet or not ok:
            one = " ; ".join(l.strip() for l in script.splitlines() if l.strip())[:300]
            (cmdlog.info if ok else cmdlog.warning)("[%s] rc=%s %dms ok=%s | %s | -> %s", serial, rc, ms, ok, one, out[:160].replace("\n", " / "))
        if not ok:
            log.warning("adb sh failed rc=%s script=%r out=%r", rc, script[:200], out[:400])
        return Result(ok, out.strip("\n"), rc, ms)

    def pull(self, remote: str, local: str, timeout: int = 120) -> Result:
        return self._transfer(self.serial, "pull", remote, local, timeout)

    def push(self, local: str, remote: str, timeout: int = 120) -> Result:
        return self._transfer(self.serial, "push", local, remote, timeout)

    def _transfer(self, serial, verb, a, b, timeout) -> Result:
        if not serial:
            raise AdbError("no device selected")
        remote = a if verb == "pull" else b
        if not SAFE_REMOTE.match(remote) or ".." in remote.split("/"):
            return Result(False, "unsafe remote path", -1)
        try:
            rc, out = self._run(["-s", serial, verb, a, b], timeout=timeout)
        except subprocess.TimeoutExpired:
            rc, out = -9, f"TIMEOUT after {timeout}s"
        cmdlog.info("[%s] %s rc=%s %s -> %s", serial, verb, rc, a, b)
        return Result(rc == 0, out.strip(), rc)
